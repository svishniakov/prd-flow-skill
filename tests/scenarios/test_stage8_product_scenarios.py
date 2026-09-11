from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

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
    if command == "session-create":
        _run("configure", private_root=private_root, stdin="{}")
        _run(
            "sync-canonical-sources",
            private_root=private_root,
            stdin="{}",
            args=["--prd-id", json.loads(stdin)["prd_id"]],
        )
    return json.loads(result.stdout)


def _run_result(
    command: str,
    *,
    private_root: Path,
    stdin: str = "",
    args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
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


def _write_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


GENERIC_REQUEST = "Need a generic workflow decision captured as a PRD"


def _session_payload(
    tmp_path: Path,
    *,
    initial_turn: dict | None = None,
    initial_request: str = "Need a safer deposit flow",
) -> str:
    payload = {
        "session_id": "session-1",
        "prd_id": "prd-1",
        "document_ref": str(tmp_path / "prd.md"),
        "initial_request": initial_request,
        "source_versions": {},
    }
    if initial_turn is not None:
        payload["initial_turn"] = initial_turn
    return json.dumps(payload)


def _turn(
    *,
    question_id: str,
    answer_id: str,
    decision_key: str,
    question_text: str,
    answer_text: str,
    topic: str = "audience_problem_outcome",
    changed_fields: list[str] | None = None,
    boundary_updates: dict[str, object] | None = None,
    scope_boundary_decision: dict[str, object] | None = None,
) -> dict:
    changed_fields = list(changed_fields or ["audience"])
    boundary_updates = dict(boundary_updates or {"audience": "Adult players"})
    question = {
        "question_id": question_id,
        "topic": topic,
        "decision_key": decision_key,
        "context": "context",
        "decision": "capture the next product boundary",
        "reason": "the product boundary still needs clarification",
        "question_text": question_text,
        "changed_boundary_fields": changed_fields,
    }
    answer = {
        "answer_id": answer_id,
        "question_id": question_id,
        "topic": topic,
        "decision_key": decision_key,
        "answer_text": answer_text,
        "normalized_answer": answer_text,
        "changed_boundary_fields": changed_fields,
        "boundary_updates": boundary_updates,
    }
    if scope_boundary_decision is not None:
        answer["scope_boundary_decision"] = scope_boundary_decision
    return {
        "question": question,
        "answer": answer,
        "boundary_updates": boundary_updates,
    }


def _generic_question(question_index: int, decision_key: str, question_text: str) -> dict:
    return {
        "question_id": f"q-{question_index}",
        "topic": "generic-topic",
        "decision_key": decision_key,
        "context": "Generic context",
        "decision": f"Capture {decision_key}",
        "reason": "The PRD needs this generic decision",
        "question_text": question_text,
        "changed_boundary_fields": ["confirmed_decisions"],
    }


def _generic_answer(
    question_index: int,
    answer_id: str,
    decision_key: str,
    answer_text: str,
    *,
    supersedes_answer_id: str | None = None,
) -> dict:
    answer = {
        "answer_id": answer_id,
        "question_id": f"q-{question_index}",
        "topic": "generic-topic",
        "decision_key": decision_key,
        "answer_text": answer_text,
        "normalized_answer": answer_text,
        "changed_boundary_fields": ["confirmed_decisions"],
        "boundary_updates": {"confirmed_decisions": [answer_text]},
    }
    if supersedes_answer_id is not None:
        answer["supersedes_answer_id"] = supersedes_answer_id
    return answer


def _submit_generic_turn(
    private_root: Path,
    tmp_path: Path,
    *,
    question_index: int,
    answer_id: str,
    decision_key: str,
    question_text: str,
    answer_text: str,
) -> None:
    question_path = _write_json(
        tmp_path / f"generic-q-{question_index}.json",
        _generic_question(question_index, decision_key, question_text),
    )
    answer_path = _write_json(
        tmp_path / f"generic-a-{answer_id}.json",
        _generic_answer(question_index, answer_id, decision_key, answer_text),
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(question_path)],
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(answer_path)],
    )


def _read_state(private_root: Path) -> dict:
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    return json.loads(state_path.read_text(encoding="utf-8"))


