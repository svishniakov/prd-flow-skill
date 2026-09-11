from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime
from typing import Literal

from pydantic import ValidationError

from prd_flow.canonical_sources import CanonicalReadiness, source_basis
from prd_flow.contracts import (
    AnswerRecord,
    ChangeClassification,
    ChangeKind,
    CheckRecord,
    CheckStatus,
    ChiefArchitectBasis,
    DevilsAdvocateCycle,
    DocumentBasis,
    DryRunGenerationPacket,
    DryRunResult,
    InitialTurn,
    InputContextSnapshot,
    IntakeAnswerRecord,
    IntakeQuestionRecord,
    IntakeStatus,
    MetricState,
    NextAction,
    OpenQuestion,
    PrdStatus,
    ProcessStage,
    ProductBoundaryRegister,
    ProductReviewBasis,
    ProductScope,
    PublicationApproval,
    QuestionnaireItem,
    ReviewFinding,
    ReviewKind,
    RevisionContext,
    RiskDecisionRecord,
    RoleName,
    RoleResult,
    RoleVerdict,
    ScopeBoundaryDecision,
    SessionState,
    TimelineEvent,
    UserFullReadConfirmation,
)
from prd_flow.redaction import hash_prd_text

CANONICAL_SOURCES_CHECK_KEY = "canonical-sources"
TEMPLATE_CHECK_KEY = "template-checker"
SEQUENTIAL_CHECK_KEY = "sequential-thinking"
USER_FULL_READ_KEY = "user-full-read"

LANGUAGE_CHECK_KEY = RoleName.AI_SLOPS_HUNTER.value
PRODUCT_CHECK_KEY = RoleName.DEVILS_ADVOCATE_PM.value
ARCHITECTURE_CHECK_KEY = RoleName.CHIEF_ARCHITECT.value

CURRENT_OR_ALLOWED_SKIP = {
    CheckStatus.PASS,
    CheckStatus.PASS_WITH_RESIDUAL_RISKS,
    CheckStatus.SKIPPED_UNAVAILABLE,
    CheckStatus.SKIPPED_TECHNICAL_ERROR,
}

BOUNDARY_UPDATE_FIELDS = frozenset(ProductBoundaryRegister.model_fields) - frozenset(
    {"version", "original_request", "answer_links", "answered_question_ids"}
)


class StateTransitionError(RuntimeError):
    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


def current_document_basis(state: SessionState) -> DocumentBasis:
    if state.document_revision < 1 or state.document_hash is None:
        raise StateTransitionError("document basis is unavailable before the first saved revision")
    return DocumentBasis(
        document_revision=state.document_revision,
        document_hash=state.document_hash,
        source_versions=state.source_versions,
    )


def current_product_review_basis(state: SessionState) -> ProductReviewBasis:
    return ProductReviewBasis(
        document=current_document_basis(state),
        boundary_version=state.boundary_register.version,
    )


def current_chief_architect_basis(state: SessionState) -> ChiefArchitectBasis:
    risk_decision = state.risk_decision
    return ChiefArchitectBasis(
        product_review=current_product_review_basis(state),
        risk_decision_version=risk_decision.version if risk_decision else None,
        risk_decision_hash=risk_decision.decision_hash if risk_decision else None,
    )


def _current_bases(state: SessionState) -> dict[str, object]:
    bases: dict[str, object] = {}
    if state.document_revision > 0:
        bases["document"] = current_document_basis(state)
        bases["product"] = current_product_review_basis(state)
        bases["chief"] = current_chief_architect_basis(state)
    return bases


def _rebase_checks(state: SessionState, checks_to_rebase: set[str]) -> SessionState:
    if not checks_to_rebase:
        return state
    bases = _current_bases(state)
    checks = dict(state.checks)
    for key in checks_to_rebase:
        check = checks.get(key)
        if check is None:
            continue
        if key in {USER_FULL_READ_KEY, PRODUCT_CHECK_KEY, SEQUENTIAL_CHECK_KEY}:
            basis = bases.get("product")
        elif key == ARCHITECTURE_CHECK_KEY:
            basis = bases.get("chief")
        else:
            basis = bases.get("document")
        if basis is None:
            continue
        checks[key] = check.model_copy(update={"basis": basis, "updated_at": datetime.now(UTC)})
    return _touch(state, checks=checks)


def _answer_ids_for_revision(
    state: SessionState, revision_context: RevisionContext
) -> list[object]:
    answer_ids = list(revision_context.answer_ids)
    if revision_context.question_id and revision_context.question_id not in answer_ids:
        answer_ids.append(revision_context.question_id)
    if revision_context.decision_key and revision_context.decision_key not in answer_ids:
        answer_ids.append(revision_context.decision_key)
    resolved: list[object] = []
    for value in answer_ids:
        answer = next(
            (
                item
                for item in reversed(state.intake_answers)
                if item.answer_id == value
                or item.question_id == value
                or item.decision_key == value
            ),
            None,
        )
        if answer is None or answer.status == "superseded":
            raise StateTransitionError(
                "revision context references an unknown or superseded answer"
            )
        resolved.append(answer)
    return resolved


def _validate_revision_provenance(
    state: SessionState,
    revision_context: RevisionContext,
    *,
    prd_text: str,
) -> None:
    if revision_context.origin == "ai-slops" and revision_context.kind == "editorial":
        expected_input_hash = state.document_hash
        expected_output_hash = hash_prd_text(prd_text)
        if revision_context.input_hash != expected_input_hash:
            raise StateTransitionError("AI Slops input hash does not match the current document")
        if revision_context.output_hash != expected_output_hash:
            raise StateTransitionError("AI Slops output hash does not match the new document")
        if not revision_context.applied_changes:
            raise StateTransitionError("AI Slops editorial revisions require applied changes")
        return

    if revision_context.kind == "product":
        answers = _answer_ids_for_revision(state, revision_context)
        if revision_context.origin != "user":
            raise StateTransitionError("product revisions require a user-origin answer")
        if not revision_context.decision_key or not revision_context.answer_ids:
            raise StateTransitionError(
                "product revisions require a saved user decision and answer link"
            )
        if not any(item.decision_key == revision_context.decision_key for item in answers):
            raise StateTransitionError("revision decision key does not match a saved answer")
        if not any(
            item.boundary_updates or item.changed_boundary_fields for item in answers
        ):
            raise StateTransitionError("product revisions require boundary provenance")
        consumed = set(state.consumed_product_answer_ids)
        if any(item.answer_id in consumed for item in answers):
            raise StateTransitionError("product revisions require a fresh user answer")
        return

    if revision_context.kind == "editorial" and revision_context.origin in {
        "devils-advocate",
        "chief-architect",
    }:
        answers = _answer_ids_for_revision(state, revision_context)
        if not revision_context.applied_changes:
            raise StateTransitionError("editorial revisions require applied changes")
        active_role_key = (
            PRODUCT_CHECK_KEY
            if revision_context.origin == "devils-advocate"
            else ARCHITECTURE_CHECK_KEY
        )
        current_result = state.current_role_results.get(active_role_key)
        if current_result is None:
            raise StateTransitionError("editorial revisions require an existing review result")
        finding_ids = {finding.id for finding in current_result.findings}
        regression_ids = {
            finding.regression_for for finding in current_result.findings if finding.regression_for
        }
        if not any(
            change in finding_ids or change in regression_ids
            for change in revision_context.applied_changes
        ):
            raise StateTransitionError("editorial revisions must reference an existing finding")
        if not any(item.boundary_updates or item.changed_boundary_fields for item in answers):
            raise StateTransitionError("editorial revisions require saved user consent")
        return


def create_session_state(
    *,
    session_id: str,
    prd_id: str,
    document_ref: str,
    initial_request: str,
    source_versions: dict,
    initial_turn: InitialTurn | dict | None = None,
    language: str = "ru",
    now: datetime | None = None,
) -> SessionState:
    scope = ProductScope(
        scope_id="scope-1",
        boundary_summary=initial_request,
        status="active",
    )
    state = SessionState(
        session_id=session_id,
        prd_id=prd_id,
        document_ref=document_ref,
        language=language,
        stage=ProcessStage.INTAKE,
        next_action=NextAction.ASK_USER,
        source_versions=source_versions,
        input_context_snapshot=InputContextSnapshot(original_request=initial_request),
        active_scope_id=scope.scope_id,
        product_scopes=[scope],
        boundary_register=ProductBoundaryRegister(original_request=initial_request),
        updated_at=now or datetime.now(UTC),
    )
    if initial_turn is not None:
        state = apply_initial_turn(state, InitialTurn.model_validate(initial_turn))
    return state


