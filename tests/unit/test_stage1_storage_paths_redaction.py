from __future__ import annotations

import json
import unicodedata
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from prd_flow.contracts import (
    InputContextSnapshot,
    ProcessStage,
    ProductBoundaryRegister,
    ProductScope,
    SessionState,
    TimelineEvent,
)
from prd_flow.paths import PathSafetyError, ensure_outside_git_repo, prepared_runtime_command
from prd_flow.redaction import canonicalize_prd_text, hash_prd_text, redact_payload
from prd_flow.storage import CorruptedStateError, atomic_write_json, atomic_write_text, read_model


@pytest.mark.ac("AC-SRC-02")
def test_private_storage_inside_git_repo_is_rejected(tmp_path) -> None:
    repo = tmp_path / "repo"
    private = repo / ".prd-flow"
    (repo / ".git").mkdir(parents=True)

    with pytest.raises(PathSafetyError):
        ensure_outside_git_repo(private)


@pytest.mark.ac("AC-SRC-02")
def test_private_storage_outside_git_repo_is_allowed(tmp_path) -> None:
    target = tmp_path / "state"

    assert ensure_outside_git_repo(target) == target.absolute()


@pytest.mark.ac("AC-ENTRY-01")
def test_runtime_command_uses_installed_interpreter(tmp_path) -> None:
    command = prepared_runtime_command(tmp_path / "skill", "pre-check")

    assert command == [
        str(tmp_path / "skill" / ".venv" / "bin" / "python"),
        "-I",
        "-B",
        "-m",
        "prd_flow",
        "pre-check",
    ]


@pytest.mark.ac("AC-LANG-02")
def test_canonicalization_normalizes_newlines_and_unicode() -> None:
    composed = "Метрика: café\n"
    decomposed = "Метрика: " + unicodedata.normalize("NFD", "café") + "\r\n"

    assert canonicalize_prd_text(decomposed) == composed
    assert hash_prd_text(decomposed) == hash_prd_text(composed)
    assert hash_prd_text(composed + " ") != hash_prd_text(composed)


@pytest.mark.ac("AC-SRC-02")
def test_redaction_removes_private_values_but_keeps_allowed_prd_link() -> None:
    payload = {
        "role_packet": "Read https://public.example/prd and never expose https://corp.local/page/123",
        "url": "https://corp.local/page/123",
        "token_line": "token=abc123",
        "api_key_line": "api_key=sk_live_123",
        "secret_line": "secret=foo:bar",
        "password_line": 'password="abc:def"',
        "product_area": "cashier",
    }

    redacted = redact_payload(payload, {"https://corp.local/page/123"})

    assert "https://public.example/prd" in redacted["role_packet"]
    assert "https://corp.local/page/123" not in json.dumps(redacted)
    assert "abc123" not in redacted["token_line"]
    assert "sk_live_123" not in redacted["api_key_line"]
    assert "foo:bar" not in redacted["secret_line"]
    assert "abc:def" not in redacted["password_line"]
    assert redacted["product_area"] == "cashier"


@pytest.mark.ac("AC-STATE-01")
def test_corrupted_json_blocks_instead_of_empty_state(tmp_path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{bad json", encoding="utf-8")

    with pytest.raises(CorruptedStateError):
        read_model(path, SessionState)


@pytest.mark.ac("AC-STATE-02")
@pytest.mark.ac("AC-STATE-03")
def test_atomic_json_roundtrip_and_timeline_forbids_full_chat(tmp_path) -> None:
    state = SessionState(
        session_id="session-1",
        prd_id="prd-1",
        document_ref="doc-ref",
        input_context_snapshot=InputContextSnapshot(original_request="Need PRD"),
        active_scope_id="scope-1",
        product_scopes=[
            ProductScope(scope_id="scope-1", boundary_summary="Need PRD", status="active")
        ],
        boundary_register=ProductBoundaryRegister(original_request="Need PRD"),
        updated_at=datetime.now(UTC),
    )
    path = tmp_path / "state.json"

    atomic_write_json(path, state)

    assert read_model(path, SessionState).session_id == "session-1"
    with pytest.raises(ValidationError):
        TimelineEvent.model_validate(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "stage": ProcessStage.INTAKE.value,
                "actor": "orchestrator",
                "document_revision": 1,
                "document_hash": "sha256:" + "d" * 64,
                "full_chat": "private chat",
            }
        )


@pytest.mark.ac("AC-STATE-04")
def test_role_result_archive_is_not_created_by_storage(tmp_path) -> None:
    atomic_write_text(tmp_path / "session" / "state.json", "{}")

    assert not (tmp_path / "session" / "handoffs").exists()
    assert not (tmp_path / "session" / "agents").exists()