def _assert_cli_error(
    result: subprocess.CompletedProcess[str],
    *,
    code: str,
    private_root: Path,
) -> None:
    assert result.returncode != 0
    assert result.stderr == ""
    error = json.loads(result.stdout)
    assert error["status"] == "error"
    assert error["code"] == code
    assert "Traceback" not in result.stdout
    assert str(private_root) not in result.stdout


@pytest.mark.ac("AC-CORRECTION-01")
@pytest.mark.ac("AC-CORRECTION-03")
def test_generic_correction_last_decision(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(tmp_path, initial_request=GENERIC_REQUEST),
    )
    _submit_generic_turn(
        private_root,
        tmp_path,
        question_index=1,
        answer_id="a-1",
        decision_key="generic-boundary",
        question_text="Which generic boundary should the PRD capture?",
        answer_text="Capture boundary A.",
    )
    _submit_generic_turn(
        private_root,
        tmp_path,
        question_index=2,
        answer_id="a-2",
        decision_key="generic-outcome",
        question_text="Which generic outcome should the PRD target?",
        answer_text="Target outcome A.",
    )

    correction_path = _write_json(
        tmp_path / "generic-last-correction.json",
        {
            "answer": _generic_answer(
                2,
                "a-3",
                "generic-outcome",
                "Target corrected outcome.",
                supersedes_answer_id="a-2",
            )
        },
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(correction_path)],
    )

    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    active_answers = {
        item["decision_key"]: item["answer_id"]
        for item in status["active_projection"]["answer_records"]
    }
    persisted = _read_state(private_root)
    old_answer = next(item for item in persisted["intake_answers"] if item["answer_id"] == "a-2")
    assert active_answers == {"generic-boundary": "a-1", "generic-outcome": "a-3"}
    assert old_answer["status"] == "superseded"


@pytest.mark.ac("AC-CORRECTION-01")
@pytest.mark.ac("AC-CORRECTION-03")
@pytest.mark.ac("AC-CORRECTION-05")
def test_generic_correction_earlier_non_last_decision(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(tmp_path, initial_request=GENERIC_REQUEST),
    )
    for index, answer_id, decision_key in [
        (1, "a-1", "generic-audience"),
        (2, "a-2", "generic-rule"),
        (3, "a-3", "generic-risk"),
    ]:
        _submit_generic_turn(
            private_root,
            tmp_path,
            question_index=index,
            answer_id=answer_id,
            decision_key=decision_key,
            question_text=f"What should {decision_key} contain?",
            answer_text=f"{decision_key} answer.",
        )

    correction_path = _write_json(
        tmp_path / "generic-earlier-correction.json",
        {
            "answer": _generic_answer(
                1,
                "a-4",
                "generic-audience",
                "Corrected generic audience answer.",
                supersedes_answer_id="a-1",
            )
        },
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(correction_path)],
    )

    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    active_answers = {
        item["decision_key"]: item["answer_id"]
        for item in status["active_projection"]["answer_records"]
    }
    items = {
        item["decision_key"]: item
        for item in _read_state(private_root)["questionnaire_items"]
    }
    assert active_answers == {
        "generic-audience": "a-4",
        "generic-rule": "a-2",
        "generic-risk": "a-3",
    }
    assert items["generic-rule"]["status"] == "answered"
    assert items["generic-risk"]["status"] == "answered"


@pytest.mark.ac("AC-CORRECTION-01")
@pytest.mark.ac("AC-CORRECTION-03")
@pytest.mark.ac("AC-CORRECTION-05")
def test_generic_wrong_direction_correction_backtracks_from_current_question(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(tmp_path, initial_request=GENERIC_REQUEST),
    )
    _submit_generic_turn(
        private_root,
        tmp_path,
        question_index=1,
        answer_id="a-1",
        decision_key="generic-source",
        question_text="Which source should be used?",
        answer_text="Use source A.",
    )
    pending_question_path = _write_json(
        tmp_path / "generic-pending-target.json",
        _generic_question(2, "generic-target", "Which target should be used?"),
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(pending_question_path)],
    )
    backtrack_path = _write_json(
        tmp_path / "generic-wrong-direction.json",
        {
            "answer": _generic_answer(
                1,
                "a-2",
                "generic-source",
                "Use corrected source.",
                supersedes_answer_id="a-1",
            )
        },
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(backtrack_path)],
    )

    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    persisted = _read_state(private_root)
    active_answers = {
        item["decision_key"]: item["answer_id"]
        for item in status["active_projection"]["answer_records"]
    }
    questions = {item["question_id"]: item for item in persisted["intake_questions"]}
    items = {item["decision_key"]: item for item in persisted["questionnaire_items"]}

    assert status["control_state"]["current_question_id"] is None
    assert active_answers == {"generic-source": "a-2"}
    assert questions["q-2"]["status"] == "superseded"
    assert items["generic-target"]["status"] == "replaced"


