from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from prd_flow.contracts import (
    AnswerRecord,
    IntakeAnswerRecord,
    IntakeQuestionRecord,
    IntakeStatus,
    NextAction,
    PrdStatus,
    ProductScope,
    QuestionnaireItem,
    ScopeBoundaryDecision,
)
from prd_flow.redaction import hash_prd_text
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
    replace_active_scope_questionnaire_items,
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


@pytest.mark.ac("C3")
@pytest.mark.ac("C4")
def test_decisions_keep_partial_correction_sources_and_explicit_clears() -> None:
    updates = {"audience": "Игрок", "problem": "Неясен статус", "exceptions": ["Закрыто"]}
    state = commit_intake_turn(
        _state(),
        question=_question(1, changed_fields=list(updates)),
        answer=_answer(1, changed_fields=list(updates), boundary_updates=updates),
    )
    correction = _answer(
        1,
        changed_fields=["audience"],
        boundary_updates={"audience": "Игрок и оператор"},
        supersedes_answer_id="a-1",
    ).model_copy(update={"answer_id": "a-2"})
    state = register_intake_answer(state, correction)
    decisions = active_product_context(state)["decisions"]
    assert decisions["audience"] == {
        "value": "Игрок и оператор",
        "source_answer_id": "a-2",
        "decision_key": "decision-1",
    }
    assert decisions["problem"] == {
        "value": "Неясен статус",
        "source_answer_id": "a-1",
        "decision_key": "decision-1",
    }
    assert decisions["exceptions"]["source_answer_id"] == "a-1"
    assert "expected_outcome" not in decisions
    assert state.intake_answers[0].status == "superseded"

    clearing = correction.model_copy(
        update={
            "answer_id": "a-3",
            "supersedes_answer_id": "a-2",
            "changed_boundary_fields": ["audience", "exceptions"],
            "boundary_updates": {"audience": None, "exceptions": []},
        }
    )
    cleared = active_product_context(register_intake_answer(state, clearing))["decisions"]
    assert cleared["audience"] == {
        "value": None,
        "source_answer_id": "a-3",
        "decision_key": "decision-1",
    }
    assert cleared["exceptions"] == {
        "value": [],
        "source_answer_id": "a-3",
        "decision_key": "decision-1",
    }
    assert cleared["problem"] == decisions["problem"]
    assert "expected_outcome" not in cleared


@pytest.mark.ac("C6")
def test_decisions_use_storage_order_replace_lists_and_ignore_service_fields() -> None:
    state = _state()
    for index, updates in enumerate(
        [
            {"audience": "Игрок", "scenarios": ["Игрок пишет", "Оператор отвечает"]},
            {"audience": "Обе роли", "scenarios": ["Обе роли видят статус"]},
        ],
        start=1,
    ):
        state = commit_intake_turn(
            state,
            question=_question(index, changed_fields=list(updates)),
            answer=_answer(index, changed_fields=list(updates), boundary_updates=updates),
        )
    state.intake_answers[0].answered_at = datetime(2030, 1, 1, tzinfo=UTC)
    state.intake_answers[1].answered_at = datetime(2020, 1, 1, tzinfo=UTC)
    state.intake_answers[1].boundary_updates.update(
        {
            "version": 999,
            "original_request": "old",
            "answer_links": {},
            "answered_question_ids": ["q-1"],
            "unknown": "hidden",
        }
    )
    state.intake_answers.append(
        _answer(3, boundary_updates={"problem": "Pending"}).model_copy(
            update={"status": "pending"},
        )
    )
    before = state.model_dump(mode="json")
    decisions = active_product_context(state)["decisions"]
    assert decisions == {
        "audience": {
            "value": "Обе роли",
            "source_answer_id": "a-2",
            "decision_key": "decision-2",
        },
        "scenarios": {
            "value": ["Обе роли видят статус"],
            "source_answer_id": "a-2",
            "decision_key": "decision-2",
        },
    }
    assert state.model_dump(mode="json") == before
    decisions["scenarios"]["value"].append("Caller mutation")
    assert state.model_dump(mode="json") == before


