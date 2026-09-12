"""Stage 2 prd-dry-run CLI cutover tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from prd_flow.contracts import PrdStatus, SessionState
from prd_flow.paths import prepared_runtime_command
from prd_flow.storage import read_model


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


def _initial_turn() -> dict:
    return {
        "question": {
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "context": "context",
            "decision": "capture the first product boundary",
            "reason": "need the first boundary",
            "question_text": "Who is the audience and what problem should the PRD solve?",
            "changed_boundary_fields": ["audience"],
        },
        "answer": {
            "answer_id": "a-1",
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "answer_text": "Adult players need a safer deposit flow.",
            "normalized_answer": "Adult players need a safer deposit flow.",
            "changed_boundary_fields": ["audience"],
            "boundary_updates": {"audience": "Adult players"},
        },
        "boundary_updates": {"audience": "Adult players"},
    }


def _session_payload(tmp_path: Path) -> str:
    return json.dumps(
        {
            "session_id": "session-1",
            "prd_id": "prd-1",
            "document_ref": str(tmp_path / "prd.md"),
            "initial_request": "Need a safer deposit flow",
            "source_versions": {},
            "initial_turn": _initial_turn(),
        }
    )


def _candidate_text() -> str:
    return (
        "# PRD\n\n## Audience\nAdult players\n\n## Problem\nUnexpected deposit friction\n\n"
        "## Expected Outcome\nA safer and clearer deposit flow\n"
    )


def _open_gap(private_root: Path, tmp_path: Path) -> None:
    question_file = tmp_path / "gap-question.json"
    question_file.write_text(
        json.dumps(
            {
                "question_id": "q-2",
                "topic": "scope",
                "decision_key": "gap-1",
                "context": "Need a follow-up gap",
                "decision": "open the missing detail",
                "reason": "we need one more gap",
                "question_text": "Need pricing detail?",
                "changed_boundary_fields": ["pricing"],
            }
        ),
        encoding="utf-8",
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(question_file)],
    )


def test_prd_dry_run_promotes_first_revision_and_is_idempotent(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    candidate_file = tmp_path / "candidate.md"
    prd_file = tmp_path / "prd.md"
    candidate_file.write_text(_candidate_text(), encoding="utf-8")
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    payload = json.dumps({"pm_result": {"status": "passed", "gaps": []}})
    first = _run(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=payload,
    )
    second = _run(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=payload,
    )
    state = read_model(private_root / "sessions" / "prd-1" / "state.json", SessionState)

    assert first == {
        "dry_run_status": "passed",
        "document_revision": 1,
        "intake_status": "complete",
        "next_action": "run-template-check",
        "prd_status": "review",
        "status": "ok",
    }
    assert second == first
    assert state.document_revision == 1
    assert state.prd_status is PrdStatus.REVIEW
    assert candidate_file.read_text(encoding="utf-8") == _candidate_text()
    assert prd_file.read_text(encoding="utf-8") == _candidate_text()


def test_prd_dry_run_failed_keeps_document_absent_and_intake_in_progress(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    candidate_file = tmp_path / "candidate.md"
    prd_file = tmp_path / "prd.md"
    candidate_file.write_text(_candidate_text(), encoding="utf-8")
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))
    _open_gap(private_root, tmp_path)

    report = _run(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=json.dumps({"pm_result": {"status": "failed", "gaps": ["Need pricing detail?"]}}),
    )
    state = read_model(private_root / "sessions" / "prd-1" / "state.json", SessionState)

    assert report == {
        "dry_run_status": "failed",
        "intake_status": "in_progress",
        "next_action": "ask-user",
        "status": "ok",
    }
    assert state.document_revision == 0
    assert state.dry_run_result is not None
    assert state.dry_run_result.status == "failed"
    assert candidate_file.read_text(encoding="utf-8") == _candidate_text()
    assert not prd_file.exists()


def test_prd_dry_run_failed_applies_questionnaire_snapshot(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    candidate_file = tmp_path / "candidate.md"
    candidate_file.write_text(_candidate_text(), encoding="utf-8")
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    report = _run(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=json.dumps(
            {
                "pm_result": {
                    "status": "failed",
                    "gaps": ["Need pricing detail?"],
                },
                "questionnaire_items": [
                    {
                        "question_id": "q-2",
                        "decision_key": "pricing-gap",
                        "scope_id": "scope-1",
                        "intent": "Track the pricing gap",
                        "status": "open",
                        "ask_count": 0,
                        "question_text": "Need pricing detail?",
                    }
                ],
            }
        ),
    )

    state = read_model(private_root / "sessions" / "prd-1" / "state.json", SessionState)
    assert report["dry_run_status"] == "failed"
    assert state.document_revision == 0
    assert any(item.status == "open" for item in state.questionnaire_items)
    assert state.questionnaire_items[0].question_text == "Need pricing detail?"

    question_file = tmp_path / "pricing-gap.json"
    question_file.write_text(
        json.dumps(
            {
                "question_id": "q-3",
                "topic": "scope",
                "decision_key": "pricing-gap",
                "context": "context",
                "decision": "capture the missing detail",
                "reason": "the gap is now visible",
                "question_text": "Need pricing detail?",
                "changed_boundary_fields": ["pricing"],
            }
        ),
        encoding="utf-8",
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(question_file)],
    )
    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    assert status["control_state"]["current_question_id"] == "q-3"


def test_prd_dry_run_rejects_stale_basis(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    candidate_file = tmp_path / "candidate.md"
    candidate_file.write_text(_candidate_text(), encoding="utf-8")
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))
    _open_gap(private_root, tmp_path)

    result = _run_result(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=json.dumps({"pm_result": {"status": "passed", "gaps": []}}),
    )

    assert result.returncode != 0
    assert "prd-dry-run failed" in result.stderr
    state = read_model(private_root / "sessions" / "prd-1" / "state.json", SessionState)
    assert state.document_revision == 0


def test_intake_status_returns_control_state_and_active_projection(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    prd_file = tmp_path / "prd.md"
    prd_file.write_text(_candidate_text(), encoding="utf-8")
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))
    _open_gap(private_root, tmp_path)

    report = _run(
        "intake-status",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )

    assert set(report) == {
        "active_projection",
        "control_state",
        "canonical_sources",
        "language",
        "status",
    }
    assert "questionnaire_items" not in report
    assert report["control_state"]["intake_status"] == "in_progress"
    assert report["active_projection"]["scope"]["scope_id"] == "scope-1"
    assert report["active_projection"]["boundary_version"] == 2
    assert report["active_projection"]["input_context_snapshot"]["original_request"] == (
        "Need a safer deposit flow"
    )
    assert all(
        item["status"] in {"answered", "not_applicable"}
        for item in report["active_projection"]["questionnaire_items"]
    )


def test_initialize_prd_command_is_absent(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    result = _run_result(
        "initialize-prd",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )

    assert result.returncode != 0
    assert "invalid choice" in result.stderr


def _confirm_decision(
    tmp_path: Path,
    private_root: Path,
    index: int,
    updates: dict,
    *,
    correct_first: bool = False,
) -> None:
    turn = _initial_turn()
    question_id = "q-1" if correct_first else f"q-{index}"
    decision_key = "decision-1" if correct_first else f"decision-{index}"
    for part in ("question", "answer"):
        turn[part].update(
            question_id=question_id,
            decision_key=decision_key,
            changed_boundary_fields=list(updates),
        )
    turn["answer"].update(
        answer_id=f"a-{index}",
        answer_text="Да",
        normalized_answer="Да",
        boundary_updates=updates,
    )
    turn["boundary_updates"] = updates
    if correct_first:
        del turn["question"]
        turn["answer"]["supersedes_answer_id"] = "a-1"
    path = tmp_path / f"answer-{index}.json"
    path.write_text(json.dumps(turn), encoding="utf-8")
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(path)],
    )


@pytest.mark.ac("C1")
@pytest.mark.ac("C2")
@pytest.mark.ac("C7")
@pytest.mark.parametrize("correct_audience", [False, True])
def test_public_decisions_survive_short_confirmations_and_fresh_process(
    tmp_path: Path, correct_audience: bool
) -> None:
    private_root = tmp_path / "private"
    payload = json.loads(_session_payload(tmp_path))
    payload.pop("initial_turn")
    payload["initial_request"] = "Статус обращения игрока в поддержку"
    _run("session-create", private_root=private_root, stdin=json.dumps(payload))
    _confirm_decision(tmp_path, private_root, 1, {"audience": "Игрок"})
    problem = "Игроку неясен статус обращения"
    _confirm_decision(tmp_path, private_root, 2, {"problem": problem})
    if correct_audience:
        _confirm_decision(
            tmp_path,
            private_root,
            3,
            {"audience": "Игрок и оператор поддержки"},
            correct_first=True,
        )
    _confirm_decision(
        tmp_path,
        private_root,
        4,
        {"expected_outcome": "Обе роли видят статус", "exceptions": ["Обращение закрыто"]},
    )

    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_bytes()
    first = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    second = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    assert state_path.read_bytes() == before
    assert second == first
    assert first["active_projection"]["decisions"] == {
        "audience": {
            "value": "Игрок и оператор поддержки" if correct_audience else "Игрок",
            "source_answer_id": "a-3" if correct_audience else "a-1",
            "decision_key": "decision-1",
        },
        "problem": {
            "value": problem,
            "source_answer_id": "a-2",
            "decision_key": "decision-2",
        },
        "expected_outcome": {
            "value": "Обе роли видят статус",
            "source_answer_id": "a-4",
            "decision_key": "decision-4",
        },
        "exceptions": {
            "value": ["Обращение закрыто"],
            "source_answer_id": "a-4",
            "decision_key": "decision-4",
        },
    }
    assert all(
        answer["answer_text"] == "Да" for answer in first["active_projection"]["answer_records"]
    )


@pytest.mark.ac("C9")
@pytest.mark.parametrize(
    "corruption",
    [
        "missing-intake",
        "missing-ownership",
        "duplicate-intake",
        "duplicate-ownership",
        "decision-key",
        "answered-status",
        "superseded-status",
        "unknown-scope",
        "pending-owner",
        "deferred-decision-key",
    ],
)
def test_corrupt_decision_links_fail_safely_without_writes(tmp_path: Path, corruption: str) -> None:
    private_root = tmp_path / "private"
    payload = json.loads(_session_payload(tmp_path))
    payload.pop("initial_turn")
    _run("session-create", private_root=private_root, stdin=json.dumps(payload))
    _confirm_decision(tmp_path, private_root, 1, {"audience": "Игрок"})
    _confirm_decision(tmp_path, private_root, 2, {"audience": "Обе роли"}, correct_first=True)
    if corruption == "deferred-decision-key":
        turn = _initial_turn()
        for part in ("question", "answer"):
            turn[part].update(
                question_id="q-3",
                decision_key="scope-choice",
                changed_boundary_fields=[],
            )
        turn["answer"].update(
            answer_id="a-3",
            boundary_updates={},
            scope_boundary_decision={
                "scope_id": "scope-2",
                "decision": "separate_scope",
                "details": "Другая область",
            },
        )
        turn["boundary_updates"] = {}
        switch_path = tmp_path / "switch.json"
        switch_path.write_text(json.dumps(turn), encoding="utf-8")
        _run(
            "intake-answer",
            private_root=private_root,
            args=["--prd-id", "prd-1", "--file", str(switch_path)],
        )
        switch_path.write_text(
            json.dumps(
                {
                    "action": "switch",
                    "scope_id": "scope-2",
                    "questionnaire_items": [],
                }
            ),
            encoding="utf-8",
        )
        _run(
            "scope-select",
            private_root=private_root,
            args=["--prd-id", "prd-1", "--file", str(switch_path)],
        )
        clean = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
        assert clean["control_state"]["active_scope_id"] == "scope-2"
        assert clean["active_projection"]["decisions"] == {}
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    if corruption == "missing-intake":
        state["intake_answers"].pop(0)
    elif corruption == "missing-ownership":
        state["answer_records"].pop(0)
    elif corruption == "duplicate-intake":
        state["intake_answers"].append(state["intake_answers"][0])
    elif corruption == "duplicate-ownership":
        state["answer_records"].append(state["answer_records"][0])
    elif corruption in {"decision-key", "deferred-decision-key"}:
        state["answer_records"][0]["decision_key"] = "different-key"
    elif corruption == "answered-status":
        state["answer_records"][1]["status"] = "superseded"
    elif corruption == "superseded-status":
        state["intake_answers"][1]["status"] = "superseded"
    elif corruption == "unknown-scope":
        state["answer_records"][0]["scope_id"] = "missing-scope"
    elif corruption == "pending-owner":
        state["intake_answers"][0]["status"] = "pending"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    candidate = tmp_path / "candidate.md"
    candidate.write_text(_candidate_text(), encoding="utf-8")
    before = {str(path): path.read_bytes() for path in private_root.rglob("*") if path.is_file()}

    for command in ("intake-status", "prd-dry-run"):
        args = ["--prd-id", "prd-1"]
        if command == "prd-dry-run":
            args += ["--file", str(candidate)]
        result = _run_result(
            command,
            private_root=private_root,
            args=args,
            stdin=json.dumps({"pm_result": {"status": "passed", "gaps": []}}),
        )
        assert result.returncode != 0
        assert result.stderr == ""
        error = json.loads(result.stdout)
        assert error["status"] == "error"
        assert error["code"] == "SESSION_STATE_CORRUPT"
        assert error["retryable"] is False
        assert "active_projection" not in error
        assert "Traceback" not in result.stdout
        assert str(private_root) not in result.stdout
        assert not (tmp_path / "prd.md").exists()
        assert candidate.read_text(encoding="utf-8") == _candidate_text()
        assert {
            str(path): path.read_bytes() for path in private_root.rglob("*") if path.is_file()
        } == before