@pytest.mark.ac("AC-CORRECTION-01")
def test_generic_additive_new_decision_does_not_require_supersede(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(tmp_path, initial_request=GENERIC_REQUEST),
    )
    _submit_generic_turn(
        private_root,
        tmp_path,
        question_index=1,
        answer_id="a-1",
        decision_key="generic-existing",
        question_text="What existing generic decision should be captured?",
        answer_text="Capture existing decision.",
    )
    _submit_generic_turn(
        private_root,
        tmp_path,
        question_index=2,
        answer_id="a-2",
        decision_key="generic-new",
        question_text="What new generic decision should be added?",
        answer_text="Capture new decision.",
    )

    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    active_answers = {
        item["decision_key"]: item["answer_id"]
        for item in status["active_projection"]["answer_records"]
    }
    assert active_answers == {"generic-existing": "a-1", "generic-new": "a-2"}


@pytest.mark.ac("AC-CORRECTION-04")
def test_generic_pending_correction_question_recovery(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(tmp_path, initial_request=GENERIC_REQUEST),
    )
    _submit_generic_turn(
        private_root,
        tmp_path,
        question_index=1,
        answer_id="a-1",
        decision_key="generic-requirement",
        question_text="Which generic requirement should be captured?",
        answer_text="Use requirement A.",
    )
    _submit_generic_turn(
        private_root,
        tmp_path,
        question_index=2,
        answer_id="a-2",
        decision_key="generic-constraint",
        question_text="Which generic constraint should be captured?",
        answer_text="Use constraint A.",
    )
    correction_question_path = _write_json(
        tmp_path / "generic-correction-question.json",
        _generic_question(
            3,
            "generic-requirement",
            "How should the generic requirement be corrected?",
        ),
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(correction_question_path)],
    )
    correction_answer_path = _write_json(
        tmp_path / "generic-pending-correction-answer.json",
        {
            "answer": _generic_answer(
                3,
                "a-3",
                "generic-requirement",
                "Use corrected requirement.",
                supersedes_answer_id="a-1",
            )
        },
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(correction_answer_path)],
    )

    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    active_answers = {
        item["decision_key"]: item["answer_id"]
        for item in status["active_projection"]["answer_records"]
    }
    assert status["control_state"]["current_question_id"] is None
    assert active_answers == {"generic-requirement": "a-3", "generic-constraint": "a-2"}


