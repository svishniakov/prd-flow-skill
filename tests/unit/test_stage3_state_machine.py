from __future__ import annotations

from datetime import UTC, datetime

import pytest

from prd_flow.canonical_sources import CanonicalReadiness
from prd_flow.contracts import (
    ChangeClassification,
    ChangeKind,
    CheckStatus,
    InitialTurn,
    IntakeAnswerRecord,
    IntakeQuestionRecord,
    MetricDefinition,
    MetricSource,
    MetricState,
    MetricTargetKind,
    OpenQuestion,
    PrdStatus,
    ProcessStage,
    PublicationApproval,
    PublicationOperation,
    ReviewFinding,
    ReviewKind,
    RevisionContext,
    RoleName,
    RoleResult,
    RoleVerdict,
    SourceName,
)
from prd_flow.redaction import hash_prd_text
from prd_flow.state_machine import (
    ARCHITECTURE_CHECK_KEY,
    LANGUAGE_CHECK_KEY,
    PRODUCT_CHECK_KEY,
    SEQUENTIAL_CHECK_KEY,
    TEMPLATE_CHECK_KEY,
    USER_FULL_READ_KEY,
    StateTransitionError,
    add_open_question,
    apply_canonical_source_change,
    approve_with_chief_architect,
    build_dry_run_generation_packet,
    confirm_publication,
    confirm_user_full_read,
    create_session_state,
    current_chief_architect_basis,
    current_document_basis,
    current_product_review_basis,
    determine_next_action,
    is_ready_for_approval,
    is_ready_for_user_full_read,
    record_canonical_sources_check,
    record_dry_run,
    record_risk_decision,
    record_role_result,
    record_sequential_result,
    record_template_check_result,
    register_intake_answer,
    register_intake_question,
    save_prd_revision,
    stale_check_keys,
)
from prd_flow.template_checker import (
    load_builtin_template,
    run_template_check,
    template_contract_hash,
)


def _source_versions() -> dict[SourceName, str]:
    return {
        SourceName.PRD_TEMPLATE: "template-1",
        SourceName.PRODUCT_AREAS: "areas-1",
        SourceName.METRIC_TREE: "metrics-1",
    }


def _readiness() -> CanonicalReadiness:
    return CanonicalReadiness(
        prd_template_available=True,
        product_areas_available=True,
        metric_tree_available=True,
    )


def _prd_text() -> str:
    return (
        "# PRD: Deposit Safety\n\n"
        "## Контекст\nAudience, problem and outcome are agreed.\n\n"
        "## Цель\nMake deposits clearer and safer.\n\n"
        "## Границы\n\n"
        "### Входит\n- Clear deposit steps\n\n"
        "### Не входит\n- New payment methods\n\n"
        "## Сценарии\nPrimary deposit flow.\n\n"
        "## Канонические поля\n"
        "- `product_area`: cashier\n"
        "- `primary_metric`: deposit conversion\n"
        "- `guardrail_metrics`: fraud rate\n\n"
        "- `metric_source`: custom\n"
        "- `metric_target_kind`: numeric\n"
        "- `revision_context`: user / product\n\n"
        "- `status`: review\n\n"
        "## Критерии приёмки\n- The flow is understandable.\n\n"
        "## Риски и решения\nKnown trade-offs only.\n"
    )


def _metric(state: str = "confirmed") -> MetricDefinition:
    return MetricDefinition(
        name="Deposit conversion",
        code="deposit-conversion",
        product_area="cashier",
        formulation="Conversion",
        measurement_method="ratio",
        source=MetricSource.CUSTOM,
        period="weekly",
        direction="up",
        baseline_value="0.20",
        target_kind="numeric",
        target_value="0.25",
        target_source="user",
        state=MetricState(state),
    )


def _state() -> object:
    return create_session_state(
        session_id="session-1",
        prd_id="prd-1",
        document_ref="doc-ref",
        initial_request="Need PRD",
        source_versions=_source_versions(),
    )


def _intake_question(
    topic: str,
    index: int,
    *,
    changed_fields: list[str] | None = None,
) -> IntakeQuestionRecord:
    return IntakeQuestionRecord(
        question_id=f"q-{index}",
        topic=topic,
        decision_key=f"decision-{index}",
        context=f"context-{index}",
        decision=f"decision-{index}",
        reason=f"reason-{index}",
        question_text=f"question-{index}",
        changed_boundary_fields=list(changed_fields or []),
    )


def _intake_answer(
    topic: str,
    index: int,
    *,
    changed_fields: list[str] | None = None,
    boundary_updates: dict[str, object] | None = None,
    supersedes_answer_id: str | None = None,
) -> IntakeAnswerRecord:
    return IntakeAnswerRecord(
        answer_id=f"a-{index}",
        question_id=f"q-{index}",
        topic=topic,
        decision_key=f"decision-{index}",
        answer_text=f"answer-{index}",
        changed_boundary_fields=list(changed_fields or []),
        boundary_updates=dict(boundary_updates or {}),
        supersedes_answer_id=supersedes_answer_id,
    )


