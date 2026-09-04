from __future__ import annotations

import errno
import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

import prd_flow.cli as cli
from prd_flow.contracts import SessionCreatePayload, SessionState
from prd_flow.paths import RuntimeEnvironmentError, prepared_runtime_command
from prd_flow.storage import (
    TemporaryWriteExhaustedError,
    atomic_write_json,
    atomic_write_json_with_retry,
    probe_private_storage,
)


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


def _session_payload(tmp_path: Path, *, initial_request: str = "Need a safer flow") -> dict:
    return {
        "session_id": "session-1",
        "prd_id": "prd-1",
        "document_ref": str(tmp_path / "prd.md"),
        "initial_request": initial_request,
        "source_versions": {},
    }


def _support_files(tmp_path: Path) -> dict[str, object]:
    return {
        "question.json": {
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "context": "context",
            "decision": "capture the first product boundary",
            "reason": "need the first boundary",
            "question_text": "Who is the audience and what problem should the PRD solve?",
            "changed_boundary_fields": ["audience"],
        },
        "answer.json": {
            "answer_id": "a-1",
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "answer_text": "Adult players need a safer deposit flow.",
            "normalized_answer": "Adult players need a safer deposit flow.",
            "changed_boundary_fields": ["audience"],
            "boundary_updates": {"audience": "Adult players"},
        },
        "scope-select.json": {"action": "continue_current"},
        "candidate.md": "# PRD\n\n## Audience\nA\n",
        "prd.md": "# PRD\n\n## Audience\nA\n",
        "check.json": {"status": "pass", "summary": "ok"},
        "response.json": {"url": "https://example.test/prd-1", "version": "1"},
    }


SESSION_READING_CASES = [
    ("session-status", ["--prd-id", "prd-1"], ""),
    ("intake-status", ["--prd-id", "prd-1"], ""),
    ("intake-question", ["--prd-id", "prd-1", "--file", "question.json"], ""),
    ("intake-answer", ["--prd-id", "prd-1", "--file", "answer.json"], ""),
    ("scope-select", ["--prd-id", "prd-1", "--file", "scope-select.json"], ""),
    (
        "prd-dry-run",
        ["--prd-id", "prd-1", "--file", "candidate.md"],
        json.dumps({"pm_result": {"status": "passed", "gaps": []}}),
    ),
    ("check-template", ["--prd-id", "prd-1"], ""),
    (
        "save-prd",
        ["--prd-id", "prd-1", "--file", "prd.md"],
        json.dumps({"revision_context": {"origin": "initial"}}),
    ),
    (
        "record-check",
        ["--prd-id", "prd-1", "--file", "check.json"],
        json.dumps({"kind": "sequential-thinking"}),
    ),
    ("next-action", ["--prd-id", "prd-1"], ""),
    (
        "prepare-publication",
        ["--prd-id", "prd-1", "--file", "prd.md"],
        json.dumps({"operation": "create", "target_ref": "target-1"}),
    ),
    (
        "record-publication",
        ["--prd-id", "prd-1", "--file", "response.json"],
        json.dumps(
            {
                "operation": "create",
                "target": {
                    "operation": "create",
                    "space": "SPACE",
                    "title": "Title",
                    "opaque_ref": "target-1",
                },
                "local_prd_file": "prd.md",
            }
        ),
    ),
]


def _resolved_args(tmp_path: Path, args: list[str]) -> list[str]:
    files = _support_files(tmp_path)
    for filename, payload in files.items():
        path = tmp_path / filename
        if isinstance(payload, str):
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(json.dumps(payload), encoding="utf-8")
    return [
        str(tmp_path / item)
        if item in files or item.endswith(".json") or item.endswith(".md")
        else item
        for item in args
    ]


def _assert_safe_error(result: subprocess.CompletedProcess[str], code: str) -> None:
    assert result.returncode != 0
    error = json.loads(result.stdout)
    assert error["status"] == "error"
    assert error["code"] == code
    assert error["retryable"] is False
    assert error["message"]
    assert error["action"]
    assert result.stderr == ""
    assert "Traceback" not in result.stdout


def test_session_create_payload_contract_is_typed() -> None:
    with pytest.raises(ValidationError):
        SessionCreatePayload.model_validate({"prd_id": "prd-1"})
    with pytest.raises(ValidationError):
        SessionCreatePayload.model_validate(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": "doc-ref",
                "initial_request": " ",
            }
        )


def test_session_create_invalid_payload_returns_structured_error(tmp_path: Path) -> None:
    result = _run_result(
        "session-create",
        private_root=tmp_path / "private",
        stdin=json.dumps({"prd_id": "prd-1"}),
    )

    _assert_safe_error(result, "SESSION_CREATE_PAYLOAD_INVALID")
    error = json.loads(result.stdout)
    assert "session_id" in error["details"]["fields"]
    assert "document_ref" in error["details"]["fields"]
    assert "initial_request" in error["details"]["fields"]
    assert not (tmp_path / "private" / "sessions" / "prd-1" / "state.json").exists()