@pytest.mark.ac("C8")
def test_decisions_read_is_pure_and_correction_requires_fresh_dry_run() -> None:
    state = commit_intake_turn(
        _state(),
        question=_question(1, changed_fields=["audience", "problem"]),
        answer=_answer(
            1,
            changed_fields=["audience", "problem"],
            boundary_updates={"audience": "Игрок", "problem": "Неясен статус"},
        ),
    )
    before = state.model_dump(mode="json")
    projection = active_product_context(state)
    packet = build_dry_run_generation_packet(state, candidate_hash="sha256:" + "a" * 64)
    assert active_product_context(state) == projection
    assert build_dry_run_generation_packet(state, candidate_hash=packet.candidate_hash) == packet
    assert state.model_dump(mode="json") == before
    state = record_dry_run(state, packet)
    assert state.dry_run_result.status == "passed"

    correction = _answer(
        1,
        changed_fields=["audience"],
        boundary_updates={"audience": "Игрок и оператор"},
        supersedes_answer_id="a-1",
    ).model_copy(update={"answer_id": "a-2"})
    corrected = register_intake_answer(state, correction)
    with pytest.raises(StateTransitionError, match="stale"):
        record_dry_run(corrected, packet)
    fresh = build_dry_run_generation_packet(corrected, candidate_hash=packet.candidate_hash)
    assert fresh.context_hash != packet.context_hash
    assert fresh.projection_hash != packet.projection_hash
    accepted = record_dry_run(corrected, fresh)
    assert accepted.dry_run_result.status == "passed"
    assert accepted.dry_run_result.context_hash == fresh.context_hash

    # Values affect the basis even when identifiers and boundary version stay the same.
    changed = corrected.model_copy(deep=True)
    changed.intake_answers[0].boundary_updates["problem"] = "Другая проблема"
    with pytest.raises(StateTransitionError, match="context hash is stale"):
        record_dry_run(changed, fresh)