def _completed_intake_state(*, scope_boundary_answer: bool = False) -> object:
    state = create_session_state(
        session_id="session-1",
        prd_id="prd-1",
        document_ref="doc-ref",
        initial_request="Need PRD",
        source_versions=_source_versions(),
        initial_turn=InitialTurn(
            question=_intake_question(
                "audience_problem_outcome",
                1,
                changed_fields=["audience", "problem", "expected_outcome"],
            ),
            answer=_intake_answer(
                "audience_problem_outcome",
                1,
                changed_fields=["audience", "problem", "expected_outcome"],
                boundary_updates={
                    "audience": "Adult players",
                    "problem": "Unexpected deposit friction",
                    "expected_outcome": "A safer and clearer deposit flow",
                },
            ),
            boundary_updates={
                "audience": "Adult players",
                "problem": "Unexpected deposit friction",
                "expected_outcome": "A safer and clearer deposit flow",
            },
        ),
    )
    for index, topic in enumerate(
        [
            "scope",
            "primary_scenario",
            "rules_and_branches",
            "exceptions",
            "metrics",
            "non_functional",
            "final_review",
        ],
        start=2,
    ):
        state = register_intake_question(state, _intake_question(topic, index))
        answer = (
            _intake_answer(
                topic,
                index,
                changed_fields=["primary_scenario"],
                boundary_updates={"primary_scenario": "Primary deposit flow"},
            )
            if scope_boundary_answer and index == 2
            else _intake_answer(topic, index)
        )
        state = register_intake_answer(state, answer)
    return state


def _first_prd_ready_state(
    candidate_text: str | None = None,
    metric_state: str = "confirmed",
):
    state = _completed_intake_state()
    resolved_candidate_text = candidate_text or _prd_text()
    packet = build_dry_run_generation_packet(
        state,
        candidate_hash=hash_prd_text(resolved_candidate_text),
    )
    state = record_dry_run(state, packet)
    return state


def _written_state(metric_state: str = "confirmed"):
    return _active_prd_state(metric_state)


def _active_prd_state(metric_state: str = "confirmed"):
    state = _completed_intake_state()
    packet = build_dry_run_generation_packet(
        state,
        candidate_hash=hash_prd_text(_prd_text()),
    )
    state = record_dry_run(state, packet)
    state = save_prd_revision(
        state,
        prd_text=_prd_text(),
        revision_context=RevisionContext(origin="initial"),
        metric=_metric(metric_state),
        product_area="cashier",
        product_area_confirmed=True,
    )
    template_text = load_builtin_template()
    state = state.model_copy(
        update={
            "template_snapshot_id": "builtin-prd-template-v2",
            "template_hash": hash_prd_text(template_text),
            "contract_hash": template_contract_hash(template_text),
        },
        deep=True,
    )
    state = record_canonical_sources_check(state, _readiness())
    state, _ = record_template_check_result(state, passed=True)
    return state


def _language_ready_state(metric_state: str = "confirmed"):
    state = _written_state(metric_state)
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.AI_SLOPS_HUNTER,
            basis=current_document_basis(state),
            launch_id="lang-1",
            verdict=RoleVerdict.PASS,
        ),
    )
    return state


def _review_ready_state(metric_state: str = "confirmed"):
    state = _language_ready_state(metric_state)
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-1",
            verdict=RoleVerdict.PASS,
            review_kind=ReviewKind.FULL,
        ),
    )
    state, _ = record_sequential_result(state, status=CheckStatus.PASS, summary="ok")
    return state


def _approved_state():
    state = _review_ready_state()
    state = confirm_user_full_read(state)
    state = approve_with_chief_architect(
        state,
        RoleResult(
            role=RoleName.CHIEF_ARCHITECT,
            basis=current_chief_architect_basis(state),
            launch_id="chief-1",
            verdict=RoleVerdict.APPROVE,
        ),
        _readiness(),
    )
    approval = PublicationApproval(
        basis=current_chief_architect_basis(state),
        local_prd_hash=state.document_hash,
        operation=PublicationOperation.CREATE,
        target_ref="target-1",
        confirmed_at=datetime.now(UTC),
    )
    return confirm_publication(state, approval=approval)


def _completed_intake_state_with_boundary_answer() -> object:
    return _completed_intake_state(scope_boundary_answer=True)


def _written_state_with_boundary_answer(metric_state: str = "confirmed"):
    return _active_prd_state_with_boundary_answer(metric_state)


def _active_prd_state_with_boundary_answer(metric_state: str = "confirmed"):
    state = _completed_intake_state_with_boundary_answer()
    packet = build_dry_run_generation_packet(
        state,
        candidate_hash=hash_prd_text(_prd_text()),
    )
    state = record_dry_run(state, packet)
    state = save_prd_revision(
        state,
        prd_text=_prd_text(),
        revision_context=RevisionContext(origin="initial"),
        metric=_metric(metric_state),
        product_area="cashier",
        product_area_confirmed=True,
    )
    template_text = load_builtin_template()
    state = state.model_copy(
        update={
            "template_snapshot_id": "builtin-prd-template-v2",
            "template_hash": hash_prd_text(template_text),
            "contract_hash": template_contract_hash(template_text),
        },
        deep=True,
    )
    state = record_canonical_sources_check(state, _readiness())
    state, _ = record_template_check_result(state, passed=True)
    return state


def _language_ready_state_with_boundary_answer(metric_state: str = "confirmed"):
    state = _written_state_with_boundary_answer(metric_state)
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.AI_SLOPS_HUNTER,
            basis=current_document_basis(state),
            launch_id="lang-1",
            verdict=RoleVerdict.PASS,
        ),
    )
    return state


def _review_ready_state_with_boundary_answer(metric_state: str = "confirmed"):
    state = _language_ready_state_with_boundary_answer(metric_state)
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-1",
            verdict=RoleVerdict.PASS,
            review_kind=ReviewKind.FULL,
        ),
    )
    state, _ = record_sequential_result(state, status=CheckStatus.PASS, summary="ok")
    return state


def _approved_state_with_boundary_answer():
    state = _review_ready_state_with_boundary_answer()
    state = confirm_user_full_read(state)
    state = approve_with_chief_architect(
        state,
        RoleResult(
            role=RoleName.CHIEF_ARCHITECT,
            basis=current_chief_architect_basis(state),
            launch_id="chief-1",
            verdict=RoleVerdict.APPROVE,
        ),
        _readiness(),
    )
    approval = PublicationApproval(
        basis=current_chief_architect_basis(state),
        local_prd_hash=state.document_hash,
        operation=PublicationOperation.CREATE,
        target_ref="target-1",
        confirmed_at=datetime.now(UTC),
    )
    return confirm_publication(state, approval=approval)