def apply_initial_turn(state: SessionState, turn: InitialTurn) -> SessionState:
    return _apply_intake_turn(
        state,
        question=turn.question,
        answer=turn.answer,
        boundary_updates=turn.boundary_updates,
        initial=True,
    )


def save_prd_revision(
    state: SessionState,
    *,
    prd_text: str,
    revision_context: RevisionContext | dict | None = None,
    change: ChangeClassification | None = None,
    metric=None,
    product_area: str | None = None,
    product_area_confirmed: bool | None = None,
    open_questions: list[OpenQuestion] | None = None,
) -> SessionState:
    revision_context_model = (
        RevisionContext.model_validate(revision_context)
        if revision_context is not None
        else None
    )
    prd_hash = hash_prd_text(prd_text)
    if (
        state.document_revision > 0
        and revision_context_model is not None
        and revision_context_model.origin == "initial"
        and state.document_hash == prd_hash
        and state.prd_hash == prd_hash
    ):
        return state
    first_revision = state.document_revision == 0
    if first_revision:
        if revision_context_model is None or revision_context_model.origin != "initial":
            raise StateTransitionError(
                "initial PRD revision requires an initial revision context"
            )
        dry_run_result = state.dry_run_result
        if dry_run_result is None or dry_run_result.status != "passed":
            raise StateTransitionError("passed dry run is required before the first PRD revision")
        if dry_run_result.candidate_hash != prd_hash:
            raise StateTransitionError("dry run candidate hash does not match the PRD text")
    elif revision_context_model is None and change is not None:
        revision_context_model = RevisionContext(
            origin="user",
            kind=change.kind.value,
            applied_changes=[change.reason],
        )
    if not first_revision and revision_context_model is not None:
        _validate_revision_provenance(state, revision_context_model, prd_text=prd_text)
    if (
        not first_revision
        and revision_context_model is not None
        and revision_context_model.kind == "editorial"
    ):
        if metric is not None and metric != state.metric:
            raise StateTransitionError("editorial revisions cannot change metric")
        if product_area is not None and product_area != state.product_area:
            raise StateTransitionError("editorial revisions cannot change product area")
        if (
            product_area_confirmed is not None
            and product_area_confirmed != state.product_area_confirmed
        ):
            raise StateTransitionError(
                "editorial revisions cannot change product area confirmation"
            )
        if open_questions is not None and list(open_questions) != list(state.open_questions):
            raise StateTransitionError("editorial revisions cannot change open questions")
    updates: dict[str, object] = {
        "document_revision": state.document_revision + 1,
        "prd_revision": state.prd_revision + 1,
        "document_hash": prd_hash,
        "prd_hash": prd_hash,
        "prd_status": PrdStatus.REVIEW,
        "publication_approval": None,
        "revision_context": revision_context_model,
    }
    if metric is not None:
        updates["metric"] = metric
    if product_area is not None:
        updates["product_area"] = product_area
    if product_area_confirmed is not None:
        updates["product_area_confirmed"] = product_area_confirmed
    if open_questions is not None:
        updates["open_questions"] = list(open_questions)

    if first_revision:
        return _touch(
            state,
            stage=ProcessStage.TEMPLATE_CHECK,
            next_action=NextAction.RUN_TEMPLATE_CHECK,
            last_change=change,
            **updates,
        )

    if revision_context_model is None:
        raise StateTransitionError("change classification is required after the first revision")
    if change is None:
        change = ChangeClassification(
            kind=ChangeKind(revision_context_model.kind),
            reason="revision-context",
        )
    updates["last_change"] = change
    if change.kind is ChangeKind.EDITORIAL:
        if revision_context_model.origin == "ai-slops":
            next_state = _stale_checks(
                state,
                keys={TEMPLATE_CHECK_KEY},
                stage=ProcessStage.TEMPLATE_CHECK,
                next_action=NextAction.RUN_TEMPLATE_CHECK,
                **updates,
            )
            return _rebase_checks(
                next_state,
                {
                    LANGUAGE_CHECK_KEY,
                    PRODUCT_CHECK_KEY,
                    SEQUENTIAL_CHECK_KEY,
                    USER_FULL_READ_KEY,
                    ARCHITECTURE_CHECK_KEY,
                },
            )
        if revision_context_model.origin == "user":
            next_state = _stale_checks(
                state,
                keys={
                    TEMPLATE_CHECK_KEY,
                    LANGUAGE_CHECK_KEY,
                    USER_FULL_READ_KEY,
                    ARCHITECTURE_CHECK_KEY,
                },
                stage=ProcessStage.TEMPLATE_CHECK,
                next_action=NextAction.RUN_TEMPLATE_CHECK,
                **updates,
            )
            return _rebase_checks(
                next_state,
                {PRODUCT_CHECK_KEY, SEQUENTIAL_CHECK_KEY},
            )
        if revision_context_model.origin in {"devils-advocate", "chief-architect"}:
            next_state = _stale_checks(
                state,
                keys={
                    TEMPLATE_CHECK_KEY,
                    LANGUAGE_CHECK_KEY,
                    PRODUCT_CHECK_KEY,
                    SEQUENTIAL_CHECK_KEY,
                    USER_FULL_READ_KEY,
                    ARCHITECTURE_CHECK_KEY,
                },
                stage=ProcessStage.TEMPLATE_CHECK,
                next_action=NextAction.RUN_TEMPLATE_CHECK,
                **updates,
            )
            if revision_context_model.origin == "chief-architect":
                return _rebase_checks(
                    next_state,
                    {PRODUCT_CHECK_KEY, SEQUENTIAL_CHECK_KEY},
                )
            return next_state
        return _stale_checks(
            state,
            keys={
                TEMPLATE_CHECK_KEY,
                LANGUAGE_CHECK_KEY,
                PRODUCT_CHECK_KEY,
                SEQUENTIAL_CHECK_KEY,
                USER_FULL_READ_KEY,
                ARCHITECTURE_CHECK_KEY,
            },
            stage=ProcessStage.TEMPLATE_CHECK,
            next_action=NextAction.RUN_TEMPLATE_CHECK,
            **updates,
        )

    product_answer_ids = [
        answer.answer_id for answer in _answer_ids_for_revision(state, revision_context_model)
    ]
    updates["consumed_product_answer_ids"] = list(
        dict.fromkeys([*state.consumed_product_answer_ids, *product_answer_ids])
    )
    return _stale_checks(
        state,
        keys={
            LANGUAGE_CHECK_KEY,
            PRODUCT_CHECK_KEY,
            SEQUENTIAL_CHECK_KEY,
            USER_FULL_READ_KEY,
            ARCHITECTURE_CHECK_KEY,
        },
        devils_advocate_cycle=_fresh_devils_advocate_cycle(state.boundary_register.version),
        stage=ProcessStage.LANGUAGE_REVIEW,
        next_action=NextAction.RUN_LANGUAGE_REVIEW,
        **updates,
    )


def apply_canonical_source_change(state: SessionState, changed_versions: dict) -> SessionState:
    if not changed_versions:
        return state
    return _stale_checks(
        state,
        keys={
            TEMPLATE_CHECK_KEY,
            LANGUAGE_CHECK_KEY,
            PRODUCT_CHECK_KEY,
            SEQUENTIAL_CHECK_KEY,
            USER_FULL_READ_KEY,
            ARCHITECTURE_CHECK_KEY,
        },
        source_versions={**state.source_versions, **changed_versions},
        prd_status=PrdStatus.REVIEW if state.prd_status is not None else None,
        stage=ProcessStage.TEMPLATE_CHECK,
        next_action=NextAction.RUN_TEMPLATE_CHECK,
        publication_approval=None,
    )


def bind_canonical_sources(state: SessionState, bindings: dict) -> SessionState:
    versions = {name: item.remote_version for name, item in bindings.items() if item.snapshot_id}
    if state.canonical_source_bindings == bindings and state.source_versions == versions:
        return state
    basis_changed = source_basis(state.canonical_source_bindings) != source_basis(bindings)
    updated = state
    if basis_changed:
        if state.document_revision:
            updated = apply_canonical_source_change(state, versions or state.source_versions)
        if state.dry_run_result is not None:
            updated = _invalidate_active_prd_basis(updated)
            if state.document_revision:
                updated = _touch(
                    updated,
                    stage=ProcessStage.TEMPLATE_CHECK,
                    next_action=NextAction.RUN_TEMPLATE_CHECK,
                )
    return _touch(updated, canonical_source_bindings=bindings, source_versions=versions)


