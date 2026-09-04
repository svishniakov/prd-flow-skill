from __future__ import annotations

import json
from pathlib import Path

import pytest

from prd_flow.contracts import SessionState
from prd_flow.redaction import hash_prd_text
from prd_flow.state_machine import create_session_state
from prd_flow.storage import (
    DryRunCandidateRecord,
    commit_dry_run_candidate,
    dry_run_candidate_path,
    dry_run_operation_path,
    dry_run_prepared_state_path,
    prepare_dry_run_candidate,
    read_model,
    recover_dry_run_candidate,
)


def _state(private_root: Path, prd_id: str, document_ref: Path):
    state = create_session_state(
        session_id="session-1",
        prd_id=prd_id,
        document_ref=str(document_ref),
        initial_request="Need PRD",
        source_versions={},
    )
    state_path = private_root / "sessions" / prd_id / "state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(state.model_dump(mode="json"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return state_path, state


def _fail_on(step_name: str):
    def _hook(step: str) -> None:
        if step == step_name:
            raise RuntimeError(f"{step_name} failed")

    return _hook


@pytest.mark.parametrize(
    "fail_step",
    ["candidate_written", "prepared_state_written", "operation_written"],
)
def test_prepare_candidate_faults_preserve_existing_document(
    tmp_path: Path,
    fail_step: str,
) -> None:
    private_root = tmp_path / "private"
    document_ref = tmp_path / "prd.md"
    document_ref.write_text("old prd", encoding="utf-8")
    _, state = _state(private_root, "prd-1", document_ref)

    candidate_text = "# PRD\nnew candidate\n"
    candidate_hash = hash_prd_text(candidate_text)
    prepared_state = state.model_copy(
        update={
            "document_revision": 1,
            "prd_revision": 1,
            "document_hash": candidate_hash,
            "prd_hash": candidate_hash,
        },
        deep=True,
    )

    with pytest.raises(RuntimeError, match=f"{fail_step} failed"):
        prepare_dry_run_candidate(
            private_root,
            prd_id="prd-1",
            document_ref=str(document_ref),
            state_path=str(private_root / "sessions" / "prd-1" / "state.json"),
            candidate_text=candidate_text,
            candidate_hash=candidate_hash,
            context_hash="sha256:" + "1" * 64,
            projection_hash="sha256:" + "2" * 64,
            prepared_state_payload=prepared_state,
            step_hook=_fail_on(fail_step),
        )

    assert document_ref.read_text(encoding="utf-8") == "old prd"
    assert dry_run_candidate_path(private_root, "prd-1", candidate_hash).exists()
    assert dry_run_prepared_state_path(private_root, "prd-1").exists() is (
        fail_step != "candidate_written"
    )
    if fail_step == "candidate_written" or fail_step == "prepared_state_written":
        assert not dry_run_operation_path(private_root, "prd-1").exists()
    else:
        assert dry_run_operation_path(private_root, "prd-1").exists()
        recover_dry_run_candidate(private_root, prd_id="prd-1")
        assert document_ref.read_text(encoding="utf-8") == candidate_text
        assert read_model(
            private_root / "sessions" / "prd-1" / "state.json",
            SessionState,
        ).document_hash == candidate_hash
        assert (
            read_model(dry_run_operation_path(private_root, "prd-1"), DryRunCandidateRecord)
            .status
            == "committed"
        )


@pytest.mark.parametrize("fail_step", ["document_written", "state_written", "operation_committed"])
def test_commit_candidate_recovery_finishes_after_partial_write(
    tmp_path: Path,
    fail_step: str,
) -> None:
    private_root = tmp_path / "private"
    document_ref = tmp_path / "prd.md"
    document_ref.write_text("old prd", encoding="utf-8")
    state_path, state = _state(private_root, "prd-1", document_ref)

    candidate_text = "# PRD\nnew candidate\n"
    candidate_hash = hash_prd_text(candidate_text)
    record = prepare_dry_run_candidate(
        private_root,
        prd_id="prd-1",
        document_ref=str(document_ref),
        state_path=str(state_path),
        candidate_text=candidate_text,
        candidate_hash=candidate_hash,
        context_hash="sha256:" + "1" * 64,
        projection_hash="sha256:" + "2" * 64,
            prepared_state_payload=state.model_copy(
                update={
                    "document_revision": 1,
                    "prd_revision": 1,
                    "document_hash": candidate_hash,
                    "prd_hash": candidate_hash,
                },
                deep=True,
            ),
    )
    prepared_state = state.model_copy(
        update={
            "document_revision": 1,
            "prd_revision": 1,
            "document_hash": candidate_hash,
            "prd_hash": candidate_hash,
        },
        deep=True,
    )

    with pytest.raises(RuntimeError, match=f"{fail_step} failed"):
        commit_dry_run_candidate(
            private_root,
            record,
            state_payload=prepared_state,
            step_hook=_fail_on(fail_step),
        )

    recovered = recover_dry_run_candidate(
        private_root,
        prd_id="prd-1",
    )
    assert recovered is None
    assert document_ref.read_text(encoding="utf-8") == candidate_text
    assert read_model(state_path, SessionState).document_hash == candidate_hash
    assert (
        read_model(dry_run_operation_path(private_root, "prd-1"), DryRunCandidateRecord).status
        == "committed"
    )


def test_recovery_accepts_step_hook_for_its_own_commit_write(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    document_ref = tmp_path / "prd.md"
    document_ref.write_text("old prd", encoding="utf-8")
    state_path, state = _state(private_root, "prd-1", document_ref)

    candidate_text = "# PRD\nnew candidate\n"
    candidate_hash = hash_prd_text(candidate_text)
    prepare_dry_run_candidate(
        private_root,
        prd_id="prd-1",
        document_ref=str(document_ref),
        state_path=str(state_path),
        candidate_text=candidate_text,
        candidate_hash=candidate_hash,
        context_hash="sha256:" + "1" * 64,
        projection_hash="sha256:" + "2" * 64,
            prepared_state_payload=state.model_copy(
                update={
                    "document_revision": 1,
                    "prd_revision": 1,
                    "document_hash": candidate_hash,
                    "prd_hash": candidate_hash,
                },
                deep=True,
            ),
    )
    with pytest.raises(RuntimeError, match="operation_committed failed"):
        recover_dry_run_candidate(
            private_root,
            prd_id="prd-1",
            step_hook=_fail_on("operation_committed"),
        )

    recover_dry_run_candidate(private_root, prd_id="prd-1")

    assert document_ref.read_text(encoding="utf-8") == candidate_text
    assert read_model(state_path, SessionState).document_hash == candidate_hash
