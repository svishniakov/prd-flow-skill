"""Stage 2 scope-select CLI cutover tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from prd_flow.contracts import QuestionnaireItem, SessionState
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


def _initial_turn() -> dict:
    return {
        "question": {
            "question_id": "q-1",
            "topic": "scope",
            "decision_key": "scope-decision",
            "context": "context",
            "decision": "capture the first product boundary",
            "reason": "the initial scope needs a second branch",
            "question_text": "Do we need a second scope?",
            "changed_boundary_fields": ["audience"],
        },
        "answer": {
            "answer_id": "a-1",
            "question_id": "q-1",
            "topic": "scope",
            "decision_key": "scope-decision",
            "answer_text": "Yes, split the work.",
            "normalized_answer": "Yes, split the work.",
            "changed_boundary_fields": ["audience"],
            "boundary_updates": {"audience": "Adult players"},
            "scope_boundary_decision": {
                "scope_id": "scope-2",
                "decision": "separate_scope",
                "details": "Scope-2 is needed",
            },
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


def test_scope_select_switch_replaces_target_scope_questionnaire_snapshot(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    state_path = private_root / "sessions" / "prd-1" / "state.json"
    state = SessionState.model_validate_json(state_path.read_text(encoding="utf-8"))
    state.questionnaire_items.append(
        QuestionnaireItem(
            question_id="q-old",
            decision_key="scope-2-old",
            scope_id="scope-2",
            intent="Old scope snapshot",
            status="answered",
            ask_count=1,
            question_text="Old question text",
            answer_id="a-old",
        )
    )
    state_path.write_text(state.model_dump_json(indent=2), encoding="utf-8")

    payload_path = tmp_path / "scope-select.json"
    payload_path.write_text(
        json.dumps(
            {
                "action": "switch",
                "scope_id": "scope-2",
                "questionnaire_items": [
                    {
                        "question_id": "q-new",
                        "decision_key": "scope-2-new",
                        "scope_id": "scope-2",
                        "intent": "New scope snapshot",
                        "status": "answered",
                        "ask_count": 1,
                        "question_text": "New question text",
                        "answer_id": "a-new",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    report = _run(
        "scope-select",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )
    assert report["status"] == "ok"
    updated = SessionState.model_validate_json(state_path.read_text(encoding="utf-8"))
    scope_two_items = [item for item in updated.questionnaire_items if item.scope_id == "scope-2"]
    assert [item.decision_key for item in scope_two_items] == ["scope-2-new"]
    assert updated.active_scope_id == "scope-2"
    assert updated.intake_status.value == "dry_run"


def test_scope_select_switch_requires_rebuilt_questionnaire(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    payload_path = tmp_path / "scope-select.json"
    payload_path.write_text(
        json.dumps({"action": "switch", "scope_id": "scope-2"}),
        encoding="utf-8",
    )

    result = _run_result(
        "scope-select",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    assert result.returncode != 0
    assert "scope-select failed" in result.stderr


def test_scope_select_continue_current_keeps_deferred_scope(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    payload_path = tmp_path / "scope-select.json"
    payload_path.write_text(json.dumps({"action": "continue_current"}), encoding="utf-8")

    report = _run(
        "scope-select",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(payload_path)],
    )

    assert report["status"] == "ok"
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    updated = SessionState.model_validate_json(state_path.read_text(encoding="utf-8"))
    scopes = {scope.scope_id: scope.status for scope in updated.product_scopes}
    assert updated.active_scope_id == "scope-1"
    assert scopes == {"scope-1": "active", "scope-2": "deferred"}