def add_open_question(state: SessionState, question: OpenQuestion) -> SessionState:
    return _touch(
        state,
        open_questions=[*state.open_questions, question],
        prd_status=PrdStatus.REVIEW if state.prd_status is not None else None,
    )


def record_canonical_sources_check(
    state: SessionState,
    readiness: CanonicalReadiness,
) -> SessionState:
    basis = current_document_basis(state) if state.document_revision else None
    return _set_check(
        state,
        key=CANONICAL_SOURCES_CHECK_KEY,
        status=CheckStatus.PASS if readiness.prd_template_available else CheckStatus.FAIL,
        basis=basis,
    )


def record_template_check_result(
    state: SessionState,
    *,
    passed: bool,
    findings: list[ReviewFinding] | None = None,
    prd_revision: int | None = None,
    prd_hash: str | None = None,
    template_snapshot_id: str | None = None,
    template_hash: str | None = None,
    contract_hash: str | None = None,
) -> tuple[SessionState, TimelineEvent]:
    basis = current_document_basis(state)
    if (
        state.template_snapshot_id is None
        or state.template_hash is None
        or state.contract_hash is None
    ):
        raise StateTransitionError("template must be initialized before recording a template check")
    expected_prd_revision = state.prd_revision
    expected_prd_hash = state.prd_hash
    expected_template_snapshot_id = state.template_snapshot_id
    expected_template_hash = state.template_hash
    expected_contract_hash = state.contract_hash
    if prd_revision is not None and prd_revision != expected_prd_revision:
        raise StateTransitionError("template check prd revision is stale")
    if prd_hash is not None and prd_hash != expected_prd_hash:
        raise StateTransitionError("template check prd hash is stale")
    if template_snapshot_id is not None and template_snapshot_id != expected_template_snapshot_id:
        raise StateTransitionError("template check template snapshot is stale")
    if template_hash is not None and template_hash != expected_template_hash:
        raise StateTransitionError("template check template hash is stale")
    if contract_hash is not None and contract_hash != expected_contract_hash:
        raise StateTransitionError("template check contract hash is stale")
    status = CheckStatus.PASS if passed else CheckStatus.FAIL
    next_state = _set_check(
        state,
        key=TEMPLATE_CHECK_KEY,
        status=status,
        basis=basis,
        check_data={
            "prd_revision": expected_prd_revision,
            "prd_hash": expected_prd_hash,
            "template_snapshot_id": expected_template_snapshot_id,
            "template_hash": expected_template_hash,
            "contract_hash": expected_contract_hash,
            "findings": list(findings or []),
        },
        stage=ProcessStage.LANGUAGE_REVIEW if passed else ProcessStage.AWAITING_USER,
        next_action=NextAction.RUN_LANGUAGE_REVIEW if passed else NextAction.ASK_USER,
    )
    return next_state, _timeline_event(
        next_state,
        stage=ProcessStage.TEMPLATE_CHECK,
        actor=TEMPLATE_CHECK_KEY,
        verdict=status.value,
        summary=_summary_from_findings(findings or []),
    )


def record_role_result(
    state: SessionState, result: RoleResult
) -> tuple[SessionState, TimelineEvent]:
    _validate_role_basis(state, result)
    role_results = dict(state.current_role_results)
    role_results[result.role.value] = result

    if result.role is RoleName.AI_SLOPS_HUNTER:
        next_state = _record_language_result(state, result, role_results)
    elif result.role is RoleName.DEVILS_ADVOCATE_PM:
        next_state = _record_devils_advocate_result(state, result, role_results)
    else:
        next_state = _set_check(
            state,
            key=ARCHITECTURE_CHECK_KEY,
            status=_check_status_for_verdict(result.verdict),
            basis=current_chief_architect_basis(state),
            current_role_results=role_results,
            stage=ProcessStage.ARCHITECTURE_REVIEW,
            next_action=NextAction.COMPLETE
            if result.verdict is RoleVerdict.APPROVE
            else NextAction.ASK_USER,
        )

    return next_state, _timeline_event(
        next_state,
        stage=state.stage,
        actor=result.role.value,
        agent_id=result.launch_id,
        verdict=result.verdict.value,
        review_kind=result.review_kind,
        summary=_summary_from_findings(result.findings),
    )


def record_sequential_result(
    state: SessionState,
    *,
    status: CheckStatus,
    summary: str,
) -> tuple[SessionState, TimelineEvent]:
    if status not in {
        CheckStatus.PASS,
        CheckStatus.SKIPPED_UNAVAILABLE,
        CheckStatus.SKIPPED_TECHNICAL_ERROR,
    }:
        raise StateTransitionError("invalid Sequential Thinking status")
    next_state = _set_check(
        state,
        key=SEQUENTIAL_CHECK_KEY,
        status=status,
        basis=current_product_review_basis(state),
        stage=ProcessStage.USER_REVIEW,
        next_action=NextAction.SHOW_DOCUMENT,
    )
    return next_state, _timeline_event(
        next_state,
        stage=ProcessStage.SEQUENTIAL_REVIEW,
        actor=SEQUENTIAL_CHECK_KEY,
        verdict=status.value,
        summary=summary,
    )


def confirm_user_full_read(state: SessionState) -> SessionState:
    if not is_ready_for_user_full_read(state):
        raise StateTransitionError("User Full Read requires current checks for the current basis")
    basis = current_product_review_basis(state)
    return _set_check(
        state,
        key=USER_FULL_READ_KEY,
        status=CheckStatus.PASS,
        basis=basis,
        user_full_read=UserFullReadConfirmation(basis=basis, confirmed_at=datetime.now(UTC)),
        stage=ProcessStage.ARCHITECTURE_REVIEW,
        next_action=NextAction.RUN_ARCHITECTURE_REVIEW,
    )


def record_risk_decision(
    state: SessionState,
    *,
    decision_text: str,
    changes_prd: bool,
    updated_prd_text: str | None = None,
) -> SessionState:
    if changes_prd:
        if updated_prd_text is None:
            raise StateTransitionError("risk decision that changes PRD requires updated_prd_text")
        return save_prd_revision(
            state,
            prd_text=updated_prd_text,
            change=ChangeClassification(kind=ChangeKind.PRODUCT, reason="risk-decision"),
        )
    current_version = state.risk_decision.version if state.risk_decision else 0
    risk_decision = RiskDecisionRecord(
        version=current_version + 1,
        decision_hash=hash_prd_text(decision_text),
        decided_at=datetime.now(UTC),
    )
    return _stale_checks(
        state,
        keys={ARCHITECTURE_CHECK_KEY},
        risk_decision=risk_decision,
        prd_status=PrdStatus.REVIEW,
        stage=ProcessStage.ARCHITECTURE_REVIEW,
        next_action=NextAction.RUN_ARCHITECTURE_REVIEW,
    )


def approve_with_chief_architect(
    state: SessionState,
    result: RoleResult,
    readiness: CanonicalReadiness,
) -> SessionState:
    if result.role is not RoleName.CHIEF_ARCHITECT:
        raise StateTransitionError("Chief Architect result is required")
    state, _ = record_role_result(state, result)
    if result.verdict is not RoleVerdict.APPROVE:
        return _touch(state, prd_status=PrdStatus.REVIEW, next_action=NextAction.ASK_USER)
    if not is_ready_for_approval(state, readiness):
        raise StateTransitionError("current basis is not ready for approved status")
    return _touch(
        state,
        prd_status=PrdStatus.APPROVED,
        stage=ProcessStage.ARCHITECTURE_REVIEW,
        next_action=NextAction.COMPLETE,
    )


def confirm_publication(state: SessionState, *, approval: PublicationApproval) -> SessionState:
    if approval.basis != current_chief_architect_basis(state):
        raise StateTransitionError("publication approval basis is stale")
    if state.prd_status is not PrdStatus.APPROVED:
        raise StateTransitionError("publication approval requires approved PRD")
    return _touch(state, publication_approval=approval)


