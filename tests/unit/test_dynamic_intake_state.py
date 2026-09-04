from __future__ import annotations

import pytest

from prd_flow.contracts import (
    AnswerRecord,
    IntakeAnswerRecord,
    IntakeQuestionRecord,
    IntakeStatus,
    NextAction,
    PrdStatus,
    ProductScope,
    ScopeBoundaryDecision,
)
from prd_flow.state_machine import (
    StateTransitionError,
    active_product_context,
    build_dry_run_generation_packet,
    commit_intake_turn,
    create_session_state,
    determine_next_action,
    record_dry_run,
    register_intake_answer,
    register_intake_question,
    require_active_prd,
    select_scope,
)


def _state() -> object:
    return create_session_state(
        session_id="session-1",
        prd_id="prd-1",
        document_ref="doc-ref",
        initial_request="Need PRD",
        source_versions={},
    )


def _question(
    index: int,
    topic: str = "audience_problem_outcome",
    *,
    changed_fields: list[str] | None = None,
    decision_key: str | None = None,
) -> IntakeQuestionRecord:
    return IntakeQuestionRecord(
        question_id=f"q-{index}",
        topic=topic,
        decision_key=decision_key or f"decision-{index}",
        context=f"context-{index}",
        decision=f"decision-{index}",
        reason=f"reason-{index}",
        question_text=f"question-{index}",
        changed_boundary_fields=list(changed_fields or []),
    )


def _answer(
    index: int,
    topic: str = "audience_problem_outcome",
    *,
    changed_fields: list[str] | None = None,
    boundary_updates: dict[str, object] | None = None,
    scope_boundary_decision: ScopeBoundaryDecision | None = None,
    supersedes_answer_id: str | None = None,
    decision_key: str | None = None,
) -> IntakeAnswerRecord:
    return IntakeAnswerRecord(
        answer_id=f"a-{index}",
        question_id=f"q-{index}",
        topic=topic,
        decision_key=decision_key or f"decision-{index}",
        answer_text=f"answer-{index}",
        changed_boundary_fields=list(changed_fields or []),
        boundary_updates=dict(boundary_updates or {}),
        scope_boundary_decision=scope_boundary_decision,
        supersedes_answer_id=supersedes_answer_id,
    )


def test_commit_intake_turn_stores_question_snapshot_and_limits_asks() -> None:
    state = _state()

    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
        ),
    )
    state = commit_intake_turn(
        state,
        question=_question(2, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            2,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults v2"},
            supersedes_answer_id="a-1",
            decision_key="decision-1",
        ),
    )

    assert state.questionnaire_items[0].ask_count == 2
    assert state.questionnaire_items[0].status == "answered"
    assert state.intake_questions[0].answer_id == "a-1"
    assert state.intake_answers[-1].answer_id == "a-2"
    with pytest.raises(StateTransitionError):
        register_intake_question(state, _question(1, changed_fields=["audience"]))


def test_commit_intake_turn_rejects_third_formulation() -> None:
    state = _state()
    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
        ),
    )
    state = commit_intake_turn(
        state,
        question=_question(2, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            2,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults v2"},
            supersedes_answer_id="a-1",
            decision_key="decision-1",
        ),
    )

    with pytest.raises(StateTransitionError):
        register_intake_question(state, _question(1, changed_fields=["audience"]))


def test_separate_scope_blocks_intake_until_scope_select() -> None:
    state = _state()
    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
            scope_boundary_decision=ScopeBoundaryDecision(
                scope_id="scope-2",
                decision="separate_scope",
                details="Need a second scope",
            ),
        ),
    )

    assert state.intake_status is IntakeStatus.AWAITING_SCOPE_CHOICE
    with pytest.raises(StateTransitionError):
        register_intake_question(state, _question(2, topic="scope"))

    state = select_scope(state, action="switch", scope_id="scope-2")
    assert state.active_scope_id == "scope-2"
    assert sum(1 for scope in state.product_scopes if scope.status == "active") == 1
    projection = active_product_context(state)
    assert projection["scope"]["scope_id"] == "scope-2"
    assert projection["boundary_version"] == state.boundary_register.version
    assert projection["input_context_snapshot"]["original_request"] == "Need PRD"
    assert projection["answer_records"] == []


def test_continue_current_keeps_alternative_scope_deferred() -> None:
    state = _state()
    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
            scope_boundary_decision=ScopeBoundaryDecision(
                scope_id="scope-2",
                decision="separate_scope",
                details="Keep as later scope",
            ),
        ),
    )

    updated = select_scope(state, action="continue_current")

    scopes = {scope.scope_id: scope.status for scope in updated.product_scopes}
    assert updated.active_scope_id == "scope-1"
    assert scopes == {"scope-1": "active", "scope-2": "deferred"}
    assert updated.scope_boundary_decisions[-1].action == "continue_current"
    assert updated.intake_status is IntakeStatus.DRY_RUN