@pytest.mark.ac("C8")
def test_pre_decisions_dry_run_hashes_are_stale_without_rewriting_history() -> None:
    state = commit_intake_turn(
        _state(),
        question=_question(1, changed_fields=["audience"]),
        answer=_answer(1, changed_fields=["audience"], boundary_updates={"audience": "Игрок"}),
    )
    packet = build_dry_run_generation_packet(state, candidate_hash="sha256:" + "a" * 64)
    old_projection = active_product_context(state)
    old_projection.pop("decisions")
    old_packet = packet.model_copy(
        update={
            "projection_hash": hash_prd_text(
                json.dumps(
                    old_projection,
                    ensure_ascii=False,
                    sort_keys=True,
                )
            ),
            "context_hash": hash_prd_text(
                json.dumps(
                    {
                        "input_context_snapshot": state.input_context_snapshot.model_dump(
                            mode="json"
                        ),
                        "active_scope_id": state.active_scope_id,
                        "boundary_version": state.boundary_register.version,
                        "active_projection": old_projection,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            ),
        }
    )
    before = state.model_dump(mode="json")
    with pytest.raises(StateTransitionError, match="context hash is stale"):
        record_dry_run(state, old_packet)
    assert state.model_dump(mode="json") == before
    assert record_dry_run(state, packet).dry_run_result.status == "passed"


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


@pytest.mark.ac("AC-CORRECTION-01")
@pytest.mark.ac("AC-CORRECTION-03")
@pytest.mark.ac("AC-CORRECTION-05")
def test_non_last_active_answer_correction_preserves_other_answers() -> None:
    state = _state()
    for index, field in [(1, "audience"), (2, "problem"), (3, "expected_outcome")]:
        state = commit_intake_turn(
            state,
            question=_question(index, changed_fields=[field]),
            answer=_answer(
                index,
                changed_fields=[field],
                boundary_updates={field: f"value-{index}"},
            ),
        )

    corrected = _answer(
        1,
        changed_fields=["audience"],
        boundary_updates={"audience": "corrected-value"},
        supersedes_answer_id="a-1",
    ).model_copy(update={"answer_id": "a-10", "answer_text": "corrected answer"}, deep=True)
    state = register_intake_answer(state, corrected, boundary_updates=corrected.boundary_updates)

    active_answers = {
        record.decision_key: record.answer_id
        for record in state.answer_records
        if record.status == "active"
    }
    assert active_answers == {
        "decision-1": "a-10",
        "decision-2": "a-2",
        "decision-3": "a-3",
    }
    assert (
        sum(
            1
            for record in state.answer_records
            if record.decision_key == "decision-1" and record.status == "active"
        )
        == 1
    )
    assert all(
        item.status == "answered"
        for item in state.questionnaire_items
        if item.decision_key in {"decision-2", "decision-3"}
    )


@pytest.mark.ac("AC-CORRECTION-02")
@pytest.mark.ac("AC-CORRECTION-07")
def test_replacing_active_answer_requires_supersedes_before_state_changes() -> None:
    state = commit_intake_turn(
        _state(),
        question=_question(1, changed_fields=["audience"]),
        answer=_answer(1, changed_fields=["audience"], boundary_updates={"audience": "value"}),
    )
    before = state.model_dump(mode="json")

    with pytest.raises(StateTransitionError) as exc_info:
        register_intake_answer(
            state,
            _answer(
                1,
                changed_fields=["audience"],
                boundary_updates={"audience": "corrected"},
            ).model_copy(update={"answer_id": "a-2", "answer_text": "corrected"}, deep=True),
        )

    assert exc_info.value.code == "INTAKE_ANSWER_SUPERSEDES_REQUIRED"
    assert state.model_dump(mode="json") == before


@pytest.mark.ac("AC-CORRECTION-02")
def test_invalid_supersede_target_rejects_wrong_decision_and_superseded_answer() -> None:
    state = _state()
    state = commit_intake_turn(
        state,
        question=_question(1, changed_fields=["audience"]),
        answer=_answer(1, changed_fields=["audience"], boundary_updates={"audience": "value"}),
    )
    state = commit_intake_turn(
        state,
        question=_question(2, changed_fields=["problem"]),
        answer=_answer(2, changed_fields=["problem"], boundary_updates={"problem": "value"}),
    )

    wrong_direction = _answer(
        1,
        changed_fields=["audience"],
        boundary_updates={"audience": "corrected"},
        supersedes_answer_id="a-2",
    ).model_copy(update={"answer_id": "a-10", "answer_text": "corrected"}, deep=True)
    with pytest.raises(StateTransitionError) as exc_info:
        register_intake_answer(state, wrong_direction)
    assert exc_info.value.code == "INTAKE_ANSWER_SUPERSEDES_INVALID"

    corrected = wrong_direction.model_copy(
        update={"answer_id": "a-11", "supersedes_answer_id": "a-1"},
        deep=True,
    )
    state = register_intake_answer(state, corrected)

    second_attempt = wrong_direction.model_copy(
        update={"answer_id": "a-12", "supersedes_answer_id": "a-1"},
        deep=True,
    )
    with pytest.raises(StateTransitionError) as exc_info:
        register_intake_answer(state, second_attempt)
    assert exc_info.value.code == "INTAKE_ANSWER_SUPERSEDES_INVALID"


@pytest.mark.ac("AC-CORRECTION-07")
@pytest.mark.ac("AC-CORRECTION-11")
def test_duplicate_incoming_answer_id_is_rejected() -> None:
    state = commit_intake_turn(
        _state(),
        question=_question(1),
        answer=_answer(1),
    )
    state = register_intake_question(state, _question(2))
    before = state.model_dump(mode="json")

    with pytest.raises(StateTransitionError) as exc_info:
        register_intake_answer(state, _answer(2).model_copy(update={"answer_id": "a-1"}))

    assert exc_info.value.code == "INTAKE_ANSWER_CONFLICT"
    assert state.model_dump(mode="json") == before


@pytest.mark.ac("AC-CORRECTION-04")
def test_pending_correction_question_recovers_through_regular_supersede() -> None:
    state = _state()
    state = commit_intake_turn(state, question=_question(1), answer=_answer(1))
    state = commit_intake_turn(state, question=_question(2), answer=_answer(2))
    state = register_intake_question(
        state,
        _question(3, decision_key="decision-1"),
    )

    correction = _answer(
        3,
        supersedes_answer_id="a-1",
        decision_key="decision-1",
    )
    state = register_intake_answer(state, correction)

    active_answers = {
        record.decision_key: record.answer_id
        for record in state.answer_records
        if record.status == "active"
    }
    assert state.current_question_id is None
    assert state.current_decision_key is None
    assert active_answers == {"decision-1": "a-3", "decision-2": "a-2"}
    assert state.intake_answers[0].status == "superseded"
    assert state.intake_questions[-1].status == "answered"


@pytest.mark.ac("AC-CORRECTION-01")
@pytest.mark.ac("AC-CORRECTION-05")
def test_wrong_direction_backtrack_replaces_current_pending_branch() -> None:
    state = _state()
    state = commit_intake_turn(state, question=_question(1), answer=_answer(1))
    state = register_intake_question(state, _question(2))

    correction = _answer(
        1,
        supersedes_answer_id="a-1",
    ).model_copy(update={"answer_id": "a-2", "answer_text": "corrected answer"}, deep=True)
    state = register_intake_answer(state, correction)

    active_answers = [record for record in state.answer_records if record.status == "active"]
    items = {item.decision_key: item for item in state.questionnaire_items}

    assert state.current_question_id is None
    assert state.intake_questions[1].status == "superseded"
    assert items["decision-2"].status == "replaced"
    assert [(record.decision_key, record.answer_id) for record in active_answers] == [
        ("decision-1", "a-2")
    ]


@pytest.mark.ac("AC-CORRECTION-05")
def test_partial_questionnaire_snapshot_preserves_terminal_items() -> None:
    state = commit_intake_turn(
        _state(),
        question=_question(1),
        answer=_answer(1),
    )
    state = state.model_copy(
        update={
            "questionnaire_items": [
                *state.questionnaire_items,
                QuestionnaireItem(
                    question_id="q-na",
                    decision_key="decision-na",
                    scope_id="scope-1",
                    intent="No longer applicable",
                    status="not_applicable",
                    ask_count=1,
                ),
            ],
        },
        deep=True,
    )

    state = replace_active_scope_questionnaire_items(
        state,
        [
            QuestionnaireItem(
                question_id="q-2",
                decision_key="decision-2",
                scope_id="scope-1",
                intent="Resolve a generic conflict",
                status="open",
                question_text="Resolve?",
            )
        ],
    )

    items = {item.decision_key: item for item in state.questionnaire_items}
    assert items["decision-1"].status == "answered"
    assert items["decision-1"].answer_id == "a-1"
    assert items["decision-na"].status == "not_applicable"
    assert items["decision-2"].status == "open"


@pytest.mark.ac("AC-CORRECTION-05")
def test_answered_questionnaire_item_cannot_be_reopened_by_snapshot_replace() -> None:
    state = commit_intake_turn(
        _state(),
        question=_question(1),
        answer=_answer(1),
    )
    before = state.model_dump(mode="json")

    with pytest.raises(StateTransitionError) as exc_info:
        replace_active_scope_questionnaire_items(
            state,
            [
                state.questionnaire_items[0].model_copy(
                    update={"status": "open", "answer_id": None},
                    deep=True,
                )
            ],
        )

    assert exc_info.value.code == "INTAKE_ANSWER_CONFLICT"
    assert state.model_dump(mode="json") == before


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
            "intake_answers": [*state.intake_answers, _answer(2)],
            "answer_records": [
                *state.answer_records,
                AnswerRecord(
                    answer_id="a-2",
                    decision_key="decision-2",
                    scope_id="scope-1",
                    answer_text="A newer active answer",
                ),
            ],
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