def is_ready_for_user_full_read(state: SessionState) -> bool:
    if state.document_revision == 0:
        return False
    doc_basis = current_document_basis(state)
    product_basis = current_product_review_basis(state)
    return (
        _check_has_status(state, CANONICAL_SOURCES_CHECK_KEY, doc_basis, {CheckStatus.PASS})
        and _check_has_status(state, TEMPLATE_CHECK_KEY, doc_basis, {CheckStatus.PASS})
        and _check_has_status(state, LANGUAGE_CHECK_KEY, doc_basis, {CheckStatus.PASS})
        and _check_has_status(
            state,
            PRODUCT_CHECK_KEY,
            product_basis,
            {CheckStatus.PASS, CheckStatus.PASS_WITH_RESIDUAL_RISKS},
        )
        and _check_has_status(state, SEQUENTIAL_CHECK_KEY, product_basis, CURRENT_OR_ALLOWED_SKIP)
    )


def is_ready_for_approval(state: SessionState, readiness: CanonicalReadiness) -> bool:
    if state.metric is None or state.metric.state is not MetricState.CONFIRMED:
        return False
    if state.metric.target_kind.value == "unknown":
        return False
    if state.metric.target_source == "unknown":
        return False
    if state.metric.target_kind.value in {"directional", "not-applicable"} and (
        state.metric.target_source != "user"
    ):
        return False
    if not state.product_area_confirmed or not readiness.prd_template_available:
        return False
    if state.open_questions:
        return False
    product_basis = current_product_review_basis(state)
    architect_basis = current_chief_architect_basis(state)
    return (
        is_ready_for_user_full_read(state)
        and state.user_full_read is not None
        and state.user_full_read.basis == product_basis
        and _check_has_status(state, USER_FULL_READ_KEY, product_basis, {CheckStatus.PASS})
        and _check_has_status(state, ARCHITECTURE_CHECK_KEY, architect_basis, {CheckStatus.PASS})
        and state.current_role_results.get(ARCHITECTURE_CHECK_KEY) is not None
        and state.current_role_results[ARCHITECTURE_CHECK_KEY].verdict is RoleVerdict.APPROVE
    )


def determine_next_action(state: SessionState) -> NextAction:
    if state.stage is ProcessStage.BLOCKED:
        return NextAction.WAIT_USER
    if state.stage is ProcessStage.AWAITING_USER:
        return NextAction.ASK_USER
    if state.document_revision == 0:
        if state.intake_status in {
            IntakeStatus.BLOCKED,
            IntakeStatus.AWAITING_SCOPE_CHOICE,
        }:
            return NextAction.WAIT_USER
        if state.intake_status in {IntakeStatus.DRY_RUN, IntakeStatus.COMPLETE}:
            return NextAction.RUN_PRD_DRY_RUN
        return NextAction.ASK_USER
    document_basis = current_document_basis(state)
    product_basis = current_product_review_basis(state)
    if not _check_has_status(state, TEMPLATE_CHECK_KEY, document_basis, {CheckStatus.PASS}):
        return NextAction.RUN_TEMPLATE_CHECK
    if not _check_has_status(state, LANGUAGE_CHECK_KEY, document_basis, {CheckStatus.PASS}):
        return NextAction.RUN_LANGUAGE_REVIEW
    if not _check_has_status(
        state,
        PRODUCT_CHECK_KEY,
        product_basis,
        {CheckStatus.PASS, CheckStatus.PASS_WITH_RESIDUAL_RISKS},
    ):
        return NextAction.RUN_PRODUCT_REVIEW
    if not _check_has_status(state, SEQUENTIAL_CHECK_KEY, product_basis, CURRENT_OR_ALLOWED_SKIP):
        return NextAction.RUN_SEQUENTIAL_REVIEW
    if state.user_full_read is None or state.user_full_read.basis != product_basis:
        return NextAction.SHOW_DOCUMENT
    if not _check_has_status(
        state,
        ARCHITECTURE_CHECK_KEY,
        current_chief_architect_basis(state),
        {CheckStatus.PASS},
    ):
        return NextAction.RUN_ARCHITECTURE_REVIEW
    return NextAction.COMPLETE if state.prd_status is PrdStatus.APPROVED else NextAction.WAIT_USER


def stale_check_keys(state: SessionState) -> list[str]:
    return [key for key, check in state.checks.items() if check.status is CheckStatus.STALE]


def _record_language_result(
    state: SessionState,
    result: RoleResult,
    role_results: dict[str, RoleResult],
) -> SessionState:
    status = _check_status_for_verdict(result.verdict)
    current_check = state.checks.get(LANGUAGE_CHECK_KEY)
    if (
        current_check is not None
        and current_check.status is not CheckStatus.STALE
        and current_check.basis == current_document_basis(state)
    ):
        raise StateTransitionError("AI Slops Hunter already ran for the current document basis")
    after_language = (
        NextAction.RUN_PRODUCT_REVIEW
        if state.document_revision == 1
        or (state.last_change is not None and state.last_change.kind is ChangeKind.PRODUCT)
        else NextAction.SHOW_DOCUMENT
    )
    next_stage = (
        ProcessStage.PRODUCT_REVIEW
        if after_language is NextAction.RUN_PRODUCT_REVIEW
        else ProcessStage.USER_REVIEW
    )
    return _set_check(
        state,
        key=LANGUAGE_CHECK_KEY,
        status=status,
        basis=current_document_basis(state),
        current_role_results=role_results,
        stage=next_stage if status is CheckStatus.PASS else ProcessStage.AWAITING_USER,
        next_action=after_language if status is CheckStatus.PASS else NextAction.ASK_USER,
    )


def _record_devils_advocate_result(
    state: SessionState,
    result: RoleResult,
    role_results: dict[str, RoleResult],
) -> SessionState:
    cycle = state.devils_advocate_cycle
    basis = current_product_review_basis(state)
    if cycle.boundary_version != basis.boundary_version:
        cycle = _fresh_devils_advocate_cycle(basis.boundary_version)

    if result.review_kind is ReviewKind.FULL:
        if (
            cycle.boundary_version == basis.boundary_version
            and cycle.full_review_status is not CheckStatus.PENDING
        ):
            raise StateTransitionError(
                "Devil's Advocate full review already ran for this boundary version"
            )
        cycle = cycle.model_copy(
            update={
                "boundary_version": basis.boundary_version,
                "full_review_status": _check_status_for_verdict(result.verdict),
                "full_review_basis": basis,
                "closure_status": CheckStatus.PENDING,
                "closure_basis": None,
                "findings": result.findings,
                "residual_risks": result.residual_risks,
            },
            deep=True,
        )
        next_action = (
            NextAction.RUN_SEQUENTIAL_REVIEW
            if result.verdict in {RoleVerdict.PASS, RoleVerdict.PASS_WITH_RESIDUAL_RISKS}
            and not result.findings
            else NextAction.ASK_USER
        )
        next_stage = (
            ProcessStage.SEQUENTIAL_REVIEW
            if next_action is NextAction.RUN_SEQUENTIAL_REVIEW
            else ProcessStage.AWAITING_USER
        )
    elif result.review_kind is ReviewKind.CLOSURE:
        if cycle.boundary_version != basis.boundary_version:
            raise StateTransitionError("closure review basis is stale")
        if cycle.full_review_status is CheckStatus.PENDING:
            raise StateTransitionError("closure review requires a completed full review")
        if cycle.closure_status is not CheckStatus.PENDING:
            raise StateTransitionError(
                "Devil's Advocate closure already ran for this boundary version"
            )
        _validate_closure_findings(cycle.findings, result.findings)
        cycle = cycle.model_copy(
            update={
                "closure_status": _check_status_for_verdict(result.verdict),
                "closure_basis": basis,
                "residual_risks": result.residual_risks,
            },
            deep=True,
        )
        next_action = NextAction.RUN_SEQUENTIAL_REVIEW
        next_stage = ProcessStage.SEQUENTIAL_REVIEW
    else:
        if cycle.extra_review_used:
            raise StateTransitionError("only one explicit extra Devil's Advocate review is allowed")
        cycle = cycle.model_copy(
            update={
                "extra_review_used": True,
                "extra_review_status": _check_status_for_verdict(result.verdict),
                "extra_review_basis": basis,
                "residual_risks": result.residual_risks,
            },
            deep=True,
        )
        next_action = NextAction.ASK_USER
        next_stage = ProcessStage.AWAITING_USER

    return _set_check(
        state,
        key=PRODUCT_CHECK_KEY,
        status=_check_status_for_verdict(result.verdict),
        basis=basis,
        current_role_results=role_results,
        devils_advocate_cycle=cycle,
        stage=next_stage,
        next_action=next_action,
    )