def _devils_state_with_finding():
    state = _language_ready_state()
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-source-1",
            verdict=RoleVerdict.FAIL,
            review_kind=ReviewKind.FULL,
            findings=[ReviewFinding(id="D1", location="scope", practical_risk="risk")],
        ),
    )
    return state


def _devils_state_with_finding_with_boundary_answer():
    state = _language_ready_state_with_boundary_answer()
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-source-1",
            verdict=RoleVerdict.FAIL,
            review_kind=ReviewKind.FULL,
            findings=[ReviewFinding(id="D1", location="scope", practical_risk="risk")],
        ),
    )
    return state


def _chief_state_with_finding():
    state = _review_ready_state()
    state = confirm_user_full_read(state)
    state = approve_with_chief_architect(
        state,
        RoleResult(
            role=RoleName.CHIEF_ARCHITECT,
            basis=current_chief_architect_basis(state),
            launch_id="chief-source-1",
            verdict=RoleVerdict.APPROVE,
            findings=[ReviewFinding(id="C1", location="architecture", practical_risk="risk")],
        ),
        _readiness(),
    )
    approval = PublicationApproval(
        basis=current_chief_architect_basis(state),
        local_prd_hash=state.document_hash,
        operation=PublicationOperation.CREATE,
        target_ref="target-1",
        confirmed_at=datetime.now(UTC),
    )
    return confirm_publication(state, approval=approval)


def _chief_state_with_finding_with_boundary_answer():
    state = _review_ready_state_with_boundary_answer()
    state = confirm_user_full_read(state)
    state = approve_with_chief_architect(
        state,
        RoleResult(
            role=RoleName.CHIEF_ARCHITECT,
            basis=current_chief_architect_basis(state),
            launch_id="chief-source-1",
            verdict=RoleVerdict.APPROVE,
            findings=[ReviewFinding(id="C1", location="architecture", practical_risk="risk")],
        ),
        _readiness(),
    )
    approval = PublicationApproval(
        basis=current_chief_architect_basis(state),
        local_prd_hash=state.document_hash,
        operation=PublicationOperation.CREATE,
        target_ref="target-1",
        confirmed_at=datetime.now(UTC),
    )
    return confirm_publication(state, approval=approval)


def _fresh_replacement_answer() -> IntakeAnswerRecord:
    return _intake_answer(
        "scope",
        2,
        changed_fields=["primary_scenario"],
        boundary_updates={"primary_scenario": "Primary deposit flow v2"},
        supersedes_answer_id="a-2",
    ).model_copy(update={"answer_id": "a-9", "decision_key": "decision-2"}, deep=True)