def test_session_create_saves_state_and_replays_idempotently(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    payload = json.dumps(_session_payload(tmp_path))

    first = _run("session-create", private_root=private_root, stdin=payload)
    second = _run("session-create", private_root=private_root, stdin=payload)
    state = SessionState.model_validate_json(
        (private_root / "sessions" / "prd-1" / "state.json").read_text(encoding="utf-8")
    )

    assert first["state_saved"] is True
    assert first["write_attempts"] == 1
    assert first["max_retries"] == 3
    assert first["idempotent_replay"] is False
    assert second["state_saved"] is True
    assert second["write_attempts"] == 0
    assert second["idempotent_replay"] is True
    assert state.input_context_snapshot.original_request == "Need a safer flow"


def test_session_create_conflict_does_not_overwrite_existing_state(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=json.dumps(_session_payload(tmp_path)))
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    before = state_path.read_text(encoding="utf-8")

    result = _run_result(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(_session_payload(tmp_path, initial_request="Different request")),
    )

    _assert_safe_error(result, "SESSION_CREATE_CONFLICT")
    assert state_path.read_text(encoding="utf-8") == before


def test_temporary_write_retry_succeeds_on_fourth_attempt(tmp_path: Path) -> None:
    calls = 0

    def flaky_writer(path: Path, payload: object) -> None:
        nonlocal calls
        calls += 1
        if calls < 4:
            raise OSError(errno.EAGAIN, "try again")
        atomic_write_json(path, payload)

    attempts = atomic_write_json_with_retry(
        tmp_path / "state.json",
        {"ok": True},
        sleep=lambda _: None,
        writer=flaky_writer,
    )

    assert attempts == 4
    assert calls == 4
    assert json.loads((tmp_path / "state.json").read_text(encoding="utf-8")) == {"ok": True}


def test_temporary_write_retry_stops_after_four_attempts(tmp_path: Path) -> None:
    calls = 0

    def failing_writer(path: Path, payload: object) -> None:
        nonlocal calls
        calls += 1
        raise OSError(errno.EBUSY, "busy")

    with pytest.raises(TemporaryWriteExhaustedError) as exc_info:
        atomic_write_json_with_retry(
            tmp_path / "state.json",
            {"ok": True},
            sleep=lambda _: None,
            writer=failing_writer,
        )

    assert exc_info.value.attempts == 4
    assert calls == 4
    assert not (tmp_path / "state.json").exists()


def test_private_storage_probe_leaves_no_user_data(tmp_path: Path) -> None:
    private_root = tmp_path / "private"

    probe_private_storage(private_root)

    assert list(private_root.iterdir()) == []


def test_pre_check_blocks_when_write_probe_fails(tmp_path: Path, monkeypatch) -> None:
    def fail_probe(path: Path) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(cli, "probe_private_storage", fail_probe)

    report = cli._pre_check_report(tmp_path / "private")

    assert report["status"] == "blocked"
    assert report["ready_for_intake"] is False
    error = report["blocking_errors"][0]
    assert error["code"] == "SESSION_STORE_UNAVAILABLE"
    assert str(tmp_path) not in json.dumps(report)


def test_runtime_error_classification_is_specific() -> None:
    assert (
        cli._runtime_error_code(RuntimeEnvironmentError("uv is not installed or not on PATH"))
        == "RUNTIME_UV_UNAVAILABLE"
    )
    assert (
        cli._runtime_error_code(RuntimeEnvironmentError("Python 3.12 or newer is required"))
        == "RUNTIME_PYTHON_UNSUPPORTED"
    )
    assert cli._runtime_error_code(RuntimeEnvironmentError("prepared environment")) == (
        "RUNTIME_ENV_UNAVAILABLE"
    )


@pytest.mark.parametrize("command,args,stdin", SESSION_READING_CASES)
@pytest.mark.parametrize(
    ("state_text", "expected_code"),
    [(None, "SESSION_STATE_MISSING"), ("{bad json", "SESSION_STATE_CORRUPT")],
)
def test_session_reading_commands_reject_missing_and_corrupt_state_safely(
    tmp_path: Path,
    command: str,
    args: list[str],
    stdin: str,
    state_text: str | None,
    expected_code: str,
) -> None:
    private_root = tmp_path / "private"
    if state_text is not None:
        state_dir = private_root / "sessions" / "prd-1"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text(state_text, encoding="utf-8")

    result = _run_result(
        command,
        private_root=private_root,
        stdin=stdin,
        args=_resolved_args(tmp_path, args),
    )

    _assert_safe_error(result, expected_code)
