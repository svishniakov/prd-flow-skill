from __future__ import annotations

from datetime import UTC, datetime

import pytest

from prd_flow.canonical_sources import CanonicalReadiness
from prd_flow.contracts import (
    CheckStatus,
    InitialTurn,
    IntakeAnswerRecord,
    IntakeQuestionRecord,
    MetricDefinition,
    MetricSource,
    MetricState,
    PrdStatus,
    PublicationApproval,
    PublicationOperation,
    PublicationTarget,
    RevisionContext,
    RoleName,
    RoleResult,
    RoleVerdict,
    SourceName,
)
from prd_flow.paths import PathSafetyError
from prd_flow.publication import (
    PublicationBlocked,
    PublicationResponse,
    build_publication_request,
    consume_publication_approval,
    record_publication_success,
    validate_publication_allowed,
)
from prd_flow.redaction import hash_prd_text
from prd_flow.state_machine import (
    approve_with_chief_architect,
    build_dry_run_generation_packet,
    confirm_publication,
    confirm_user_full_read,
    create_session_state,
    current_chief_architect_basis,
    current_document_basis,
    current_product_review_basis,
    record_canonical_sources_check,
    record_dry_run,
    record_role_result,
    record_sequential_result,
    record_template_check_result,
    register_intake_answer,
    register_intake_question,
    save_prd_revision,
)
from prd_flow.template_checker import load_builtin_template, template_contract_hash


def _approved_state(
    local_prd_text=(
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
        "## Критерии приёмки\n- The flow is understandable.\n\n"
        "## Риски и решения\nKnown trade-offs only.\n"
    ),
):
    state = _completed_intake_state()
    packet = build_dry_run_generation_packet(state, candidate_hash=hash_prd_text(local_prd_text))
    state = record_dry_run(state, packet)
    state = save_prd_revision(
        state,
        prd_text=local_prd_text,
        revision_context=RevisionContext(origin="initial"),
        metric=MetricDefinition(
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
            state=MetricState.CONFIRMED,
        ),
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
    state = record_canonical_sources_check(
        state,
        CanonicalReadiness(
            prd_template_available=True,
            product_area_confirmed=True,
            primary_metric_confirmed=True,
        ),
    )
    state, _ = record_template_check_result(state, passed=True)
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.AI_SLOPS_HUNTER,
            basis=current_document_basis(state),
            launch_id="lang-1",
            verdict=RoleVerdict.PASS,
        ),
    )
    state, _ = record_role_result(
        state,
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=current_product_review_basis(state),
            launch_id="da-1",
            verdict=RoleVerdict.PASS,
            review_kind="full",
        ),
    )
    state, _ = record_sequential_result(state, status=CheckStatus.PASS, summary="ok")
    state = confirm_user_full_read(state)
    state = approve_with_chief_architect(
        state,
        RoleResult(
            role=RoleName.CHIEF_ARCHITECT,
            basis=current_chief_architect_basis(state),
            launch_id="chief-1",
            verdict=RoleVerdict.APPROVE,
        ),
        CanonicalReadiness(
            prd_template_available=True,
            product_area_confirmed=True,
            primary_metric_confirmed=True,
        ),
    )
    approval = PublicationApproval(
        basis=current_chief_architect_basis(state),
        local_prd_hash=state.document_hash,
        operation=PublicationOperation.UPDATE,
        target_ref="target-update",
        confirmed_at=datetime.now(UTC),
    )
    return confirm_publication(state, approval=approval)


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
) -> IntakeAnswerRecord:
    return IntakeAnswerRecord(
        answer_id=f"a-{index}",
        question_id=f"q-{index}",
        topic=topic,
        decision_key=f"decision-{index}",
        answer_text=f"answer-{index}",
        changed_boundary_fields=list(changed_fields or []),
        boundary_updates=dict(boundary_updates or {}),
    )