@pytest.mark.parametrize(
    (
        "label, builder, revision_context, change, new_text_suffix, "
        "expected_stale_keys, expected_next_action, expected_rebased_keys"
    ),
    [
        (
            "initial",
            lambda: _first_prd_ready_state(_prd_text() + "\nInitial draft.\n"),
            RevisionContext(origin="initial"),
            None,
            "\nInitial draft.\n",
            set(),
            "run-template-check",
            set(),
        ),
        (
            "user-editorial",
            _approved_state_with_boundary_answer,
            RevisionContext(origin="user", kind="editorial"),
            ChangeClassification(kind=ChangeKind.EDITORIAL, reason="copy"),
            "\nSmall copy edit.\n",
            {
                TEMPLATE_CHECK_KEY,
                LANGUAGE_CHECK_KEY,
                USER_FULL_READ_KEY,
                ARCHITECTURE_CHECK_KEY,
            },
            "run-template-check",
            {PRODUCT_CHECK_KEY, SEQUENTIAL_CHECK_KEY},
        ),
        (
            "user-product",
            _approved_state_with_boundary_answer,
            RevisionContext(
                origin="user",
                kind="product",
                question_id="q-2",
                decision_key="decision-2",
                answer_ids=["a-2"],
            ),
            ChangeClassification(kind=ChangeKind.PRODUCT, reason="new rule"),
            "\nNew product rule.\n",
            {
                LANGUAGE_CHECK_KEY,
                PRODUCT_CHECK_KEY,
                SEQUENTIAL_CHECK_KEY,
                USER_FULL_READ_KEY,
                ARCHITECTURE_CHECK_KEY,
            },
            "run-template-check",
            set(),
        ),
        (
            "ai-slops-editorial",
            _approved_state_with_boundary_answer,
            lambda: RevisionContext(
                origin="ai-slops",
                kind="editorial",
                input_hash=current_document_basis(
                    _approved_state_with_boundary_answer()
                ).document_hash,
                output_hash=hash_prd_text(_prd_text() + "\nAI polish.\n"),
                applied_changes=["copy-polish"],
            ),
            ChangeClassification(kind=ChangeKind.EDITORIAL, reason="polish"),
            "\nAI polish.\n",
            {TEMPLATE_CHECK_KEY},
            "run-template-check",
            {
                LANGUAGE_CHECK_KEY,
                PRODUCT_CHECK_KEY,
                SEQUENTIAL_CHECK_KEY,
                USER_FULL_READ_KEY,
                ARCHITECTURE_CHECK_KEY,
            },
        ),
        (
            "devils-editorial",
            _devils_state_with_finding_with_boundary_answer,
            RevisionContext(
                origin="devils-advocate",
                kind="editorial",
                decision_key="decision-2",
                answer_ids=["a-2"],
                applied_changes=["D1"],
            ),
            ChangeClassification(kind=ChangeKind.EDITORIAL, reason="devils"),
            "\nDA editorial pass.\n",
            {
                TEMPLATE_CHECK_KEY,
                LANGUAGE_CHECK_KEY,
                PRODUCT_CHECK_KEY,
                SEQUENTIAL_CHECK_KEY,
                USER_FULL_READ_KEY,
                ARCHITECTURE_CHECK_KEY,
            },
            "run-template-check",
            set(),
        ),
        (
            "chief-editorial",
            _chief_state_with_finding_with_boundary_answer,
            RevisionContext(
                origin="chief-architect",
                kind="editorial",
                decision_key="decision-2",
                answer_ids=["a-2"],
                applied_changes=["C1"],
            ),
            ChangeClassification(kind=ChangeKind.EDITORIAL, reason="chief"),
            "\nChief editorial pass.\n",
            {
                TEMPLATE_CHECK_KEY,
                LANGUAGE_CHECK_KEY,
                USER_FULL_READ_KEY,
                ARCHITECTURE_CHECK_KEY,
            },
            "run-template-check",
            {PRODUCT_CHECK_KEY, SEQUENTIAL_CHECK_KEY},
        ),
    ],
)
def test_revision_context_rows_drive_expected_routes_and_bases(
    label: str,
    builder,
    revision_context: RevisionContext | callable,
    change: ChangeClassification | None,
    new_text_suffix: str,
    expected_stale_keys: set[str],
    expected_next_action: str,
    expected_rebased_keys: set[str],
) -> None:
    state = builder()
    base_document_hash = state.document_hash
    context = revision_context() if callable(revision_context) else revision_context
    if context.origin == "ai-slops":
        context = RevisionContext(
            origin="ai-slops",
            kind="editorial",
            input_hash=base_document_hash,
            output_hash=hash_prd_text(_prd_text() + new_text_suffix),
            applied_changes=["copy-polish"],
        )

    state = save_prd_revision(
        state,
        prd_text=_prd_text() + new_text_suffix,
        revision_context=context,
        change=change,
        metric=_metric(),
        product_area="cashier",
        product_area_confirmed=True,
    )

    assert state.revision_context == context
    assert determine_next_action(state).value == expected_next_action
    assert expected_stale_keys <= set(stale_check_keys(state))
    for key in expected_rebased_keys:
        check = state.checks[key]
        if key in {PRODUCT_CHECK_KEY, SEQUENTIAL_CHECK_KEY, USER_FULL_READ_KEY}:
            assert check.basis == current_product_review_basis(state)
        elif key == LANGUAGE_CHECK_KEY:
            assert check.basis == current_document_basis(state)
        elif key == ARCHITECTURE_CHECK_KEY:
            assert check.basis == current_chief_architect_basis(state)
    if label == "initial":
        assert state.document_revision == 1
        assert state.prd_hash == hash_prd_text(_prd_text() + new_text_suffix)
        assert state.stage is ProcessStage.TEMPLATE_CHECK
    elif label == "user-product":
        assert state.boundary_register.version == 3
    elif label == "ai-slops-editorial":
        with pytest.raises(StateTransitionError):
            record_role_result(
                state,
                RoleResult(
                    role=RoleName.AI_SLOPS_HUNTER,
                    basis=current_document_basis(state),
                    launch_id="lang-repeat",
                    verdict=RoleVerdict.PASS,
                ),
            )


@pytest.mark.parametrize(
    "revision_context, prd_text, change",
    [
        (
            RevisionContext(
                origin="user",
                kind="product",
                question_id="missing-question",
                decision_key="missing-decision",
                answer_ids=["missing-answer"],
            ),
            _prd_text() + "\nBroken product change.\n",
            ChangeClassification(kind=ChangeKind.PRODUCT, reason="broken"),
        ),
        (
            RevisionContext(
                origin="ai-slops",
                kind="editorial",
                input_hash="sha256:" + "0" * 64,
                output_hash="sha256:" + "1" * 64,
                applied_changes=["copy-polish"],
            ),
            _prd_text() + "\nAI polish.\n",
            ChangeClassification(kind=ChangeKind.EDITORIAL, reason="broken"),
        ),
        (
            RevisionContext(
                origin="devils-advocate",
                kind="editorial",
                decision_key="decision-2",
                answer_ids=["a-2"],
                applied_changes=["missing-finding"],
            ),
            _prd_text() + "\nDA editorial pass.\n",
            ChangeClassification(kind=ChangeKind.EDITORIAL, reason="broken"),
        ),
        (
            RevisionContext(
                origin="chief-architect",
                kind="editorial",
                decision_key="decision-2",
                answer_ids=["a-2"],
                applied_changes=["missing-finding"],
            ),
            _prd_text() + "\nChief editorial pass.\n",
            ChangeClassification(kind=ChangeKind.EDITORIAL, reason="broken"),
        ),
    ],
)
def test_revision_context_rejects_false_provenance(
    revision_context: RevisionContext,
    prd_text: str,
    change: ChangeClassification,
) -> None:
    state = _approved_state()
    if revision_context.origin in {"devils-advocate", "chief-architect"}:
        state = (
            _devils_state_with_finding_with_boundary_answer()
            if revision_context.origin == "devils-advocate"
            else _chief_state_with_finding_with_boundary_answer()
        )
    elif revision_context.kind == "product":
        state = _approved_state_with_boundary_answer()

    with pytest.raises(StateTransitionError):
        save_prd_revision(
            state,
            prd_text=prd_text,
            revision_context=revision_context,
            change=change,
            metric=_metric(),
            product_area="cashier",
            product_area_confirmed=True,
        )


