"""Stage 2 intake-answer CLI atomicity tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import prd_flow.cli as cli
from prd_flow.contracts import SessionState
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


def _session_payload(tmp_path: Path) -> str:
    return json.dumps(
        {
            "session_id": "session-1",
            "prd_id": "prd-1",
            "document_ref": str(tmp_path / "prd.md"),
            "initial_request": "Need a safer deposit flow",
            "source_versions": {},
        }
    )


def _answer_payload() -> dict:
    return {
        "question": {
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "decision-1",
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
            "decision_key": "decision-1",
            "answer_text": "Adult players need a safer deposit flow.",
            "normalized_answer": "Adult players need a safer deposit flow.",
            "changed_boundary_fields": ["audience"],
            "boundary_updates": {"audience": "Adult players"},
        },
        "boundary_updates": {"audience": "Adult players"},
        "questionnaire_items": [
            {
                "question_id": "q-1",
                "decision_key": "decision-1",
                "scope_id": "scope-1",
                "intent": "capture the first product boundary",
                "status": "answered",
                "ask_count": 1,
                "question_text": "Who is the audience and what problem should the PRD solve?",
                "answer_id": "a-1",
            }
        ],
    }


def _scope_answer_payload(boundary_updates: dict[str, object]) -> dict:
    payload = _answer_payload()
    changed_fields = list(boundary_updates)
    payload["question"]["changed_boundary_fields"] = changed_fields
    payload["answer"]["changed_boundary_fields"] = changed_fields
    payload["answer"]["boundary_updates"] = boundary_updates
    payload["boundary_updates"] = boundary_updates
    return payload


def _candidate_text() -> str:
    return (
        "# PRD\n\n## Audience\nAdult players\n\n## Problem\nUnexpected deposit friction\n\n"
        "## Expected Outcome\nA safer and clearer deposit flow\n"
    )


def _assert_safe_intake_error(
    result: subprocess.CompletedProcess[str],
    *,
    code: str,
    private_root: Path,
) -> dict:
    assert result.returncode != 0
    assert result.stderr == ""
    error = json.loads(result.stdout)
    assert error["status"] == "error"
    assert error["code"] == code
    assert error["retryable"] is False
    assert error["message"]
    assert error["action"]
    assert "Traceback" not in result.stdout
    assert str(private_root) not in result.stdout
    return error


def test_intake_answer_can_create_and_close_question_atomically(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    payload_path = tmp_path / "answer.json"
    payload_path.write_text(json.dumps(_answer_payload()), encoding="utf-8")
    report = _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    assert report == {
        "boundary_version": 2,
        "status": "ok",
        "topic": None,
    }

    state = SessionState.model_validate_json(
        (private_root / "sessions" / "prd-1" / "state.json").read_text(encoding="utf-8")
    )
    assert state.current_question_id is None
    assert state.current_decision_key is None
    assert state.intake_questions[0].status == "answered"
    assert state.intake_answers[0].answer_id == "a-1"
    scope_one_keys = [
        item.decision_key for item in state.questionnaire_items if item.scope_id == "scope-1"
    ]
    assert scope_one_keys == ["decision-1"]


def test_intake_answer_failure_leaves_state_unchanged(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_text(encoding="utf-8")

    broken_payload = _answer_payload()
    broken_payload["questionnaire_items"][0]["scope_id"] = "scope-2"
    payload_path = tmp_path / "broken-answer.json"
    payload_path.write_text(json.dumps(broken_payload), encoding="utf-8")

    result = _run_result(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    _assert_safe_intake_error(
        result,
        code="INTAKE_ANSWER_CONFLICT",
        private_root=private_root,
    )
    assert state_path.read_text(encoding="utf-8") == before


def test_intake_answer_unknown_boundary_field_returns_safe_error_and_keeps_state(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_text(encoding="utf-8")

    broken_payload = _answer_payload()
    broken_payload["question"]["changed_boundary_fields"] = ["conversation_ownership"]
    broken_payload["answer"]["changed_boundary_fields"] = ["conversation_ownership"]
    broken_payload["answer"]["boundary_updates"] = {
        "conversation_ownership": "Use the existing lead ownership flow."
    }
    broken_payload["boundary_updates"] = {
        "conversation_ownership": "Use the existing lead ownership flow."
    }
    payload_path = tmp_path / "unknown-boundary-field.json"
    payload_path.write_text(json.dumps(broken_payload), encoding="utf-8")

    result = _run_result(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    _assert_safe_intake_error(
        result,
        code="INTAKE_ANSWER_BOUNDARY_FIELD_INVALID",
        private_root=private_root,
    )
    assert state_path.read_text(encoding="utf-8") == before


def test_intake_answer_list_boundary_fields_are_saved_with_declared_types(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    boundary_updates = {
        "included_scope": ["Handle incoming messages"],
        "excluded_scope": ["Start outbound conversations"],
        "primary_scenario": "A customer starts a conversation.",
        "rules_and_branches": ["Only the customer can start a conversation"],
    }
    payload_path = tmp_path / "list-boundary-fields.json"
    payload_path.write_text(
        json.dumps(_scope_answer_payload(boundary_updates)),
        encoding="utf-8",
    )

    report = _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    assert report["status"] == "ok"
    state = SessionState.model_validate_json(
        (private_root / "sessions" / "prd-1" / "state.json").read_text(encoding="utf-8")
    )
    assert state.boundary_register.included_scope == ["Handle incoming messages"]
    assert state.boundary_register.excluded_scope == ["Start outbound conversations"]
    assert state.boundary_register.primary_scenario == "A customer starts a conversation."
    assert state.boundary_register.rules_and_branches == [
        "Only the customer can start a conversation"
    ]


def test_intake_answer_scalar_for_list_boundary_field_returns_safe_error(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_text(encoding="utf-8")
    payload_path = tmp_path / "scalar-list-boundary-field.json"
    payload_path.write_text(
        json.dumps(
            _scope_answer_payload(
                {
                    "included_scope": "Handle incoming messages",
                    "excluded_scope": "Start outbound conversations",
                    "primary_scenario": "A customer starts a conversation.",
                    "rules_and_branches": "Only the customer can start a conversation",
                }
            )
        ),
        encoding="utf-8",
    )

    result = _run_result(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    _assert_safe_intake_error(
        result,
        code="INTAKE_ANSWER_BOUNDARY_VALUE_INVALID",
        private_root=private_root,
    )
    assert state_path.read_text(encoding="utf-8") == before


def test_intake_answer_invalid_payload_returns_safe_error(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))
    payload_path = tmp_path / "invalid-answer.json"
    payload_path.write_text("{bad json", encoding="utf-8")

    result = _run_result(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    _assert_safe_intake_error(
        result,
        code="INTAKE_ANSWER_PAYLOAD_INVALID",
        private_root=private_root,
    )


@pytest.mark.ac("AC-CORRECTION-02")
@pytest.mark.ac("AC-CORRECTION-07")
def test_intake_answer_missing_supersede_returns_safe_error_and_keeps_state(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    session_payload = json.loads(_session_payload(tmp_path))
    initial_turn = _answer_payload()
    session_payload["initial_turn"] = {
        "question": initial_turn["question"],
        "answer": initial_turn["answer"],
        "boundary_updates": initial_turn["boundary_updates"],
    }
    _run("session-create", private_root=private_root, stdin=json.dumps(session_payload))
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_text(encoding="utf-8")
    correction = _answer_payload()["answer"] | {
        "answer_id": "a-2",
        "answer_text": "Adult users need a corrected flow.",
        "normalized_answer": "Adult users need a corrected flow.",
        "boundary_updates": {"audience": "Adult users"},
    }
    payload_path = tmp_path / "missing-supersede.json"
    payload_path.write_text(json.dumps({"answer": correction}), encoding="utf-8")

    result = _run_result(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    _assert_safe_intake_error(
        result,
        code="INTAKE_ANSWER_SUPERSEDES_REQUIRED",
        private_root=private_root,
    )
    assert state_path.read_text(encoding="utf-8") == before


def test_intake_answer_invalid_supersede_returns_safe_error_and_keeps_state(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    session_payload = json.loads(_session_payload(tmp_path))
    initial_turn = _answer_payload()
    session_payload["initial_turn"] = {
        "question": initial_turn["question"],
        "answer": initial_turn["answer"],
        "boundary_updates": initial_turn["boundary_updates"],
    }
    _run("session-create", private_root=private_root, stdin=json.dumps(session_payload))
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_text(encoding="utf-8")
    correction = _answer_payload()["answer"] | {
        "answer_id": "a-2",
        "answer_text": "Adult users need a corrected flow.",
        "normalized_answer": "Adult users need a corrected flow.",
        "boundary_updates": {"audience": "Adult users"},
        "supersedes_answer_id": "missing-answer",
    }
    payload_path = tmp_path / "invalid-supersede.json"
    payload_path.write_text(json.dumps({"answer": correction}), encoding="utf-8")

    result = _run_result(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    _assert_safe_intake_error(
        result,
        code="INTAKE_ANSWER_SUPERSEDES_INVALID",
        private_root=private_root,
    )
    assert state_path.read_text(encoding="utf-8") == before


def test_intake_answer_stale_question_returns_safe_error_and_keeps_state(
    tmp_path: Path,
) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))
    first_question_path = tmp_path / "question-1.json"
    first_question_path.write_text(json.dumps(_answer_payload()["question"]), encoding="utf-8")
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(first_question_path)],
    )
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_text(encoding="utf-8")
    stale_payload = _answer_payload()
    stale_payload["question"] = stale_payload["question"] | {
        "question_id": "q-2",
        "decision_key": "decision-2",
        "question_text": "What separate decision should be captured?",
    }
    stale_payload["answer"] = stale_payload["answer"] | {
        "answer_id": "a-2",
        "question_id": "q-2",
        "decision_key": "decision-2",
        "answer_text": "Capture a separate decision.",
        "normalized_answer": "Capture a separate decision.",
    }
    payload_path = tmp_path / "stale-question.json"
    payload_path.write_text(json.dumps(stale_payload), encoding="utf-8")

    result = _run_result(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    _assert_safe_intake_error(
        result,
        code="INTAKE_ANSWER_STALE_QUESTION",
        private_root=private_root,
    )
    assert state_path.read_text(encoding="utf-8") == before


def test_intake_answer_duplicate_id_returns_conflict_and_keeps_state(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    session_payload = json.loads(_session_payload(tmp_path))
    initial_turn = _answer_payload()
    session_payload["initial_turn"] = {
        "question": initial_turn["question"],
        "answer": initial_turn["answer"],
        "boundary_updates": initial_turn["boundary_updates"],
    }
    _run("session-create", private_root=private_root, stdin=json.dumps(session_payload))
    next_question = _answer_payload()["question"] | {
        "question_id": "q-2",
        "decision_key": "decision-2",
        "question_text": "What separate decision should be captured?",
    }
    question_path = tmp_path / "question-2.json"
    question_path.write_text(json.dumps(next_question), encoding="utf-8")
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(question_path)],
    )
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_text(encoding="utf-8")
    duplicate_answer = _answer_payload()["answer"] | {
        "question_id": "q-2",
        "decision_key": "decision-2",
        "answer_text": "Capture a separate decision.",
        "normalized_answer": "Capture a separate decision.",
    }
    payload_path = tmp_path / "duplicate-answer.json"
    payload_path.write_text(json.dumps({"answer": duplicate_answer}), encoding="utf-8")

    result = _run_result(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    _assert_safe_intake_error(
        result,
        code="INTAKE_ANSWER_CONFLICT",
        private_root=private_root,
    )
    assert state_path.read_text(encoding="utf-8") == before


def test_intake_answer_storage_failure_returns_safe_error_and_keeps_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))
    payload_path = tmp_path / "answer.json"
    payload_path.write_text(json.dumps(_answer_payload()), encoding="utf-8")
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_text(encoding="utf-8")

    def fail_save(_private_root: Path, _state: SessionState) -> None:
        raise OSError("write failed")

    monkeypatch.setattr(cli, "_save_state", fail_save)

    return_code = cli._handle_intake_answer(str(private_root), "prd-1", str(payload_path))
    captured = capsys.readouterr()

    assert return_code == 1
    assert captured.err == ""
    error = json.loads(captured.out)
    assert error["code"] == "INTAKE_ANSWER_STORAGE_FAILED"
    assert "Traceback" not in captured.out
    assert str(private_root) not in captured.out
    assert state_path.read_text(encoding="utf-8") == before


def test_intake_answer_correction_invalidates_downstream_handlers(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    candidate_file = tmp_path / "candidate.md"
    prd_file = tmp_path / "prd.md"
    check_file = tmp_path / "check.json"
    response_file = tmp_path / "publication-response.json"
    candidate_file.write_text(_candidate_text(), encoding="utf-8")
    check_file.write_text(json.dumps({"status": "pass", "summary": "ok"}), encoding="utf-8")
    response_file.write_text(
        json.dumps({"url": "https://example.test/prd-1", "version": "1"}),
        encoding="utf-8",
    )
    session_payload = json.loads(_session_payload(tmp_path))
    initial_turn_payload = _answer_payload()
    session_payload["initial_turn"] = {
        "question": initial_turn_payload["question"],
        "answer": initial_turn_payload["answer"],
        "boundary_updates": initial_turn_payload["boundary_updates"],
    }
    _run("session-create", private_root=private_root, stdin=json.dumps(session_payload))
    _run(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=json.dumps({"pm_result": {"status": "passed", "gaps": []}}),
    )

    correction_payload = {
        "answer": {
            "answer_id": "a-2",
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "decision-1",
            "answer_text": "Adult players need a safer deposit flow v2.",
            "normalized_answer": "Adult players need a safer deposit flow v2.",
            "changed_boundary_fields": ["audience"],
            "boundary_updates": {"audience": "Adult players v2"},
            "supersedes_answer_id": "a-1",
        },
        "boundary_updates": {"audience": "Adult players v2"},
    }
    payload_path = tmp_path / "correction.json"
    payload_path.write_text(json.dumps(correction_payload), encoding="utf-8")
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    state = SessionState.model_validate_json(
        (private_root / "sessions" / "prd-1" / "state.json").read_text(encoding="utf-8")
    )
    assert state.dry_run_result is None
    assert state.publication_approval is None

    save_result = _run_result(
        "save-prd",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(prd_file)],
        stdin=json.dumps({"revision_context": {"origin": "user", "kind": "editorial"}}),
    )
    record_check_result = _run_result(
        "record-check",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(check_file)],
        stdin=json.dumps({"kind": "sequential-thinking"}),
    )
    prepare_publication_result = _run_result(
        "prepare-publication",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=json.dumps({"operation": "create", "target_ref": "target-1"}),
    )
    record_publication_result = _run_result(
        "record-publication",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(response_file)],
        stdin=json.dumps(
            {
                "operation": "create",
                "target": {
                    "operation": "create",
                    "space": "SPACE",
                    "title": "Title",
                    "opaque_ref": "target-1",
                },
                "local_prd_file": str(prd_file),
            }
        ),
    )

    assert save_result.returncode != 0
    assert record_check_result.returncode != 0
    assert prepare_publication_result.returncode != 0
    assert record_publication_result.returncode != 0
    assert save_result.stderr.strip() == "save-prd failed"
    assert record_check_result.stderr.strip() == "record-check failed"
    assert prepare_publication_result.stderr.strip() == "prepare-publication failed"
    assert record_publication_result.stderr.strip() == "record-publication failed"
