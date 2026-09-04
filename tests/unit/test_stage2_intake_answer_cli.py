"""Stage 2 intake-answer CLI atomicity tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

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


def _candidate_text() -> str:
    return (
        "# PRD\n\n## Audience\nAdult players\n\n## Problem\nUnexpected deposit friction\n\n"
        "## Expected Outcome\nA safer and clearer deposit flow\n"
    )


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

    assert result.returncode != 0
    assert "intake-answer failed" in result.stderr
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