@pytest.mark.ac("AC-CORRECTION-05")
def test_generic_contradiction_after_dry_run_adds_separate_conflict_item(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    candidate_file = tmp_path / "generic-candidate.md"
    candidate_file.write_text("# PRD\n\nGeneric candidate\n", encoding="utf-8")
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(tmp_path, initial_request=GENERIC_REQUEST),
    )
    _submit_generic_turn(
        private_root,
        tmp_path,
        question_index=1,
        answer_id="a-1",
        decision_key="generic-basis",
        question_text="Which generic basis should be captured?",
        answer_text="Use basis A.",
    )
    _submit_generic_turn(
        private_root,
        tmp_path,
        question_index=2,
        answer_id="a-2",
        decision_key="generic-later",
        question_text="Which generic later decision should be captured?",
        answer_text="Use later decision A.",
    )
    conflict_question = "Which generic conflict-resolution decision should be captured?"
    dry_run_payload = {
        "pm_result": {"status": "failed", "gaps": [conflict_question]},
        "questionnaire_items": [
            {
                "question_id": "q-1",
                "decision_key": "generic-basis",
                "scope_id": "scope-1",
                "intent": "Capture generic-basis",
                "status": "answered",
                "ask_count": 1,
                "question_text": "Which generic basis should be captured?",
                "answer_id": "a-1",
            },
            {
                "question_id": "q-2",
                "decision_key": "generic-later",
                "scope_id": "scope-1",
                "intent": "Capture generic-later",
                "status": "answered",
                "ask_count": 1,
                "question_text": "Which generic later decision should be captured?",
                "answer_id": "a-2",
            },
            {
                "question_id": "q-3",
                "decision_key": "generic-conflict-resolution",
                "scope_id": "scope-1",
                "intent": "Resolve a generic dry-run contradiction",
                "status": "open",
                "ask_count": 0,
                "question_text": conflict_question,
            },
        ],
    }

    _run(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=json.dumps(dry_run_payload),
    )

    persisted = _read_state(private_root)
    items = {item["decision_key"]: item for item in persisted["questionnaire_items"]}
    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    assert items["generic-basis"]["status"] == "answered"
    assert items["generic-basis"]["answer_id"] == "a-1"
    assert items["generic-later"]["status"] == "answered"
    assert items["generic-later"]["answer_id"] == "a-2"
    assert items["generic-conflict-resolution"]["status"] == "open"
    assert status["control_state"]["dry_run_status"] == "failed"
    assert {
        item["decision_key"]: item["answer_id"]
        for item in status["active_projection"]["answer_records"]
    } == {"generic-basis": "a-1", "generic-later": "a-2"}

    conflict_question_path = _write_json(
        tmp_path / "generic-conflict-question.json",
        _generic_question(3, "generic-conflict-resolution", conflict_question),
    )
    conflict_answer_path = _write_json(
        tmp_path / "generic-conflict-answer.json",
        {
            "answer": _generic_answer(
                3,
                "a-3",
                "generic-conflict-resolution",
                "Resolve the generic contradiction separately.",
            )
        },
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(conflict_question_path)],
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(conflict_answer_path)],
    )
    later_replacement_path = _write_json(
        tmp_path / "generic-later-replacement.json",
        {
            "answer": _generic_answer(
                2,
                "a-4",
                "generic-later",
                "Use corrected later decision.",
                supersedes_answer_id="a-2",
            )
        },
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(later_replacement_path)],
    )

    final_status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    final_answers = {
        item["decision_key"]: item["answer_id"]
        for item in final_status["active_projection"]["answer_records"]
    }
    final_items = {
        item["decision_key"]: item for item in _read_state(private_root)["questionnaire_items"]
    }

    assert final_answers == {
        "generic-basis": "a-1",
        "generic-later": "a-4",
        "generic-conflict-resolution": "a-3",
    }
    assert final_items["generic-later"]["status"] == "answered"
    assert final_items["generic-conflict-resolution"]["status"] == "answered"


@pytest.mark.ac("AC-FLOW-01")
def test_cashier_and_kyc_pending_remains_dependency(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(
            tmp_path,
            initial_turn=_turn(
                question_id="q-1",
                answer_id="a-1",
                decision_key="cashier-kyc",
                question_text="Should cashier and KYC be handled together?",
                answer_text="Cashier stays first; KYC remains a dependency.",
                boundary_updates={"audience": "Cashier users"},
                scope_boundary_decision={
                    "scope_id": "scope-1",
                    "decision": "dependency_only",
                    "details": "KYC remains an external dependency",
                },
            ),
        ),
    )

    report = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["control_state"]["intake_status"] == "dry_run"
    assert report["active_projection"]["scope"]["status"] == "active"
    assert report["active_projection"]["scope_boundary_decisions"][0]["decision"] == (
        "dependency_only"
    )