@pytest.mark.ac("AC-FLOW-01")
def test_closure_review_rejects_unrelated_new_findings() -> None:
    state = _language_ready_state()
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-1",
            verdict=RoleVerdict.FAIL,
            review_kind=ReviewKind.FULL,
            findings=[ReviewFinding(id="F1", location="scope", practical_risk="risk")],
        ),
    )

    with pytest.raises(StateTransitionError):
        record_role_result(
            state,
            RoleResult(
                role=RoleName.DEVILS_ADVOCATE_PM,
                basis=current_product_review_basis(state),
                launch_id="da-2",
                verdict=RoleVerdict.PASS,
                review_kind=ReviewKind.CLOSURE,
                findings=[ReviewFinding(id="F2", location="scope", practical_risk="new risk")],
            ),
        )


def test_devils_advocate_closure_chain_uses_current_revision_and_blocks_repeat() -> None:
    state = _devils_state_with_finding_with_boundary_answer()
    state = save_prd_revision(
        state,
        prd_text=_prd_text() + "\nDA editorial correction.\n",
        revision_context=RevisionContext(
            origin="devils-advocate",
            kind="editorial",
            decision_key="decision-2",
            answer_ids=["a-2"],
            applied_changes=["D1"],
        ),
        change=ChangeClassification(kind=ChangeKind.EDITORIAL, reason="correction"),
        metric=state.metric,
        product_area=state.product_area,
        product_area_confirmed=state.product_area_confirmed,
        open_questions=list(state.open_questions),
    )
    state, _ = record_template_check_result(state, passed=True)
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.AI_SLOPS_HUNTER,
            basis=current_document_basis(state),
            launch_id="lang-closure",
            verdict=RoleVerdict.PASS,
        ),
    )
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-closure",
            verdict=RoleVerdict.PASS,
            review_kind=ReviewKind.CLOSURE,
            findings=[ReviewFinding(id="D1", location="scope", practical_risk="risk")],
        ),
    )

    assert state.devils_advocate_cycle.closure_status is CheckStatus.PASS
    with pytest.raises(StateTransitionError):
        record_role_result(
            state,
            RoleResult(
                role=RoleName.DEVILS_ADVOCATE_PM,
                basis=current_product_review_basis(state),
                launch_id="da-closure-2",
                verdict=RoleVerdict.PASS,
                review_kind=ReviewKind.CLOSURE,
                findings=[ReviewFinding(id="D1", location="scope", practical_risk="risk")],
            ),
        )


def test_devils_advocate_closure_rejects_unrelated_finding_after_correction() -> None:
    state = _devils_state_with_finding_with_boundary_answer()
    state = save_prd_revision(
        state,
        prd_text=_prd_text() + "\nDA editorial correction.\n",
        revision_context=RevisionContext(
            origin="devils-advocate",
            kind="editorial",
            decision_key="decision-2",
            answer_ids=["a-2"],
            applied_changes=["D1"],
        ),
        change=ChangeClassification(kind=ChangeKind.EDITORIAL, reason="correction"),
        metric=state.metric,
        product_area=state.product_area,
        product_area_confirmed=state.product_area_confirmed,
        open_questions=list(state.open_questions),
    )
    state, _ = record_template_check_result(state, passed=True)
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.AI_SLOPS_HUNTER,
            basis=current_document_basis(state),
            launch_id="lang-closure",
            verdict=RoleVerdict.PASS,
        ),
    )

    with pytest.raises(StateTransitionError):
        record_role_result(
            state,
            RoleResult(
                role=RoleName.DEVILS_ADVOCATE_PM,
                basis=current_product_review_basis(state),
                launch_id="da-closure-bad",
                verdict=RoleVerdict.PASS,
                review_kind=ReviewKind.CLOSURE,
                findings=[ReviewFinding(id="F2", location="scope", practical_risk="new risk")],
            ),
        )


@pytest.mark.ac("AC-FLOW-02")
def test_explicit_extra_devils_advocate_review_is_one_time() -> None:
    state = _language_ready_state()
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-1",
            verdict=RoleVerdict.PASS,
            review_kind=ReviewKind.FULL,
        ),
    )
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-2",
            verdict=RoleVerdict.PASS,
            review_kind=ReviewKind.EXTRA,
        ),
    )

    with pytest.raises(StateTransitionError):
        record_role_result(
            state,
            RoleResult(
                role=RoleName.DEVILS_ADVOCATE_PM,
                basis=current_product_review_basis(state),
                launch_id="da-3",
                verdict=RoleVerdict.PASS,
                review_kind=ReviewKind.EXTRA,
            ),
        )


@pytest.mark.ac("AC-FLOW-03")
@pytest.mark.ac("AC-FLOW-08")
def test_sequential_skip_is_visible_and_does_not_block_user_full_read() -> None:
    state = _language_ready_state()
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-1",
            verdict=RoleVerdict.PASS,
            review_kind=ReviewKind.FULL,
        ),
    )
    state, _ = record_sequential_result(
        state,
        status=CheckStatus.SKIPPED_UNAVAILABLE,
        summary="Дополнительная логическая проверка недоступна",
    )

    assert state.stage.value == "user-review"
    assert is_ready_for_user_full_read(state) is True


@pytest.mark.ac("AC-SRC-07")
def test_template_checker_allows_unconfirmed_product_area_but_approval_does_not() -> None:
    passed, findings = run_template_check(
        _prd_text(),
        metric=_metric(),
        product_area_confirmed=False,
    )
    state = _approved_state().model_copy(
        update={"prd_status": PrdStatus.REVIEW, "product_area_confirmed": False},
        deep=True,
    )

    assert passed is True
    assert findings == []
    assert is_ready_for_approval(state, _readiness()) is False


@pytest.mark.ac("AC-FLOW-04")
@pytest.mark.ac("AC-STATE-01")
def test_next_action_waits_for_user_after_failed_template_check() -> None:
    state, _ = record_template_check_result(_written_state(), passed=False)

    assert state.stage is ProcessStage.AWAITING_USER
    assert determine_next_action(state).value == "ask-user"