def test_active_product_projection_excludes_open_replaced_and_deferred_records() -> None:
    state = _state()
    state = register_intake_question(state, _question(1, changed_fields=["audience"]))
    packet = build_dry_run_generation_packet(state, candidate_hash="sha256:" + "a" * 64)
    assert packet.gaps == ["question-1"]

    projection_state = state.model_copy(
        update={
            "product_scopes": [
                ProductScope(scope_id="scope-1", boundary_summary="Need PRD", status="active"),
                ProductScope(scope_id="scope-2", boundary_summary="Other", status="deferred"),
            ],
            "questionnaire_items": [
                state.questionnaire_items[0].model_copy(update={"status": "open"}, deep=True),
                state.questionnaire_items[0].model_copy(
                    update={"status": "replaced", "decision_key": "decision-x"},
                    deep=True,
                ),
            ],
            "answer_records": [],
        },
        deep=True,
    )
    projection = active_product_context(projection_state)
    assert projection["scope"]["scope_id"] == "scope-1"
    assert projection["boundary_version"] == projection_state.boundary_register.version
    assert projection["questionnaire_items"] == []


def test_dry_run_packet_and_record_validate_state() -> None:
    state = _state()
    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
        ),
    )
    packet = build_dry_run_generation_packet(
        state,
        candidate_hash="sha256:" + "a" * 64,
    )
    assert packet.boundary_version == state.boundary_register.version
    assert packet.active_answer_ids == ["a-1"]
    assert packet.gaps == []

    state = record_dry_run(state, packet)
    assert state.dry_run_result is not None
    assert state.dry_run_result.status == "passed"
    assert state.intake_status is IntakeStatus.COMPLETE


def test_next_action_uses_saved_state_for_dry_run_ready_intake() -> None:
    state = _state()
    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
        ),
    )

    assert state.intake_status is IntakeStatus.DRY_RUN
    assert state.next_action is NextAction.RUN_PRD_DRY_RUN
    assert determine_next_action(state) is NextAction.RUN_PRD_DRY_RUN


def test_dry_run_packet_rejects_boundary_version_drift() -> None:
    state = _state()
    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
        ),
    )
    packet = build_dry_run_generation_packet(
        state,
        candidate_hash="sha256:" + "a" * 64,
    )
    drifted_state = state.model_copy(
        update={
            "boundary_register": state.boundary_register.model_copy(
                update={"version": state.boundary_register.version + 1},
                deep=True,
            )
        },
        deep=True,
    )

    with pytest.raises(StateTransitionError, match="dry run boundary version is stale"):
        record_dry_run(drifted_state, packet)


def test_dry_run_failure_requires_gaps_and_product_correction_invalidates_basis() -> None:
    state = _state()
    state = register_intake_question(state, _question(1, changed_fields=["audience"]))
    packet = build_dry_run_generation_packet(
        state,
        candidate_hash="sha256:" + "a" * 64,
    )
    state = record_dry_run(state, packet)
    assert state.dry_run_result is not None
    assert state.dry_run_result.status == "failed"
    assert state.dry_run_result.gaps
    assert state.intake_status is IntakeStatus.IN_PROGRESS

    answered = register_intake_answer(
        state,
        _answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults v2"},
            decision_key="decision-1",
        ),
    )
    assert answered.dry_run_result is None
    assert answered.intake_status is IntakeStatus.IN_PROGRESS


def test_require_active_prd_rejects_inactive_basis() -> None:
    state = _state()
    with pytest.raises(StateTransitionError):
        require_active_prd(state)

    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
        ),
    )
    packet = build_dry_run_generation_packet(
        state,
        candidate_hash="sha256:" + "a" * 64,
    )
    state = record_dry_run(state, packet)
    state = state.model_copy(
        update={
            "document_hash": packet.candidate_hash,
            "document_revision": 1,
            "prd_hash": packet.candidate_hash,
            "prd_revision": 1,
            "prd_status": PrdStatus.REVIEW,
        },
        deep=True,
    )

    require_active_prd(state)


def test_require_active_prd_rejects_stale_active_answer_set() -> None:
    state = _state()
    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
        ),
    )
    packet = build_dry_run_generation_packet(
        state,
        candidate_hash="sha256:" + "a" * 64,
    )
    state = record_dry_run(state, packet)
    state = state.model_copy(
        update={
            "document_hash": packet.candidate_hash,
            "document_revision": 1,
            "prd_hash": packet.candidate_hash,
            "prd_revision": 1,
            "prd_status": PrdStatus.REVIEW,
        },
        deep=True,
    )
    drifted_state = state.model_copy(
        update={
            "answer_records": [
                *state.answer_records,
                AnswerRecord(
                    answer_id="a-2",
                    decision_key="decision-2",
                    scope_id="scope-1",
                    answer_text="A newer active answer",
                ),
            ]
        },
        deep=True,
    )

    with pytest.raises(StateTransitionError, match="stale"):
        require_active_prd(drifted_state)


def test_require_active_prd_rejects_incomplete_intake_even_with_matching_hash() -> None:
    state = _state()
    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"], decision_key="decision-1"),
        answer=_answer(
            1,
            changed_fields=["audience"],
            boundary_updates={"audience": "Adults"},
            decision_key="decision-1",
        ),
    )
    packet = build_dry_run_generation_packet(
        state,
        candidate_hash="sha256:" + "a" * 64,
    )
    state = record_dry_run(state, packet).model_copy(
        update={
            "document_hash": packet.candidate_hash,
            "document_revision": 1,
            "intake_status": IntakeStatus.IN_PROGRESS,
            "prd_hash": packet.candidate_hash,
            "prd_revision": 1,
            "prd_status": PrdStatus.REVIEW,
        },
        deep=True,
    )

    with pytest.raises(StateTransitionError, match="required"):
        require_active_prd(state)