@pytest.mark.ac("AC-FLOW-02")
def test_two_independent_features_enter_awaiting_scope_choice(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(
            tmp_path,
            initial_turn=_turn(
                question_id="q-1",
                answer_id="a-1",
                decision_key="split-scope",
                question_text="Do we need two independent features?",
                answer_text="Yes, split them.",
                boundary_updates={"audience": "Adult players"},
                scope_boundary_decision={
                    "scope_id": "scope-2",
                    "decision": "separate_scope",
                    "details": "Independent feature requires its own scope",
                },
            ),
        ),
    )

    report = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["control_state"]["intake_status"] == "awaiting_scope_choice"
    assert report["active_projection"]["scope"]["scope_id"] == "scope-1"
    assert report["active_projection"]["scope_boundary_decisions"] == []


@pytest.mark.ac("AC-FLOW-03")
def test_already_answered_reuses_active_answer_and_advances(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    first_question = {
        "question_id": "q-1",
        "topic": "metrics",
        "decision_key": "primary-kpi",
        "context": "context",
        "decision": "capture the primary KPI once",
        "reason": "need the primary KPI once",
        "question_text": "Which primary KPI should this PRD move?",
        "changed_boundary_fields": ["confirmed_decisions"],
    }
    first_answer = {
        "answer_id": "a-1",
        "question_id": "q-1",
        "topic": "metrics",
        "decision_key": "primary-kpi",
        "answer_text": "Primary KPI is deposit conversion.",
        "normalized_answer": "Primary KPI is deposit conversion.",
        "changed_boundary_fields": ["confirmed_decisions"],
        "boundary_updates": {"confirmed_decisions": ["Primary KPI is deposit conversion"]},
    }
    second_question = {
        "question_id": "q-2",
        "topic": "scope",
        "decision_key": "cashier-details",
        "context": "context",
        "decision": "capture the next product boundary",
        "reason": "we already have the first answer but need a new decision",
        "question_text": "What cashier detail should the PRD now cover?",
        "changed_boundary_fields": ["audience"],
    }

    _run(
        "intake-question",
        private_root=private_root,
        args=[
            "--prd-id",
            "prd-1",
            "--file",
            str(_write_json(tmp_path / "q1.json", first_question)),
        ],
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=[
            "--prd-id",
            "prd-1",
            "--file",
            str(_write_json(tmp_path / "a1.json", first_answer)),
        ],
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=[
            "--prd-id",
            "prd-1",
            "--file",
            str(_write_json(tmp_path / "q2.json", second_question)),
        ],
    )
    report = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["control_state"]["intake_status"] == "in_progress"
    assert report["control_state"]["current_question_id"] == "q-2"
    assert report["control_state"]["current_decision_key"] == "cashier-details"
    assert report["active_projection"]["questionnaire_items"][0]["decision_key"] == (
        "primary-kpi"
    )
    assert report["active_projection"]["answer_records"][0]["answer_text"] == (
        "Primary KPI is deposit conversion."
    )
    assert report["active_projection"]["answer_records"][0]["answer_id"] == "a-1"


@pytest.mark.ac("AC-FLOW-04")
def test_capture_gap_without_saved_answer_keeps_snapshot_history(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    candidate_file = tmp_path / "candidate.md"
    candidate_file.write_text("# PRD\n\nDraft candidate\n", encoding="utf-8")

    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))
    _run(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=json.dumps(
            {
                "pm_result": {
                    "status": "failed",
                    "gaps": ["What exact cashier gap needs to be captured?"],
                },
                "questionnaire_items": [
                    {
                        "question_id": "q-2",
                        "decision_key": "cashier-gap",
                        "scope_id": "scope-1",
                        "intent": "Track the gap",
                        "status": "open",
                        "ask_count": 0,
                        "question_text": "What exact cashier gap needs to be captured?",
                    }
                ],
            }
        ),
    )

    report = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["control_state"]["dry_run_status"] == "failed"
    assert report["control_state"]["current_question_id"] is None
    assert report["active_projection"]["questionnaire_items"] == []
    assert report["active_projection"]["answer_records"] == []
    assert report["active_projection"]["input_context_snapshot"]["original_request"] == (
        "Need a safer deposit flow"
    )
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    assert "What exact cashier gap needs to be captured?" in state_path.read_text(
        encoding="utf-8"
    )

    gap_question = _write_json(
        tmp_path / "gap-followup.json",
        {
            "question_id": "q-3",
            "topic": "scope",
            "decision_key": "cashier-gap",
            "context": "context",
            "decision": "capture the missing detail",
            "reason": "the gap is now concrete",
            "question_text": "What exact cashier gap needs to be captured?",
            "changed_boundary_fields": ["audience"],
        },
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(gap_question)],
    )
    followup = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    assert followup["control_state"]["current_question_id"] == "q-3"