@pytest.mark.ac("AC-FLOW-04")
@pytest.mark.ac("AC-STATE-01")
def test_next_action_waits_for_user_after_failed_product_review() -> None:
    state = _language_ready_state()
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-fail",
            verdict=RoleVerdict.FAIL,
            review_kind=ReviewKind.FULL,
            findings=[ReviewFinding(id="F1", location="scope", practical_risk="risk")],
        ),
    )

    assert state.stage is ProcessStage.AWAITING_USER
    assert determine_next_action(state).value == "ask-user"


@pytest.mark.ac("AC-AGENT-04")
def test_role_result_and_timeline_include_role_verdict_hash_and_launch_id() -> None:
    state = _written_state()
    state, event = record_role_result(
        state,
        RoleResult(
            role=RoleName.AI_SLOPS_HUNTER,
            basis=current_document_basis(state),
            launch_id="lang-1",
            verdict=RoleVerdict.PASS,
        ),
    )

    assert event.actor == "ai-slops-hunter"
    assert event.verdict == "pass"
    assert event.document_hash == state.document_hash
    assert event.agent_id == "lang-1"


@pytest.mark.ac("AC-FLOW-07")
def test_editorial_change_invalidates_language_user_read_and_architecture_only() -> None:
    state = _approved_state_with_boundary_answer()

    state = save_prd_revision(
        state,
        prd_text=_prd_text() + "\nSmall copy edit.\n",
        revision_context=RevisionContext(origin="user", kind="editorial"),
        change=ChangeClassification(kind=ChangeKind.EDITORIAL, reason="copy"),
    )

    assert set(stale_check_keys(state)) == {
        TEMPLATE_CHECK_KEY,
        LANGUAGE_CHECK_KEY,
        USER_FULL_READ_KEY,
        ARCHITECTURE_CHECK_KEY,
    }
    assert PRODUCT_CHECK_KEY not in stale_check_keys(state)
    assert SEQUENTIAL_CHECK_KEY not in stale_check_keys(state)


@pytest.mark.ac("AC-FLOW-07")
def test_product_change_invalidates_product_cycle_and_sequential() -> None:
    state = _approved_state_with_boundary_answer()

    state = save_prd_revision(
        state,
        prd_text=_prd_text() + "\nNew product rule.\n",
        revision_context=RevisionContext(
            origin="user",
            kind="product",
            question_id="q-2",
            decision_key="decision-2",
            answer_ids=["a-2"],
        ),
        change=ChangeClassification(kind=ChangeKind.PRODUCT, reason="new rule"),
    )

    assert state.boundary_register.version == 3
    assert set(stale_check_keys(state)) == {
        LANGUAGE_CHECK_KEY,
        PRODUCT_CHECK_KEY,
        SEQUENTIAL_CHECK_KEY,
        USER_FULL_READ_KEY,
        ARCHITECTURE_CHECK_KEY,
    }


def test_reused_product_answer_is_rejected_and_fresh_replacement_is_accepted() -> None:
    state = _approved_state_with_boundary_answer()
    state = save_prd_revision(
        state,
        prd_text=_prd_text() + "\nInitial product revision.\n",
        revision_context=RevisionContext(
            origin="user",
            kind="product",
            question_id="q-2",
            decision_key="decision-2",
            answer_ids=["a-2"],
        ),
        change=ChangeClassification(kind=ChangeKind.PRODUCT, reason="initial"),
    )
    state = save_prd_revision(
        state,
        prd_text=_prd_text() + "\nEditorial follow-up.\n",
        revision_context=RevisionContext(origin="user", kind="editorial"),
        change=ChangeClassification(kind=ChangeKind.EDITORIAL, reason="follow-up"),
        metric=state.metric,
        product_area=state.product_area,
        product_area_confirmed=state.product_area_confirmed,
        open_questions=list(state.open_questions),
    )
    cycle_before_reuse = state.devils_advocate_cycle.model_copy(deep=True)

    with pytest.raises(StateTransitionError):
        save_prd_revision(
            state,
            prd_text=_prd_text() + "\nReuse attempt.\n",
            revision_context=RevisionContext(
                origin="user",
                kind="product",
                question_id="q-2",
                decision_key="decision-2",
                answer_ids=["a-2"],
            ),
            change=ChangeClassification(kind=ChangeKind.PRODUCT, reason="reuse"),
        )

    assert state.devils_advocate_cycle == cycle_before_reuse

    state = register_intake_answer(
        state,
        _fresh_replacement_answer(),
        boundary_updates=_fresh_replacement_answer().boundary_updates,
    )
    state = save_prd_revision(
        state,
        prd_text=_prd_text() + "\nFresh product revision.\n",
        revision_context=RevisionContext(
            origin="user",
            kind="product",
            question_id="q-2",
            decision_key="decision-2",
            answer_ids=["a-9"],
        ),
        change=ChangeClassification(kind=ChangeKind.PRODUCT, reason="fresh"),
    )

    assert "a-2" in state.consumed_product_answer_ids
    assert "a-9" in state.consumed_product_answer_ids
    assert state.boundary_register.version == 4