def _validate_role_basis(state: SessionState, result: RoleResult) -> None:
    if result.role is RoleName.AI_SLOPS_HUNTER and result.basis != current_document_basis(state):
        raise StateTransitionError("AI Slops Hunter basis is stale")
    if result.role is RoleName.DEVILS_ADVOCATE_PM and result.basis != current_product_review_basis(
        state
    ):
        raise StateTransitionError("Devil's Advocate basis is stale")
    if result.role is RoleName.CHIEF_ARCHITECT and result.basis != current_chief_architect_basis(
        state
    ):
        raise StateTransitionError("Chief Architect basis is stale")


def _validate_closure_findings(
    full_review_findings: list[ReviewFinding],
    closure_findings: list[ReviewFinding],
) -> None:
    allowed_ids = {finding.id for finding in full_review_findings}
    for finding in closure_findings:
        if finding.id in allowed_ids:
            continue
        if finding.regression_for in allowed_ids:
            continue
        raise StateTransitionError("closure review may only address prior findings or regressions")


def _check_status_for_verdict(verdict: RoleVerdict) -> CheckStatus:
    if verdict in {RoleVerdict.PASS, RoleVerdict.APPROVE}:
        return CheckStatus.PASS
    if verdict is RoleVerdict.PASS_WITH_RESIDUAL_RISKS:
        return CheckStatus.PASS_WITH_RESIDUAL_RISKS
    return CheckStatus.FAIL


def _fresh_devils_advocate_cycle(boundary_version: int) -> DevilsAdvocateCycle:
    return DevilsAdvocateCycle(boundary_version=boundary_version)


def _active_scope(state: SessionState) -> ProductScope:
    scope = next((item for item in state.product_scopes if item.status == "active"), None)
    if scope is None:
        raise StateTransitionError("an active scope is required")
    return scope


def require_active_prd(state: SessionState) -> None:
    dry_run_result = state.dry_run_result
    if dry_run_result is None or dry_run_result.status != "passed":
        raise StateTransitionError("current active PRD basis is required")
    if state.intake_status is not IntakeStatus.COMPLETE:
        raise StateTransitionError("current active PRD basis is required")
    if state.document_revision < 1 or state.document_hash is None or state.prd_hash is None:
        raise StateTransitionError("current active PRD basis is required")
    if (
        state.document_hash != dry_run_result.candidate_hash
        or state.prd_hash != dry_run_result.candidate_hash
    ):
        raise StateTransitionError("current active PRD basis is stale")
    expected_packet = build_dry_run_generation_packet(
        state,
        candidate_hash=dry_run_result.candidate_hash,
    )
    if expected_packet.gaps:
        raise StateTransitionError("current active PRD basis is stale")
    if dry_run_result.scope_id != expected_packet.scope_id:
        raise StateTransitionError("current active PRD basis is stale")
    if dry_run_result.boundary_version != expected_packet.boundary_version:
        raise StateTransitionError("current active PRD basis is stale")
    if dry_run_result.active_answer_ids != expected_packet.active_answer_ids:
        raise StateTransitionError("current active PRD basis is stale")
    if dry_run_result.context_hash != expected_packet.context_hash:
        raise StateTransitionError("current active PRD basis is stale")
    if dry_run_result.projection_hash != expected_packet.projection_hash:
        raise StateTransitionError("current active PRD basis is stale")
    if state.prd_status not in {PrdStatus.REVIEW, PrdStatus.APPROVED}:
        raise StateTransitionError("current active PRD basis is required")


def _active_scope_id(state: SessionState) -> str:
    return _active_scope(state).scope_id


def _active_questionnaire_items(state: SessionState) -> list[QuestionnaireItem]:
    scope_id = _active_scope_id(state)
    return [
        item
        for item in state.questionnaire_items
        if item.scope_id == scope_id and item.status in {"answered", "not_applicable"}
    ]


def _active_answer_records(state: SessionState) -> list[AnswerRecord]:
    scope_id = _active_scope_id(state)
    return [
        item
        for item in state.answer_records
        if item.scope_id == scope_id and item.status == "active"
    ]


def _active_scope_boundary_decisions(state: SessionState) -> list[ScopeBoundaryDecision]:
    scope_id = _active_scope_id(state)
    return [item for item in state.scope_boundary_decisions if item.scope_id == scope_id]


def _active_boundary_decisions(state: SessionState) -> dict[str, object]:
    scope_id = _active_scope_id(state)
    scope_ids = {scope.scope_id for scope in state.product_scopes}
    accepted = [answer for answer in state.intake_answers if answer.status != "pending"]
    answers = {answer.answer_id: answer for answer in accepted}
    records = {record.answer_id: record for record in state.answer_records}
    if (
        len(answers) != len(accepted)
        or len(records) != len(state.answer_records)
        or answers.keys() != records.keys()
    ):
        raise StateTransitionError(
            "intake answer ownership is inconsistent", code="SESSION_STATE_CORRUPT"
        )
    for answer in accepted:
        record = records[answer.answer_id]
        expected_status = "active" if answer.status == "answered" else "superseded"
        if (
            record.scope_id not in scope_ids
            or record.decision_key != answer.decision_key
            or record.status != expected_status
        ):
            raise StateTransitionError(
                "intake answer ownership is inconsistent", code="SESSION_STATE_CORRUPT"
            )

    decisions = {}
    # Replay accepted updates: superseded answers may still own unchanged fields.
    for answer in accepted:
        if records[answer.answer_id].scope_id != scope_id:
            continue
        for field, value in answer.boundary_updates.items():
            if field in BOUNDARY_UPDATE_FIELDS:
                decisions[field] = {
                    "value": deepcopy(value),
                    "source_answer_id": answer.answer_id,
                    "decision_key": answer.decision_key,
                }
    return decisions


def active_product_context(state: SessionState) -> dict[str, object]:
    active_scope = _active_scope(state)
    return {
        "scope": active_scope.model_dump(mode="json"),
        "input_context_snapshot": state.input_context_snapshot.model_dump(mode="json"),
        "boundary_version": state.boundary_register.version,
        "decisions": _active_boundary_decisions(state),
        "questionnaire_items": [
            item.model_dump(mode="json") for item in _active_questionnaire_items(state)
        ],
        "answer_records": [item.model_dump(mode="json") for item in _active_answer_records(state)],
        "scope_boundary_decisions": [
            item.model_dump(mode="json") for item in _active_scope_boundary_decisions(state)
        ],
    }


