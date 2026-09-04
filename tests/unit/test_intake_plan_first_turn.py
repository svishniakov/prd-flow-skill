"""Stage 1 schema v4 session foundation tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from subprocess import CompletedProcess

import pytest
from pydantic import ValidationError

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


def _initial_turn() -> dict:
    return {
        "question": {
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "context": "context",
            "decision": "capture the first product boundary",
            "reason": "the PRD cannot start without the first boundary",
            "question_text": "Who is the audience and what problem should the PRD solve?",
            "changed_boundary_fields": ["audience", "problem", "expected_outcome"],
        },
        "answer": {
            "answer_id": "a-1",
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "answer_text": "Adult players need a safer deposit flow.",
            "normalized_answer": "Adult players need a safer deposit flow.",
            "changed_boundary_fields": ["audience", "problem", "expected_outcome"],
            "boundary_updates": {
                "audience": "Adult players",
                "problem": "Unexpected deposit friction",
                "expected_outcome": "A safer and clearer deposit flow",
            },
        },
        "boundary_updates": {
            "audience": "Adult players",
            "problem": "Unexpected deposit friction",
            "expected_outcome": "A safer and clearer deposit flow",
        },
    }


def _session_payload(tmp_path: Path, *, initial_turn: dict | None = None) -> str:
    payload = {
        "session_id": "session-1",
        "prd_id": "prd-1",
        "document_ref": str(tmp_path / "prd.md"),
        "initial_request": "Need a safer deposit flow",
        "source_versions": {},
    }
    if initial_turn is not None:
        payload["initial_turn"] = initial_turn
    return json.dumps(payload)


def test_empty_session_create_persists_input_snapshot_only(tmp_path: Path) -> None:
    private_root = tmp_path / "private"

    created = _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(tmp_path),
    )
    state = SessionState.model_validate_json(
        (private_root / "sessions" / "prd-1" / "state.json").read_text(encoding="utf-8")
    )

    assert created["status"] == "ok"
    assert created["next_action"] == "ask-user"
    assert created["schema_version"] == 4
    assert created["stage"] == "intake"
    assert created["state_saved"] is True
    assert created["write_attempts"] == 1
    assert created["max_retries"] == 3
    assert created["idempotent_replay"] is False
    assert state.schema_version == 4
    assert state.input_context_snapshot is not None
    assert state.input_context_snapshot.original_request == "Need a safer deposit flow"
    assert state.active_scope_id == "scope-1"
    assert len(state.product_scopes) == 1
    assert state.product_scopes[0].status == "active"
    assert state.questionnaire_items == []
    assert state.answer_records == []


def test_session_create_with_first_turn_is_atomic(tmp_path: Path) -> None:
    private_root = tmp_path / "private"

    created = _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(tmp_path, initial_turn=_initial_turn()),
    )
    state = SessionState.model_validate_json(
        (private_root / "sessions" / "prd-1" / "state.json").read_text(encoding="utf-8")
    )

    assert created["schema_version"] == 4
    assert created["next_action"] == "run-prd-dry-run"
    assert state.questionnaire_items[0].status == "answered"
    assert state.questionnaire_items[0].decision_key == "audience-problem"
    assert state.answer_records[0].status == "active"
    assert state.answer_records[0].decision_key == "audience-problem"
    assert state.current_question_id is None
    assert state.current_decision_key is None


def test_session_create_rejects_invalid_first_turn_without_partial_state(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    payload = _session_payload(tmp_path, initial_turn=_initial_turn())
    broken = json.loads(payload)
    broken["initial_turn"]["answer"]["decision_key"] = "different-key"

    result = _run_result("session-create", private_root=private_root, stdin=json.dumps(broken))

    assert result.returncode != 0
    error = json.loads(result.stdout)
    assert error["status"] == "error"
    assert error["code"] == "SESSION_CREATE_PAYLOAD_INVALID"
    assert error["retryable"] is False
    assert "initial_turn" in error["details"]["fields"]
    assert result.stderr == ""
    assert not (private_root / "sessions" / "prd-1" / "state.json").exists()


def test_session_state_requires_one_active_scope_and_unique_active_answers() -> None:
    with pytest.raises(ValidationError):
        SessionState.model_validate(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": "doc-ref",
                "input_context_snapshot": {
                    "original_request": "Need a safer deposit flow",
                },
                "product_scopes": [],
                "boundary_register": {"original_request": "Need a safer deposit flow"},
                "updated_at": "2026-09-02T00:00:00+00:00",
            }
        )