@pytest.mark.parametrize(
    "origin,builder,revision_context,mutations",
    [
        (
            "user",
            _approved_state_with_boundary_answer,
            lambda state: RevisionContext(origin="user", kind="editorial"),
            {
                "metric": lambda state: state.metric.model_copy(
                    update={"target_value": "0.30"},
                    deep=True,
                )
            },
        ),
        (
            "ai-slops",
            _approved_state_with_boundary_answer,
            lambda state: RevisionContext(
                origin="ai-slops",
                kind="editorial",
                input_hash=current_document_basis(state).document_hash,
                output_hash=hash_prd_text(_prd_text() + "\nAI copy edit.\n"),
                applied_changes=["copy"],
            ),
            {"product_area": lambda state: "different-area"},
        ),
        (
            "devils-advocate",
            _devils_state_with_finding_with_boundary_answer,
            lambda state: RevisionContext(
                origin="devils-advocate",
                kind="editorial",
                decision_key="decision-2",
                answer_ids=["a-2"],
                applied_changes=["D1"],
            ),
            {"product_area_confirmed": lambda state: not state.product_area_confirmed},
        ),
        (
            "chief-architect",
            _chief_state_with_finding_with_boundary_answer,
            lambda state: RevisionContext(
                origin="chief-architect",
                kind="editorial",
                decision_key="decision-2",
                answer_ids=["a-2"],
                applied_changes=["C1"],
            ),
            {
                "open_questions": lambda state: [
                    OpenQuestion(id="q-extra", question="Why?", impact="scope")
                ]
            },
        ),
    ],
)
def test_editorial_revisions_reject_protected_field_mutations(
    origin: str,
    builder,
    revision_context,
    mutations,
) -> None:
    state = builder()
    context = revision_context(state)
    kwargs = {
        "metric": state.metric,
        "product_area": state.product_area,
        "product_area_confirmed": state.product_area_confirmed,
        "open_questions": list(state.open_questions),
    }
    for key, mutate in mutations.items():
        kwargs[key] = mutate(state)

    with pytest.raises(StateTransitionError):
        save_prd_revision(
            state,
            prd_text=_prd_text() + f"\n{origin} editorial mutation.\n",
            revision_context=context,
            change=ChangeClassification(kind=ChangeKind.EDITORIAL, reason="mutation"),
            **kwargs,
        )


def test_editorial_revisions_allow_unchanged_protected_fields() -> None:
    state = _approved_state_with_boundary_answer()
    state = save_prd_revision(
        state,
        prd_text=_prd_text() + "\nUser editorial copy edit.\n",
        revision_context=RevisionContext(origin="user", kind="editorial"),
        change=ChangeClassification(kind=ChangeKind.EDITORIAL, reason="copy"),
        metric=state.metric,
        product_area=state.product_area,
        product_area_confirmed=state.product_area_confirmed,
        open_questions=list(state.open_questions),
    )

    assert state.document_revision == 2


def test_product_revisions_can_change_protected_fields_with_fresh_provenance() -> None:
    state = _approved_state_with_boundary_answer()
    state = save_prd_revision(
        state,
        prd_text=_prd_text() + "\nProduct revision with field changes.\n",
        revision_context=RevisionContext(
            origin="user",
            kind="product",
            question_id="q-2",
            decision_key="decision-2",
            answer_ids=["a-2"],
        ),
        change=ChangeClassification(kind=ChangeKind.PRODUCT, reason="fields"),
        metric=state.metric.model_copy(update={"target_value": "0.30"}, deep=True),
        product_area="cashier-v2",
        product_area_confirmed=False,
        open_questions=[OpenQuestion(id="q-product", question="Which target?", impact="scope")],
    )

    assert state.metric.target_value == "0.30"
    assert state.product_area == "cashier-v2"
    assert state.product_area_confirmed is False
    assert state.open_questions[0].id == "q-product"


@pytest.mark.ac("AC-FLOW-04")
def test_open_question_and_proposed_metric_block_approved() -> None:
    state = _review_ready_state(metric_state="proposed")
    state = add_open_question(
        state,
        OpenQuestion(id="q1", question="Which limit?", impact="Changes scope"),
    )

    assert is_ready_for_approval(state, _readiness()) is False


@pytest.mark.ac("AC-FLOW-05")
def test_user_full_read_and_chief_architect_bind_the_same_basis() -> None:
    state = _review_ready_state()
    state = confirm_user_full_read(state)
    basis = current_chief_architect_basis(state)
    state = approve_with_chief_architect(
        state,
        RoleResult(
            role=RoleName.CHIEF_ARCHITECT,
            basis=basis,
            launch_id="chief-1",
            verdict=RoleVerdict.APPROVE,
        ),
        _readiness(),
    )

    assert state.prd_status is PrdStatus.APPROVED
    assert state.user_full_read is not None
    assert state.user_full_read.basis == basis.product_review


@pytest.mark.ac("AC-FLOW-06")
def test_risk_decision_without_prd_edit_only_stales_chief_architect() -> None:
    state = _approved_state()

    state = record_risk_decision(state, decision_text="Accepted risk", changes_prd=False)

    assert stale_check_keys(state) == [ARCHITECTURE_CHECK_KEY]
    assert state.risk_decision is not None


@pytest.mark.ac("AC-SRC-03")
@pytest.mark.ac("AC-FLOW-07")
def test_canonical_source_change_invalidates_template_and_publication() -> None:
    state = _approved_state()

    state = apply_canonical_source_change(state, {SourceName.METRIC_TREE: "metrics-2"})

    assert state.prd_status is PrdStatus.REVIEW
    assert state.publication_approval is None
    assert TEMPLATE_CHECK_KEY in stale_check_keys(state)
    assert determine_next_action(state).value == "run-template-check"


@pytest.mark.ac("AC-STATE-01")
def test_next_action_restores_current_step() -> None:
    state = _written_state()

    assert determine_next_action(state).value == "run-language-review"


def test_targeted_binding_stales_approved_checks_but_repeat_is_noop() -> None:
    from prd_flow.contracts import CanonicalSourceBinding
    from prd_flow.state_machine import bind_canonical_sources

    state = _approved_state()
    bindings = {
        name: CanonicalSourceBinding(
            configured_url=f"https://example.test/{name.value}",
            outcome="snapshot",
            snapshot_id=f"{name.value}-1234",
            remote_version=version,
        )
        for name, version in state.source_versions.items()
    }
    state = state.model_copy(update={"canonical_source_bindings": bindings})
    assert bind_canonical_sources(state, bindings) is state
    changed = dict(bindings)
    changed[SourceName.METRIC_TREE] = bindings[SourceName.METRIC_TREE].model_copy(
        update={"snapshot_id": "metric_tree-5678"}
    )
    updated = bind_canonical_sources(state, changed)
    assert updated.prd_status is PrdStatus.REVIEW
    assert updated.publication_approval is None
    assert TEMPLATE_CHECK_KEY in stale_check_keys(updated)
    assert updated.next_action.value == "run-template-check"
    assert updated.product_area_confirmed == state.product_area_confirmed
    assert updated.metric == state.metric