def _completed_intake_state() -> object:
    state = create_session_state(
        session_id="session-1",
        prd_id="prd-1",
        document_ref="doc-ref",
        initial_request="Need PRD",
        source_versions={
            SourceName.PRD_TEMPLATE: "template-1",
            SourceName.PRODUCT_AREAS: "areas-1",
            SourceName.METRIC_TREE: "metrics-1",
        },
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
        state = register_intake_answer(state, _intake_answer(topic, index))
    return state


@pytest.mark.ac("AC-FLOW-09")
def test_publication_is_blocked_for_review_and_missing_confirmation() -> None:
    approved = _approved_state()

    with pytest.raises(PublicationBlocked):
        validate_publication_allowed(
            approved.model_copy(update={"prd_status": PrdStatus.REVIEW}),
            local_prd_text=approved.document_hash and "# PRD\n",
            operation=PublicationOperation.UPDATE,
            target_ref="target-update",
        )
    with pytest.raises(PublicationBlocked):
        validate_publication_allowed(
            approved.model_copy(update={"publication_approval": None}),
            local_prd_text="# PRD\n",
            operation=PublicationOperation.UPDATE,
            target_ref="target-update",
        )


@pytest.mark.ac("AC-FLOW-09")
@pytest.mark.ac("AC-STATE-05")
def test_publication_confirmation_is_bound_to_hash_operation_and_target() -> None:
    approved = _approved_state()

    assert validate_publication_allowed(
        approved,
        local_prd_text=(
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
            "## Критерии приёмки\n- The flow is understandable.\n\n"
            "## Риски и решения\nKnown trade-offs only.\n"
        ),
        operation=PublicationOperation.UPDATE,
        target_ref="target-update",
    )
    with pytest.raises(PublicationBlocked):
        validate_publication_allowed(
            approved,
            local_prd_text="# PRD\nchanged\n",
            operation=PublicationOperation.UPDATE,
            target_ref="target-update",
        )
    with pytest.raises(PublicationBlocked):
        validate_publication_allowed(
            approved,
            local_prd_text="# PRD\n",
            operation=PublicationOperation.CREATE,
            target_ref="target-update",
        )
    with pytest.raises(PublicationBlocked):
        validate_publication_allowed(
            approved,
            local_prd_text="# PRD\n",
            operation=PublicationOperation.UPDATE,
            target_ref="other-target",
        )


@pytest.mark.ac("AC-FLOW-09")
def test_consumed_publication_confirmation_cannot_be_reused() -> None:
    consumed = consume_publication_approval(_approved_state())

    with pytest.raises(PublicationBlocked):
        validate_publication_allowed(
            consumed,
            local_prd_text="# PRD\n",
            operation=PublicationOperation.UPDATE,
            target_ref="target-update",
        )


@pytest.mark.ac("AC-FLOW-09")
def test_update_request_is_full_replacement_without_retry() -> None:
    request = build_publication_request(
        PublicationTarget(
            opaque_ref="target-update",
            operation=PublicationOperation.UPDATE,
            page="page-1",
        ),
        "# PRD\r\nFull text\n",
    )

    assert request.operation is PublicationOperation.UPDATE
    assert request.body_markdown == "# PRD\nFull text\n"
    assert request.retry is False


@pytest.mark.ac("AC-FLOW-09")
def test_create_request_uses_space_parent_title_and_success_records_url_version(tmp_path) -> None:
    target = PublicationTarget(
        opaque_ref="target-create",
        operation=PublicationOperation.CREATE,
        space="TEST",
        parent="parent-1",
        title="PRD title",
    )

    request = build_publication_request(target, "# PRD\n")
    result = record_publication_success(
        tmp_path / "private",
        target=target,
        response=PublicationResponse(url="https://confluence.example/pages/1", version="7"),
    )

    assert request.space == "TEST"
    assert request.parent == "parent-1"
    assert request.title == "PRD title"
    assert result.actual_url == "https://confluence.example/pages/1"
    assert result.actual_version == "7"


@pytest.mark.ac("AC-SRC-02")
@pytest.mark.ac("AC-FLOW-09")
def test_publication_result_rejects_private_root_inside_git_repo(tmp_path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    target = PublicationTarget(
        opaque_ref="target-create",
        operation=PublicationOperation.CREATE,
        space="TEST",
        title="PRD title",
    )

    with pytest.raises(PathSafetyError):
        record_publication_success(
            repo / ".prd-flow",
            target=target,
            response=PublicationResponse(url="https://confluence.example/pages/1", version="7"),
        )
