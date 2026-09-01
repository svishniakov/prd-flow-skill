from __future__ import annotations

from datetime import UTC, datetime

from prd_flow.canonical_sources import CanonicalReadiness
from prd_flow.contracts import (
    ChangeClassification,
    ChangeKind,
    CheckRecord,
    CheckStatus,
    ChiefArchitectBasis,
    DevilsAdvocateCycle,
    DocumentBasis,
    InitialTurn,
    IntakeAnswerRecord,
    IntakeQuestionRecord,
    IntakeTopic,
    MetricState,
    NextAction,
    OpenQuestion,
    PrdStatus,
    ProcessStage,
    ProductBoundaryRegister,
    ProductReviewBasis,
    PublicationApproval,
    ReviewFinding,
    ReviewKind,
    RevisionContext,
    RiskDecisionRecord,
    RoleName,
    RoleResult,
    RoleVerdict,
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

INTAKE_TOPIC_ORDER = (
    IntakeTopic.AUDIENCE_PROBLEM_OUTCOME,
    IntakeTopic.SCOPE,
    IntakeTopic.PRIMARY_SCENARIO,
    IntakeTopic.RULES_AND_BRANCHES,
    IntakeTopic.EXCEPTIONS,
    IntakeTopic.METRICS,
    IntakeTopic.NON_FUNCTIONAL,
    IntakeTopic.FINAL_REVIEW,
)


class StateTransitionError(RuntimeError):
    pass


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


def is_intake_complete(state: SessionState) -> bool:
    if state.current_question_id is not None or state.current_decision_key is not None:
        return False
    answered_topics = {
        item.topic
        for item in state.intake_questions
        if item.status == "answered" and item.answer_id is not None
    }
    if len(answered_topics) < len(INTAKE_TOPIC_ORDER):
        return False
    return all(topic in answered_topics for topic in INTAKE_TOPIC_ORDER)


def require_completed_intake(state: SessionState) -> None:
    if not is_intake_complete(state):
        raise StateTransitionError(
            "completed intake is required before writing or initializing the PRD"
        )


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
    state = SessionState(
        session_id=session_id,
        prd_id=prd_id,
        document_ref=document_ref,
        language=language,
        stage=ProcessStage.INTAKE,
        next_action=NextAction.ASK_USER,
        source_versions=source_versions,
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
    first_revision = state.document_revision == 0
    if first_revision:
        require_completed_intake(state)
        if revision_context_model is None or revision_context_model.origin != "initial":
            raise StateTransitionError(
                "initial PRD revision requires an initial revision context"
            )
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
        "document_hash": hash_prd_text(prd_text),
        "prd_hash": hash_prd_text(prd_text),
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


def next_intake_topic(state: SessionState) -> IntakeTopic | None:
    if state.intake_topic is not None and state.current_decision_key is not None:
        return state.intake_topic
    answered = {item.topic for item in state.intake_questions if item.status == "answered"}
    for topic in INTAKE_TOPIC_ORDER:
        if topic not in answered:
            return topic
    return None


def register_intake_question(state: SessionState, question: IntakeQuestionRecord) -> SessionState:
    expected = next_intake_topic(state)
    if expected is None:
        raise StateTransitionError("intake is already complete")
    if state.current_question_id is not None or any(
        item.status == "pending" for item in state.intake_questions
    ):
        raise StateTransitionError("an intake question is already pending")
    if expected is not None and question.topic is not expected:
        raise StateTransitionError("intake question is not for the current topic")
    if question.decision_key in state.used_decision_keys:
        raise StateTransitionError("decision key is already closed")
    if any(
        item.decision_key == question.decision_key and item.status == "pending"
        for item in state.intake_questions
    ):
        raise StateTransitionError("decision key is already pending")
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
        raise StateTransitionError("unknown intake question")
    if question.status == "superseded":
        raise StateTransitionError("cannot answer a superseded question")
    if answer.topic is not question.topic:
        raise StateTransitionError("answer topic does not match question topic")
    if answer.decision_key != question.decision_key:
        raise StateTransitionError("answer decision key does not match question")
    resolved_boundary_updates = dict(boundary_updates or answer.boundary_updates)
    if set(answer.changed_boundary_fields) != set(resolved_boundary_updates):
        raise StateTransitionError(
            "changed boundary fields must match the provided boundary updates"
        )
    if answer.decision_key in state.used_decision_keys and not answer.supersedes_answer_id:
        raise StateTransitionError("decision key is already closed")
    if answer.supersedes_answer_id and not any(
        item.answer_id == answer.supersedes_answer_id for item in state.intake_answers
    ):
        raise StateTransitionError("superseded answer does not exist")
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
    updated_questions = [
        item if item.question_id != question.question_id else updated_question
        for item in state.intake_questions
    ]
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
    used_decision_keys = [
        *boundary_register.used_decision_keys,
        answer.decision_key,
    ]
    boundary_payload["used_decision_keys"] = list(dict.fromkeys(used_decision_keys))
    boundary_register = ProductBoundaryRegister.model_validate(boundary_payload)
    next_topic = None
    for topic in INTAKE_TOPIC_ORDER:
        if topic == question.topic:
            continue
        if topic not in {item.topic for item in updated_questions if item.status == "answered"}:
            next_topic = topic
            break
    return _touch(
        state,
        boundary_register=boundary_register,
        intake_answers=updated_answers,
        intake_questions=updated_questions,
        used_decision_keys=list(dict.fromkeys([*state.used_decision_keys, answer.decision_key])),
        current_question_id=None,
        current_decision_key=None,
        intake_topic=next_topic,
    )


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
        next_action=NextAction.ASK_USER,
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
    for key in keys & {LANGUAGE_CHECK_KEY, ARCHITECTURE_CHECK_KEY}:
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
    next_state = state.model_copy(update={"updated_at": datetime.now(UTC), **updates}, deep=True)
    if explicit_next_action is not None:
        return next_state.model_copy(update={"next_action": explicit_next_action}, deep=True)
    computed = determine_next_action(next_state)
    return next_state.model_copy(update={"next_action": computed}, deep=True)