@pytest.mark.ac("AC-STATE-05")
def test_user_full_read_is_separate_from_publication_confirmation() -> None:
    state = _review_ready_state()
    state = confirm_user_full_read(state)

    assert state.user_full_read is not None
    assert state.publication_approval is None
    assert state.user_full_read.basis.document.document_hash == hash_prd_text(_prd_text())


def test_record_template_check_result_rejects_stale_hashes_and_snapshot() -> None:
    state = _written_state()

    with pytest.raises(StateTransitionError):
        record_template_check_result(state, passed=True, prd_hash="sha256:" + "0" * 64)
    with pytest.raises(StateTransitionError):
        record_template_check_result(state, passed=True, template_hash="sha256:" + "0" * 64)
    with pytest.raises(StateTransitionError):
        record_template_check_result(state, passed=True, contract_hash="sha256:" + "0" * 64)
    with pytest.raises(StateTransitionError):
        record_template_check_result(state, passed=True, prd_revision=state.prd_revision - 1)
    with pytest.raises(StateTransitionError):
        record_template_check_result(state, passed=True, template_snapshot_id="snapshot-old")


def test_intake_replacement_keeps_topic_closed_and_updates_links() -> None:
    state = create_session_state(
        session_id="session-1",
        prd_id="prd-1",
        document_ref="doc-ref",
        initial_request="Need PRD",
        source_versions=_source_versions(),
        initial_turn=InitialTurn(
            question=_intake_question(
                "audience_problem_outcome",
                1,
                changed_fields=["audience", "problem", "expected_outcome"],
            ),
            answer=_intake_answer(
                "audience_problem_outcome",
                1,
                changed_fields=["audience", "problem", "expected_outcome"],
                boundary_updates={
                    "audience": "Adult players",
                    "problem": "Unexpected deposit friction",
                    "expected_outcome": "A safer and clearer deposit flow",
                },
            ),
            boundary_updates={
                "audience": "Adult players",
                "problem": "Unexpected deposit friction",
                "expected_outcome": "A safer and clearer deposit flow",
            },
        ),
    )
    replacement = _intake_answer(
        "audience_problem_outcome",
        1,
        changed_fields=["audience", "problem", "expected_outcome"],
        boundary_updates={
            "audience": "Adult players v2",
            "problem": "Unexpected deposit friction",
            "expected_outcome": "A clearer deposit flow",
        },
        supersedes_answer_id="a-1",
    ).model_copy(update={"answer_id": "a-2", "decision_key": "decision-1"}, deep=True)

    state = register_intake_answer(
        state,
        replacement,
        boundary_updates=replacement.boundary_updates,
    )

    assert state.intake_questions[0].status == "answered"
    assert state.intake_questions[0].answer_id == "a-2"
    assert state.boundary_register.answer_links["audience"] == ["a-2"]


def test_intake_question_rejects_second_pending_and_completed_intake() -> None:
    state = create_session_state(
        session_id="session-1",
        prd_id="prd-1",
        document_ref="doc-ref",
        initial_request="Need PRD",
        source_versions=_source_versions(),
        initial_turn=InitialTurn(
            question=_intake_question("audience_problem_outcome", 1),
            answer=_intake_answer("audience_problem_outcome", 1),
        ),
    )
    state = register_intake_question(state, _intake_question("scope", 2))

    with pytest.raises(StateTransitionError):
        register_intake_question(state, _intake_question("primary_scenario", 3))
    with pytest.raises(StateTransitionError):
        register_intake_question(_active_prd_state(), _intake_question("scope", 9))


def test_ai_slops_and_devils_advocate_limits_on_same_basis() -> None:
    state = _written_state()
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.AI_SLOPS_HUNTER,
            basis=current_document_basis(state),
            launch_id="lang-1",
            verdict=RoleVerdict.PASS,
        ),
    )

    with pytest.raises(StateTransitionError):
        record_role_result(
            state,
            RoleResult(
                role=RoleName.AI_SLOPS_HUNTER,
                basis=current_document_basis(state),
                launch_id="lang-2",
                verdict=RoleVerdict.PASS,
            ),
        )

    state = _language_ready_state()
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-1",
            verdict=RoleVerdict.PASS,
            review_kind=ReviewKind.FULL,
        ),
    )

    with pytest.raises(StateTransitionError):
        record_role_result(
            state,
            RoleResult(
                role=RoleName.DEVILS_ADVOCATE_PM,
                basis=current_product_review_basis(state),
                launch_id="da-2",
                verdict=RoleVerdict.PASS,
                review_kind=ReviewKind.FULL,
            ),
        )


def test_directional_and_not_applicable_metrics_require_user_confirmation() -> None:
    state = _approved_state()
    state = state.model_copy(
        update={
            "metric": state.metric.model_copy(
                update={
                    "target_kind": MetricTargetKind.DIRECTIONAL,
                    "target_source": "canonical",
                },
                deep=True,
            )
        },
        deep=True,
    )
    assert is_ready_for_approval(state, _readiness()) is False

    confirmed = state.model_copy(
        update={
            "metric": state.metric.model_copy(
                update={
                    "target_kind": MetricTargetKind.DIRECTIONAL,
                    "target_source": "user",
                },
                deep=True,
            )
        },
        deep=True,
    )
    assert is_ready_for_approval(confirmed, _readiness()) is True