def build_dry_run_generation_packet(
    state: SessionState,
    *,
    candidate_hash: str,
) -> DryRunGenerationPacket:
    active_projection = active_product_context(state)
    context_hash = hash_prd_text(
        json.dumps(
            {
                "input_context_snapshot": state.input_context_snapshot.model_dump(mode="json"),
                "active_scope_id": state.active_scope_id,
                "boundary_version": state.boundary_register.version,
                "active_projection": active_projection,
                "canonical_sources": source_basis(state.canonical_source_bindings),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    projection_hash = hash_prd_text(
        json.dumps(active_projection, ensure_ascii=False, sort_keys=True)
    )
    return DryRunGenerationPacket(
        scope_id=_active_scope_id(state),
        boundary_version=state.boundary_register.version,
        context_hash=context_hash,
        projection_hash=projection_hash,
        candidate_hash=candidate_hash,
        active_answer_ids=sorted(item.answer_id for item in _active_answer_records(state)),
        gaps=[
            item.question_text or item.decision_key
            for item in state.questionnaire_items
            if item.scope_id == _active_scope_id(state) and item.status == "open"
        ],
    )


def record_dry_run(state: SessionState, packet: DryRunGenerationPacket) -> SessionState:
    expected_packet = build_dry_run_generation_packet(
        state,
        candidate_hash=packet.candidate_hash,
    )
    if packet.scope_id != expected_packet.scope_id:
        raise StateTransitionError("dry run scope must match the active scope")
    if packet.boundary_version != expected_packet.boundary_version:
        raise StateTransitionError("dry run boundary version is stale")
    if packet.context_hash != expected_packet.context_hash:
        raise StateTransitionError("dry run context hash is stale")
    if packet.projection_hash != expected_packet.projection_hash:
        raise StateTransitionError("dry run projection hash is stale")
    if packet.active_answer_ids != expected_packet.active_answer_ids:
        raise StateTransitionError("dry run active answers are stale")
    if packet.gaps != expected_packet.gaps:
        raise StateTransitionError("dry run gaps are stale")
    status = "failed" if packet.gaps else "passed"
    dry_run_result = DryRunResult(
        scope_id=packet.scope_id,
        boundary_version=state.boundary_register.version,
        active_answer_ids=list(packet.active_answer_ids),
        context_hash=packet.context_hash,
        projection_hash=packet.projection_hash,
        candidate_hash=packet.candidate_hash,
        status=status,
        gaps=list(packet.gaps),
    )
    return _touch(
        state,
        dry_run_result=dry_run_result,
        intake_status=IntakeStatus.COMPLETE if status == "passed" else IntakeStatus.IN_PROGRESS,
        next_action=NextAction.RUN_TEMPLATE_CHECK if status == "passed" else NextAction.ASK_USER,
    )


def _pending_scope_choice(state: SessionState) -> bool:
    return any(
        decision.decision == "separate_scope" and decision.action is None
        for decision in state.scope_boundary_decisions
    )


def _derive_intake_status(state: SessionState) -> IntakeStatus:
    if state.blocked_reason is not None:
        return IntakeStatus.BLOCKED
    if _pending_scope_choice(state):
        return IntakeStatus.AWAITING_SCOPE_CHOICE
    if state.current_question_id is not None or state.current_decision_key is not None:
        return IntakeStatus.IN_PROGRESS
    if any(
        item.scope_id == _active_scope_id(state) and item.status == "open"
        for item in state.questionnaire_items
    ):
        return IntakeStatus.IN_PROGRESS
    if state.dry_run_result is not None:
        return (
            IntakeStatus.COMPLETE
            if state.dry_run_result.status == "passed"
            else IntakeStatus.IN_PROGRESS
        )
    if state.intake_questions and all(
        item.status in {"answered", "superseded"} for item in state.intake_questions
    ):
        return IntakeStatus.DRY_RUN
    return IntakeStatus.IN_PROGRESS


def _invalidate_active_prd_basis(state: SessionState) -> SessionState:
    return _stale_checks(
        state,
        keys={
            TEMPLATE_CHECK_KEY,
            LANGUAGE_CHECK_KEY,
            PRODUCT_CHECK_KEY,
            SEQUENTIAL_CHECK_KEY,
            USER_FULL_READ_KEY,
            ARCHITECTURE_CHECK_KEY,
        },
        dry_run_result=None,
        publication_approval=None,
        prd_status=PrdStatus.REVIEW if state.document_revision else state.prd_status,
        intake_status=IntakeStatus.IN_PROGRESS,
        next_action=NextAction.ASK_USER,
    )


def commit_intake_turn(
    state: SessionState,
    *,
    question: IntakeQuestionRecord,
    answer: IntakeAnswerRecord,
    boundary_updates: dict[str, object] | None = None,
) -> SessionState:
    return register_intake_answer(
        register_intake_question(state, question),
        answer,
        boundary_updates=boundary_updates,
    )


def replace_active_scope_questionnaire_items(
    state: SessionState, questionnaire_items: list[QuestionnaireItem]
) -> SessionState:
    active_scope_id = _active_scope_id(state)
    if any(item.scope_id != active_scope_id for item in questionnaire_items):
        raise StateTransitionError("questionnaire snapshot must belong to the active scope")
    current_items = {
        item.decision_key: item
        for item in state.questionnaire_items
        if item.scope_id == active_scope_id
    }
    incoming_decision_keys = {item.decision_key for item in questionnaire_items}
    for item in questionnaire_items:
        current = current_items.get(item.decision_key)
        if current is None or item.status != "open":
            continue
        if current.status in {"answered", "not_applicable"}:
            raise StateTransitionError(
                "answered questionnaire item cannot be reopened",
                code="INTAKE_ANSWER_CONFLICT",
            )
    replaced_items = [
        item for item in state.questionnaire_items if item.scope_id != active_scope_id
    ]
    replaced_items.extend(questionnaire_items)
    replaced_items.extend(
        item
        for item in state.questionnaire_items
        if item.scope_id == active_scope_id
        and item.status in {"answered", "not_applicable"}
        and item.decision_key not in incoming_decision_keys
    )
    projected = state.model_copy(update={"questionnaire_items": replaced_items}, deep=True)
    return _touch(
        projected,
        intake_status=_derive_intake_status(projected),
    )


def select_scope(
    state: SessionState,
    *,
    action: Literal["continue_current", "switch", "discard"],
    scope_id: str | None = None,
    questionnaire_items: list[QuestionnaireItem] | None = None,
) -> SessionState:
    if not _pending_scope_choice(state):
        raise StateTransitionError("scope choice is not pending")
    active_scope = _active_scope(state)
    proposed_scopes = [scope for scope in state.product_scopes if scope.status == "deferred"]
    chosen_scope_id = scope_id or (proposed_scopes[-1].scope_id if proposed_scopes else None)
    if action == "switch" and chosen_scope_id is None:
        raise StateTransitionError("scope switch requires a target scope")
    if action == "switch":
        if chosen_scope_id == active_scope.scope_id:
            raise StateTransitionError("scope switch requires a different scope")
        if not any(scope.scope_id == chosen_scope_id for scope in proposed_scopes):
            raise StateTransitionError("target scope is not available")
    if action == "discard" and chosen_scope_id is None:
        chosen_scope_id = proposed_scopes[-1].scope_id if proposed_scopes else active_scope.scope_id

    product_scopes: list[ProductScope] = []
    for scope in state.product_scopes:
        if action == "switch" and scope.scope_id == chosen_scope_id:
            product_scopes.append(scope.model_copy(update={"status": "active"}, deep=True))
        elif scope.scope_id == active_scope.scope_id:
            status = "deferred" if action == "switch" else "active"
            product_scopes.append(scope.model_copy(update={"status": status}, deep=True))
        elif scope.scope_id == chosen_scope_id and action == "discard":
            product_scopes.append(scope.model_copy(update={"status": "discarded"}, deep=True))
        else:
            product_scopes.append(scope)

    updated_decisions: list[ScopeBoundaryDecision] = []
    for decision in state.scope_boundary_decisions:
        if decision.decision != "separate_scope" or decision.action is not None:
            updated_decisions.append(decision)
            continue
        updated_decisions.append(decision.model_copy(update={"action": action}, deep=True))
    next_state = state.model_copy(
        update={
            "product_scopes": product_scopes,
            "scope_boundary_decisions": updated_decisions,
            "active_scope_id": chosen_scope_id if action == "switch" else active_scope.scope_id,
        },
        deep=True,
    )
    if questionnaire_items is not None and action == "switch":
        expected_scope_id = chosen_scope_id
        if any(item.scope_id != expected_scope_id for item in questionnaire_items):
            raise StateTransitionError("switched questionnaire must belong to the selected scope")
        questionnaire_items_by_scope = [
            item for item in next_state.questionnaire_items if item.scope_id != expected_scope_id
        ]
        questionnaire_items_by_scope.extend(questionnaire_items)
        next_state = next_state.model_copy(
            update={"questionnaire_items": questionnaire_items_by_scope},
            deep=True,
        )
    return _touch(
        next_state,
        intake_status=_derive_intake_status(next_state),
    )


def _questionnaire_item(state: SessionState, decision_key: str) -> QuestionnaireItem | None:
    return next(
        (item for item in state.questionnaire_items if item.decision_key == decision_key),
        None,
    )


def _intake_answer_by_id(state: SessionState, answer_id: str) -> IntakeAnswerRecord | None:
    return next((item for item in state.intake_answers if item.answer_id == answer_id), None)


def _answer_record_by_id(state: SessionState, answer_id: str) -> AnswerRecord | None:
    return next((item for item in state.answer_records if item.answer_id == answer_id), None)


def _validate_intake_answer_supersede(
    state: SessionState,
    answer: IntakeAnswerRecord,
    *,
    active_scope_id: str,
) -> None:
    if _intake_answer_by_id(state, answer.answer_id) is not None or _answer_record_by_id(
        state, answer.answer_id
    ) is not None:
        raise StateTransitionError(
            "duplicate intake answer id",
            code="INTAKE_ANSWER_CONFLICT",
        )

    active_answer = next(
        (
            item
            for item in state.answer_records
            if item.scope_id == active_scope_id
            and item.decision_key == answer.decision_key
            and item.status == "active"
        ),
        None,
    )
    if answer.supersedes_answer_id is None:
        if active_answer is not None:
            raise StateTransitionError(
                "supersedes_answer_id is required when replacing an active answer",
                code="INTAKE_ANSWER_SUPERSEDES_REQUIRED",
            )
        return

    superseded_answer = _intake_answer_by_id(state, answer.supersedes_answer_id)
    superseded_record = _answer_record_by_id(state, answer.supersedes_answer_id)
    if (
        active_answer is None
        or active_answer.answer_id != answer.supersedes_answer_id
        or superseded_answer is None
        or superseded_answer.status != "answered"
        or superseded_answer.decision_key != answer.decision_key
        or superseded_record is None
        or superseded_record.status != "active"
        or superseded_record.scope_id != active_scope_id
        or superseded_record.decision_key != answer.decision_key
    ):
        raise StateTransitionError(
            "supersedes_answer_id must reference an active answer in the active scope",
            code="INTAKE_ANSWER_SUPERSEDES_INVALID",
        )


def _validate_boundary_update_fields(
    answer: IntakeAnswerRecord,
    boundary_updates: dict[str, object],
) -> None:
    invalid_fields = sorted(
        (set(answer.changed_boundary_fields) | set(boundary_updates)) - BOUNDARY_UPDATE_FIELDS
    )
    if invalid_fields:
        raise StateTransitionError(
            "boundary update fields must exist in ProductBoundaryRegister",
            code="INTAKE_ANSWER_BOUNDARY_FIELD_INVALID",
        )


def _validate_boundary_update_values(
    boundary_register: ProductBoundaryRegister,
    boundary_updates: dict[str, object],
) -> None:
    boundary_payload = boundary_register.model_dump()
    boundary_payload.update(boundary_updates)
    try:
        ProductBoundaryRegister.model_validate(boundary_payload)
    except ValidationError as exc:
        raise StateTransitionError(
            "boundary update values must match ProductBoundaryRegister field types",
            code="INTAKE_ANSWER_BOUNDARY_VALUE_INVALID",
        ) from exc


def register_intake_question(state: SessionState, question: IntakeQuestionRecord) -> SessionState:
    if _pending_scope_choice(state):
        raise StateTransitionError("scope choice is pending")
    if state.dry_run_result is not None and state.dry_run_result.status == "passed":
        raise StateTransitionError("intake is complete")
    if state.current_question_id is not None or any(
        item.status == "pending" for item in state.intake_questions
    ):
        raise StateTransitionError("an intake question is already pending")
    if any(
        item.decision_key == question.decision_key and item.status == "pending"
        for item in state.intake_questions
    ):
        raise StateTransitionError("decision key is already pending")
    active_scope = _active_scope(state)
    questionnaire_item = _questionnaire_item(state, question.decision_key)
    questionnaire_items = list(state.questionnaire_items)
    if questionnaire_item is None:
        questionnaire_items.append(
            QuestionnaireItem(
                question_id=question.question_id,
                decision_key=question.decision_key,
                scope_id=active_scope.scope_id,
                intent=question.decision,
                status="open",
                ask_count=1,
                question_text=question.question_text,
            )
        )
    else:
        if questionnaire_item.scope_id != active_scope.scope_id:
            raise StateTransitionError("question belongs to a different scope")
        if questionnaire_item.ask_count >= 2:
            raise StateTransitionError("question ask_count exceeded the limit")
        questionnaire_items = [
            item
            if item.decision_key != question.decision_key
            else item.model_copy(
                update={
                    "status": "open",
                    "ask_count": item.ask_count + 1,
                    "question_text": question.question_text,
                    "question_id": question.question_id,
                },
                deep=True,
            )
            for item in questionnaire_items
        ]
    question = question.model_copy(
        update={
            "asked_at": question.asked_at or datetime.now(UTC),
            "status": "pending",
        },
        deep=True,
    )
    questions = [*state.intake_questions, question]
    return _touch(
        state,
        intake_topic=question.topic,
        current_question_id=question.question_id,
        current_decision_key=question.decision_key,
        intake_questions=questions,
        questionnaire_items=questionnaire_items,
        intake_status=_derive_intake_status(
            state.model_copy(
                update={
                    "intake_questions": questions,
                    "questionnaire_items": questionnaire_items,
                    "current_question_id": question.question_id,
                    "current_decision_key": question.decision_key,
                },
                deep=True,
            )
        ),
    )


def register_intake_answer(
    state: SessionState,
    answer: IntakeAnswerRecord,
    *,
    boundary_updates: dict[str, object] | None = None,
) -> SessionState:
    question = next(
        (item for item in state.intake_questions if item.question_id == answer.question_id),
        None,
    )
    if question is None:
        raise StateTransitionError(
            "unknown intake question",
            code="INTAKE_ANSWER_STALE_QUESTION",
        )
    if question.status == "superseded":
        raise StateTransitionError(
            "cannot answer a superseded question",
            code="INTAKE_ANSWER_STALE_QUESTION",
        )
    if answer.topic != question.topic:
        raise StateTransitionError(
            "answer topic does not match question topic",
            code="INTAKE_ANSWER_STALE_QUESTION",
        )
    if answer.decision_key != question.decision_key:
        raise StateTransitionError(
            "answer decision key does not match question",
            code="INTAKE_ANSWER_STALE_QUESTION",
        )
    resolved_boundary_updates = dict(boundary_updates or answer.boundary_updates)
    if set(answer.changed_boundary_fields) != set(resolved_boundary_updates):
        raise StateTransitionError(
            "changed boundary fields must match the provided boundary updates",
            code="INTAKE_ANSWER_CONFLICT",
        )
    _validate_boundary_update_fields(answer, resolved_boundary_updates)
    _validate_boundary_update_values(state.boundary_register, resolved_boundary_updates)
    active_scope = _active_scope(state)
    existing_answer = _intake_answer_by_id(state, answer.answer_id)
    existing_record = _answer_record_by_id(state, answer.answer_id)
    replay_answer = answer.model_copy(update={"boundary_updates": resolved_boundary_updates})
    if (
        existing_answer is not None
        and existing_record is not None
        and existing_record.scope_id == active_scope.scope_id
        and existing_answer.model_dump(exclude={"answered_at"})
        == replay_answer.model_dump(exclude={"answered_at"})
    ):
        return state
    _validate_intake_answer_supersede(
        state,
        answer,
        active_scope_id=active_scope.scope_id,
    )
    pending_question_to_replace: IntakeQuestionRecord | None = None
    if state.current_question_id is not None and answer.question_id != state.current_question_id:
        pending_question = next(
            (
                item
                for item in state.intake_questions
                if item.question_id == state.current_question_id and item.status == "pending"
            ),
            None,
        )
        if (
            pending_question is None
            or question.status != "answered"
            or pending_question.decision_key == answer.decision_key
        ):
            raise StateTransitionError(
                "answer does not match the pending question",
                code="INTAKE_ANSWER_STALE_QUESTION",
            )
        pending_question_to_replace = pending_question
    questionnaire_item = _questionnaire_item(state, answer.decision_key)
    if questionnaire_item is None:
        raise StateTransitionError(
            "answer does not reference an active questionnaire item",
            code="INTAKE_ANSWER_CONFLICT",
        )
    if questionnaire_item.scope_id != active_scope.scope_id:
        raise StateTransitionError(
            "answer belongs to a different scope",
            code="INTAKE_ANSWER_CONFLICT",
        )
    answer = answer.model_copy(
        update={
            "answered_at": answer.answered_at or datetime.now(UTC),
            "boundary_updates": resolved_boundary_updates,
        },
        deep=True,
    )
    updated_answers: list[IntakeAnswerRecord] = []
    if answer.supersedes_answer_id:
        for item in state.intake_answers:
            if item.answer_id == answer.supersedes_answer_id:
                updated_answers.append(item.model_copy(update={"status": "superseded"}, deep=True))
            else:
                updated_answers.append(item)
    else:
        updated_answers = list(state.intake_answers)
    updated_answers.append(answer)
    updated_questionnaire_items: list[QuestionnaireItem] = []
    for item in state.questionnaire_items:
        if item.decision_key != answer.decision_key:
            if (
                pending_question_to_replace is not None
                and item.question_id == pending_question_to_replace.question_id
            ):
                updated_questionnaire_items.append(
                    item.model_copy(update={"status": "replaced"}, deep=True)
                )
                continue
            updated_questionnaire_items.append(item)
            continue
        updated_questionnaire_items.append(
            item.model_copy(
                update={
                    "status": "answered",
                    "answer_id": answer.answer_id,
                    "question_text": question.question_text,
                },
                deep=True,
            )
        )
    updated_scope_boundary_decisions = list(state.scope_boundary_decisions)
    updated_product_scopes = list(state.product_scopes)
    if answer.scope_boundary_decision is not None:
        scope_decision = answer.scope_boundary_decision
        if scope_decision.decision == "separate_scope":
            if scope_decision.scope_id == active_scope.scope_id:
                raise StateTransitionError("separate scope requires a new scope id")
            if not any(
                scope.scope_id == scope_decision.scope_id for scope in updated_product_scopes
            ):
                updated_product_scopes.append(
                    ProductScope(
                        scope_id=scope_decision.scope_id,
                        boundary_summary=answer.answer_text,
                        status="deferred",
                    )
                )
        else:
            scope_decision = scope_decision.model_copy(
                update={"scope_id": active_scope.scope_id},
                deep=True,
            )
        updated_scope_boundary_decisions.append(scope_decision)
    for item in state.intake_questions:
        if item.question_id != question.question_id:
            continue
        updated_question = item.model_copy(
            update={
                "status": "answered",
                "answer_text": answer.answer_text,
                "normalized_answer": answer.normalized_answer,
                "changed_boundary_fields": list(answer.changed_boundary_fields),
                "answered_at": answer.answered_at,
                "answer_id": answer.answer_id,
                "superseded_by": answer.supersedes_answer_id,
            },
            deep=True,
        )
        break
    else:
        raise StateTransitionError("intake question disappeared while applying answer")
    updated_questions: list[IntakeQuestionRecord] = []
    for item in state.intake_questions:
        if item.question_id == question.question_id:
            updated_questions.append(updated_question)
            continue
        if (
            pending_question_to_replace is not None
            and item.question_id == pending_question_to_replace.question_id
        ):
            updated_questions.append(
                item.model_copy(
                    update={
                        "status": "superseded",
                        "superseded_by": answer.answer_id,
                    },
                    deep=True,
                )
            )
            continue
        updated_questions.append(item)
    boundary_register = state.boundary_register
    boundary_payload = boundary_register.model_dump()
    if answer.boundary_updates:
        boundary_payload.update(answer.boundary_updates)
        boundary_payload["version"] = boundary_register.version + 1
    answer_links = {
        field: [linked for linked in links if linked != answer.supersedes_answer_id]
        for field, links in boundary_register.answer_links.items()
    }
    for field in answer.changed_boundary_fields:
        answer_links[field] = [answer.answer_id]
    boundary_payload["answer_links"] = answer_links
    answered_question_ids = [
        *boundary_register.answered_question_ids,
        question.question_id,
    ]
    boundary_payload["answered_question_ids"] = list(dict.fromkeys(answered_question_ids))
    boundary_register = ProductBoundaryRegister.model_validate(boundary_payload)
    answer_records: list[AnswerRecord] = []
    for item in state.answer_records:
        if item.answer_id != answer.supersedes_answer_id:
            answer_records.append(item)
            continue
        answer_records.append(item.model_copy(update={"status": "superseded"}, deep=True))
    answer_records.append(
        AnswerRecord(
            answer_id=answer.answer_id,
            decision_key=answer.decision_key,
            scope_id=active_scope.scope_id,
            answer_text=answer.answer_text,
            status="active",
            source_turn_id=question.question_id,
            question_id=question.question_id,
        )
    )
    next_state = _touch(
        state,
        boundary_register=boundary_register,
        intake_answers=updated_answers,
        intake_questions=updated_questions,
        questionnaire_items=updated_questionnaire_items,
        answer_records=answer_records,
        product_scopes=updated_product_scopes,
        scope_boundary_decisions=updated_scope_boundary_decisions,
        current_question_id=None,
        current_decision_key=None,
        intake_topic=None,
    )
    final_intake_status = _derive_intake_status(next_state)
    if state.dry_run_result is not None:
        next_state = _invalidate_active_prd_basis(next_state)
        final_intake_status = (
            IntakeStatus.AWAITING_SCOPE_CHOICE
            if _pending_scope_choice(next_state)
            else IntakeStatus.IN_PROGRESS
        )
    return _touch(next_state, intake_status=final_intake_status)


def _apply_intake_turn(
    state: SessionState,
    *,
    question: IntakeQuestionRecord,
    answer: IntakeAnswerRecord,
    boundary_updates: dict[str, object],
    initial: bool = False,
) -> SessionState:
    if not initial:
        raise StateTransitionError(
            "initial intake turn can only be applied during session creation"
        )
    next_state = register_intake_question(state, question)
    next_state = register_intake_answer(next_state, answer, boundary_updates=boundary_updates)
    return _touch(
        next_state,
        stage=ProcessStage.INTAKE,
    )


def _check_has_status(state: SessionState, key: str, basis, statuses: set[CheckStatus]) -> bool:
    check = state.checks.get(key)
    return check is not None and check.status in statuses and check.basis == basis


def _set_check(
    state: SessionState,
    *,
    key: str,
    status: CheckStatus,
    basis,
    check_data: dict[str, object] | None = None,
    **updates,
) -> SessionState:
    checks = dict(state.checks)
    checks[key] = CheckRecord(
        status=status,
        basis=basis,
        updated_at=datetime.now(UTC),
        **(check_data or {}),
    )
    return _touch(state, checks=checks, **updates)


def _stale_checks(state: SessionState, *, keys: set[str], **updates) -> SessionState:
    checks = dict(state.checks)
    current_document = current_document_basis(state) if state.document_revision else None
    current_product = current_product_review_basis(state) if state.document_revision else None
    current_architecture = current_chief_architect_basis(state) if state.document_revision else None
    for key in keys:
        if key == USER_FULL_READ_KEY or key in {PRODUCT_CHECK_KEY, SEQUENTIAL_CHECK_KEY}:
            basis = current_product
        elif key == ARCHITECTURE_CHECK_KEY:
            basis = current_architecture
        else:
            basis = current_document
        checks[key] = CheckRecord(
            status=CheckStatus.STALE,
            basis=basis,
            updated_at=datetime.now(UTC),
        )
    role_results = dict(state.current_role_results)
    for key in keys & {LANGUAGE_CHECK_KEY, PRODUCT_CHECK_KEY, ARCHITECTURE_CHECK_KEY}:
        role_results.pop(key, None)
    if USER_FULL_READ_KEY in keys:
        updates["user_full_read"] = None
    if ARCHITECTURE_CHECK_KEY in keys:
        updates["publication_approval"] = None
    return _touch(state, checks=checks, current_role_results=role_results, **updates)


def _summary_from_findings(findings: list[ReviewFinding]) -> str | None:
    if not findings:
        return None
    return f"{len(findings)} finding(s)"


def _timeline_event(
    state: SessionState,
    *,
    stage: ProcessStage,
    actor: str,
    verdict: str | None = None,
    agent_id: str | None = None,
    review_kind: ReviewKind | None = None,
    summary: str | None = None,
) -> TimelineEvent:
    return TimelineEvent(
        timestamp=datetime.now(UTC),
        stage=stage,
        actor=actor,
        agent_id=agent_id,
        verdict=verdict,
        prd_status=state.prd_status,
        document_revision=state.document_revision,
        document_hash=state.document_hash,
        source_versions=state.source_versions,
        boundary_version=state.boundary_register.version,
        review_kind=review_kind,
        next_stage=state.stage,
        summary=summary,
    )


def _touch(state: SessionState, **updates) -> SessionState:
    explicit_next_action = updates.pop("next_action", None)
    next_state = SessionState.model_validate(
        state.model_dump(mode="python") | {"updated_at": datetime.now(UTC), **updates}
    )
    if explicit_next_action is not None:
        return next_state.model_copy(update={"next_action": explicit_next_action}, deep=True)
    computed = determine_next_action(next_state)
    return next_state.model_copy(update={"next_action": computed}, deep=True)