@pytest.mark.ac("AC-FLOW-05")
def test_two_failed_clarifications_replace_broad_item_without_blocking(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    first_question = _write_json(
        tmp_path / "broad-q1.json",
        {
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "clarification",
            "context": "context",
            "decision": "capture the first product boundary",
            "reason": "the first pass is intentionally broad",
            "question_text": "What should the PRD cover?",
            "changed_boundary_fields": ["audience"],
        },
    )
    first_answer = _write_json(
        tmp_path / "broad-a1.json",
        {
            "answer_id": "a-1",
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "clarification",
            "answer_text": "Adult players need a safer deposit flow.",
            "normalized_answer": "Adult players need a safer deposit flow.",
            "changed_boundary_fields": ["audience"],
            "boundary_updates": {"audience": "Adult players"},
        },
    )
    second_question = _write_json(
        tmp_path / "broad-q2.json",
        {
            "question_id": "q-2",
            "topic": "audience_problem_outcome",
            "decision_key": "clarification",
            "context": "context",
            "decision": "capture the same boundary more precisely",
            "reason": "the first clarification stayed too broad",
            "question_text": "Which adult players and which cashier flow are in scope?",
            "changed_boundary_fields": ["audience"],
        },
    )
    snapshot_items = [
        {
            "question_id": "q-1",
            "decision_key": "clarification",
            "scope_id": "scope-1",
            "intent": "capture the first product boundary",
            "status": "replaced",
            "ask_count": 2,
            "question_text": "What should the PRD cover?",
            "answer_id": "a-2",
        },
        {
            "question_id": "q-3",
            "decision_key": "exact-scope",
            "scope_id": "scope-1",
            "intent": "capture the refined boundary",
            "status": "open",
            "ask_count": 0,
            "question_text": "What exact cashier flow must the PRD include?",
        },
        {
            "question_id": "q-4",
            "decision_key": "exact-rules",
            "scope_id": "scope-1",
            "intent": "capture a precise follow-up",
            "status": "open",
            "ask_count": 0,
            "question_text": "What exact cashier rule must be explicit?",
        },
    ]
    second_answer = _write_json(
        tmp_path / "broad-a2.json",
        {
            "answer": {
                "answer_id": "a-2",
                "question_id": "q-2",
                "topic": "audience_problem_outcome",
                "decision_key": "clarification",
                "answer_text": "Adult players who need a cashier-friendly deposit flow.",
                "normalized_answer": "Adult players who need a cashier-friendly deposit flow.",
                "changed_boundary_fields": ["audience"],
                "boundary_updates": {"audience": "Adult players"},
                "supersedes_answer_id": "a-1",
            },
            "questionnaire_items": snapshot_items,
        },
    )
    third_question = _write_json(
        tmp_path / "exact-q3.json",
        {
            "question_id": "q-3",
            "topic": "audience_problem_outcome",
            "decision_key": "exact-scope",
            "context": "context",
            "decision": "capture the refined boundary",
            "reason": "the broad item is now precise enough",
            "question_text": "What exact cashier flow must the PRD include?",
            "changed_boundary_fields": ["audience"],
        },
    )

    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(first_question)],
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(first_answer)],
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(second_question)],
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(second_answer)],
    )
    report = _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(third_question)],
    )

    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["status"] == "ok"
    assert status["control_state"]["current_question_id"] == "q-3"
    assert status["active_projection"]["questionnaire_items"] == []
    assert status["active_projection"]["answer_records"][0]["answer_id"] == "a-2"
    persisted = json.loads(
        (private_root / "sessions" / "prd-1" / "state.json").read_text(encoding="utf-8")
    )
    broad_item = next(
        item for item in persisted["questionnaire_items"] if item["decision_key"] == "clarification"
    )
    assert broad_item["status"] == "replaced"
    assert broad_item["ask_count"] == 2
