"""First turn of the intake: the model declares the plan, the runtime records it.

Every test here cites the section of
`docs/design/prd-flow-v2-block-first-turn.md` it comes from.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from subprocess import CompletedProcess

import pytest
from pydantic import ValidationError

from prd_flow import contracts, state_machine
from prd_flow.contracts import IntakePlanItem, IntakeStatus, SessionState
from prd_flow.paths import prepared_runtime_command


def _run(
    command: str,
    *,
    private_root: Path,
    stdin: str = "",
    args: list[str] | None = None,
) -> dict:
    result = subprocess.run(
        prepared_runtime_command(Path.cwd(), command)
        + ["--private-root", str(private_root)]
        + (args or []),
        input=stdin,
        cwd=Path.cwd(),
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _run_result(
    command: str,
    *,
    private_root: Path,
    stdin: str = "",
    args: list[str] | None = None,
) -> CompletedProcess[str]:
    return subprocess.run(
        prepared_runtime_command(Path.cwd(), command)
        + ["--private-root", str(private_root)]
        + (args or []),
        input=stdin,
        cwd=Path.cwd(),
        check=False,
        capture_output=True,
        text=True,
    )


def _plan_item(
    decision_key: str,
    topic: str,
    *,
    intent: str = "выяснить решение",
    source: str = "переданный контекст",
) -> dict:
    return {
        "decision_key": decision_key,
        "topic": topic,
        "intent": intent,
        "source": source,
    }


def _turn(decision_key: str, topic: str) -> dict:
    return {
        "question": {
            "question_id": "q-1",
            "topic": topic,
            "decision_key": decision_key,
            "context": "контекст вопроса",
            "decision": "решение, которое закрывает вопрос",
            "reason": "почему без этого нельзя писать PRD",
            "question_text": "Что происходит с выплатой, когда провайдер молчит?",
            "changed_boundary_fields": ["primary_scenario"],
        },
        "answer": {
            "answer_id": "a-1",
            "question_id": "q-1",
            "topic": topic,
            "decision_key": decision_key,
            "answer_text": "Выплата уходит в ручную проверку.",
            "changed_boundary_fields": ["primary_scenario"],
            "boundary_updates": {"primary_scenario": "Ручная проверка выплаты"},
        },
        "boundary_updates": {"primary_scenario": "Ручная проверка выплаты"},
    }


def _create_payload(
    tmp_path: Path,
    *,
    plan: list[dict],
    turn: dict,
) -> str:
    return json.dumps(
        {
            "session_id": "session-1",
            "prd_id": "prd-1",
            "document_ref": str(tmp_path / "prd.md"),
            "initial_request": "Выплаты зависают, когда провайдер не отвечает",
            "source_versions": {},
            "intake_plan": plan,
            "initial_turn": turn,
        }
    )


# --- Раздел 5: закрытый перечень тем удалён -------------------------------


def test_closed_topic_enum_and_order_are_gone() -> None:
    assert not hasattr(contracts, "IntakeTopic")
    assert not hasattr(state_machine, "INTAKE_TOPIC_ORDER")
    assert not hasattr(state_machine, "next_intake_topic")


# --- Раздел 4: пункт плана ------------------------------------------------


@pytest.mark.parametrize("field", ["decision_key", "topic", "intent", "source"])
def test_plan_item_requires_every_field(field: str) -> None:
    payload = _plan_item("payout-timeout", "поведение при таймауте провайдера")
    payload[field] = "   "

    with pytest.raises(ValidationError):
        IntakePlanItem.model_validate(payload)


def test_plan_decision_keys_are_unique_within_the_plan(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    plan = [
        _plan_item("payout-timeout", "поведение при таймауте"),
        _plan_item("payout-timeout", "другая тема с тем же ключом"),
    ]

    result = _run_result(
        "session-create",
        private_root=private_root,
        stdin=_create_payload(
            tmp_path, plan=plan, turn=_turn("payout-timeout", "поведение при таймауте")
        ),
    )

    assert result.returncode != 0
    assert not (private_root / "sessions" / "prd-1" / "state.json").exists()


# --- Раздел 6: session-create принимает план ------------------------------


def test_session_create_requires_an_intake_plan(tmp_path: Path) -> None:
    private_root = tmp_path / "private"

    result = _run_result(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(tmp_path / "prd.md"),
                "initial_request": "Выплаты зависают",
                "source_versions": {},
                "initial_turn": _turn("payout-timeout", "поведение при таймауте"),
            }
        ),
    )

    assert result.returncode != 0
    assert "intake_plan" in result.stderr


def test_session_create_rejects_an_empty_plan(tmp_path: Path) -> None:
    private_root = tmp_path / "private"

    result = _run_result(
        "session-create",
        private_root=private_root,
        stdin=_create_payload(
            tmp_path, plan=[], turn=_turn("payout-timeout", "поведение при таймауте")
        ),
    )

    assert result.returncode != 0
    assert not (private_root / "sessions" / "prd-1" / "state.json").exists()


# --- Раздел 4: ссылочная целостность первого хода -------------------------


def test_first_question_must_reference_a_plan_item(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    plan = [_plan_item("payout-timeout", "поведение при таймауте")]

    result = _run_result(
        "session-create",
        private_root=private_root,
        stdin=_create_payload(
            tmp_path, plan=plan, turn=_turn("refund-window", "окно возврата")
        ),
    )

    assert result.returncode != 0
    assert not (private_root / "sessions" / "prd-1" / "state.json").exists()


def test_first_question_topic_must_match_the_referenced_plan_item(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    plan = [_plan_item("payout-timeout", "поведение при таймауте")]

    result = _run_result(
        "session-create",
        private_root=private_root,
        stdin=_create_payload(
            tmp_path, plan=plan, turn=_turn("payout-timeout", "совсем другая тема")
        ),
    )

    assert result.returncode != 0
    assert not (private_root / "sessions" / "prd-1" / "state.json").exists()


def test_answer_must_share_question_id_and_decision_key(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    plan = [_plan_item("payout-timeout", "поведение при таймауте")]
    turn = _turn("payout-timeout", "поведение при таймауте")
    turn["answer"]["decision_key"] = "refund-window"

    result = _run_result(
        "session-create",
        private_root=private_root,
        stdin=_create_payload(tmp_path, plan=plan, turn=turn),
    )

    assert result.returncode != 0
    assert not (private_root / "sessions" / "prd-1" / "state.json").exists()


# --- Раздел 8.5: тему выбирает модель, а не код ---------------------------


def test_first_question_may_open_any_topic_the_model_declared(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    plan = [
        _plan_item(
            "provider-timeout-behaviour",
            "поведение кассы при молчании провайдера",
            source="прочитанная задача",
        ),
        _plan_item("audience", "кто страдает от зависших выплат"),
    ]

    created = _run(
        "session-create",
        private_root=private_root,
        stdin=_create_payload(
            tmp_path,
            plan=plan,
            turn=_turn("provider-timeout-behaviour", "поведение кассы при молчании провайдера"),
        ),
    )

    assert created["status"] == "ok"
    status = _run("session-status", private_root=private_root, args=["--prd-id", "prd-1"])
    assert status["state"]["intake_topic"] is None


# --- Раздел 5: начальный статус опроса ------------------------------------


def test_new_session_starts_with_intake_in_progress(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    plan = [_plan_item("payout-timeout", "поведение при таймауте")]

    _run(
        "session-create",
        private_root=private_root,
        stdin=_create_payload(
            tmp_path, plan=plan, turn=_turn("payout-timeout", "поведение при таймауте")
        ),
    )

    state = SessionState.model_validate_json(
        (private_root / "sessions" / "prd-1" / "state.json").read_text(encoding="utf-8")
    )
    assert state.intake_status is IntakeStatus.IN_PROGRESS


# --- Раздел 6 и 8.6: intake-status отдаёт план и открытые пункты ----------


def test_intake_status_returns_the_plan_and_its_open_items(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    plan = [
        _plan_item("payout-timeout", "поведение при таймауте"),
        _plan_item("audience", "кто страдает от зависших выплат"),
    ]

    _run(
        "session-create",
        private_root=private_root,
        stdin=_create_payload(
            tmp_path, plan=plan, turn=_turn("payout-timeout", "поведение при таймауте")
        ),
    )
    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert [item["decision_key"] for item in status["plan"]] == [
        "payout-timeout",
        "audience",
    ]
    assert [item["decision_key"] for item in status["open_plan_items"]] == ["audience"]
    assert status["intake_status"] == "in_progress"
    assert [item["question_id"] for item in status["questions"]] == ["q-1"]
    assert [item["answer_id"] for item in status["answers"]] == ["a-1"]


# --- Раздел 6: тем же правилом идут следующие вопросы сеанса --------------


def test_later_questions_are_checked_against_the_same_plan(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    plan = [
        _plan_item("payout-timeout", "поведение при таймауте"),
        _plan_item("audience", "кто страдает от зависших выплат"),
    ]
    _run(
        "session-create",
        private_root=private_root,
        stdin=_create_payload(
            tmp_path, plan=plan, turn=_turn("payout-timeout", "поведение при таймауте")
        ),
    )

    off_plan = tmp_path / "off-plan.json"
    off_plan.write_text(
        json.dumps(
            {
                "question_id": "q-2",
                "topic": "тема вне плана",
                "decision_key": "not-in-plan",
                "context": "контекст",
                "decision": "решение",
                "reason": "причина",
                "question_text": "Вопрос вне плана?",
            }
        ),
        encoding="utf-8",
    )
    rejected = _run_result(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(off_plan)],
    )
    assert rejected.returncode != 0

    on_plan = tmp_path / "on-plan.json"
    on_plan.write_text(
        json.dumps(
            {
                "question_id": "q-2",
                "topic": "кто страдает от зависших выплат",
                "decision_key": "audience",
                "context": "контекст",
                "decision": "решение",
                "reason": "причина",
                "question_text": "Кто именно замечает зависшую выплату?",
            }
        ),
        encoding="utf-8",
    )
    accepted = _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(on_plan)],
    )
    assert accepted["decision_key"] == "audience"
    assert accepted["topic"] == "кто страдает от зависших выплат"
