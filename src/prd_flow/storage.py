from __future__ import annotations

import errno
import json
import os
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from prd_flow.contracts import SessionState
from prd_flow.redaction import hash_prd_text


class StorageError(RuntimeError):
    pass


class CorruptedStateError(StorageError):
    pass


class MissingStateError(CorruptedStateError):
    pass


class UnsupportedStateSchemaError(StorageError):
    pass


class TemporaryWriteExhaustedError(StorageError):
    def __init__(self, attempts: int, original_error: OSError) -> None:
        super().__init__("temporary write failure retry budget exhausted")
        self.attempts = attempts
        self.original_error = original_error


TEMPORARY_WRITE_ERRNOS = {
    errno.EAGAIN,
    errno.EBUSY,
    errno.EINTR,
    errno.ETIMEDOUT,
}


class DryRunCandidateRecord(BaseModel):
    prd_id: str
    document_ref: str
    state_path: str
    prepared_state_path: str
    candidate_path: str
    candidate_hash: str
    context_hash: str
    projection_hash: str
    status: Literal["prepared", "committed"] = "prepared"
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def dry_run_session_root(private_root: Path, prd_id: str) -> Path:
    return private_root / "sessions" / prd_id


def dry_run_candidate_path(private_root: Path, prd_id: str, candidate_hash: str) -> Path:
    return dry_run_session_root(private_root, prd_id) / "candidates" / f"{candidate_hash}.md"


def dry_run_prepared_state_path(private_root: Path, prd_id: str) -> Path:
    return dry_run_session_root(private_root, prd_id) / "dry-run-prepared-state.json"


def dry_run_operation_path(private_root: Path, prd_id: str) -> Path:
    return dry_run_session_root(private_root, prd_id) / "dry-run-operation.json"


def _invoke_step(step_hook: Callable[[str], None] | None, step: str) -> None:
    if step_hook is not None:
        step_hook(step)


def prepare_dry_run_candidate(
    private_root: Path,
    *,
    prd_id: str,
    document_ref: str,
    state_path: str,
    candidate_text: str,
    candidate_hash: str,
    context_hash: str,
    projection_hash: str,
    prepared_state_payload: BaseModel | dict | None = None,
    step_hook: Callable[[str], None] | None = None,
) -> DryRunCandidateRecord:
    if hash_prd_text(candidate_text) != candidate_hash:
        raise StorageError("candidate hash does not match candidate text")
    record = DryRunCandidateRecord(
        prd_id=prd_id,
        document_ref=document_ref,
        state_path=state_path,
        prepared_state_path=str(dry_run_prepared_state_path(private_root, prd_id)),
        candidate_path=str(dry_run_candidate_path(private_root, prd_id, candidate_hash)),
        candidate_hash=candidate_hash,
        context_hash=context_hash,
        projection_hash=projection_hash,
    )
    atomic_write_text(Path(record.candidate_path), candidate_text)
    _invoke_step(step_hook, "candidate_written")
    if prepared_state_payload is None:
        raise StorageError("prepared state payload is required")
    atomic_write_json(Path(record.prepared_state_path), prepared_state_payload)
    _invoke_step(step_hook, "prepared_state_written")
    atomic_write_json(dry_run_operation_path(private_root, prd_id), record)
    _invoke_step(step_hook, "operation_written")
    return record


def _candidate_text(record: DryRunCandidateRecord) -> str:
    return Path(record.candidate_path).read_text(encoding="utf-8")


def commit_dry_run_candidate(
    private_root: Path,
    record: DryRunCandidateRecord,
    *,
    state_payload: BaseModel | dict | None = None,
    step_hook: Callable[[str], None] | None = None,
) -> None:
    candidate_text = _candidate_text(record)
    document_ref_path = Path(record.document_ref)
    state_path = Path(record.state_path)
    operation_path = dry_run_operation_path(private_root, record.prd_id)
    prepared_state_path = Path(record.prepared_state_path)
    prepared_state_payload = (
        state_payload
        if state_payload is not None
        else read_model(prepared_state_path, SessionState)
    )
    current_state = None
    try:
        current_state = read_session_state(state_path)
    except StorageError:
        current_state = None
    current_document = None
    if document_ref_path.exists():
        current_document = document_ref_path.read_text(encoding="utf-8")
    operation_committed = False
    if operation_path.exists():
        operation_committed = (
            read_model(operation_path, DryRunCandidateRecord).status == "committed"
        )
    if (
        current_document is not None
        and hash_prd_text(current_document) == record.candidate_hash
        and current_state is not None
        and current_state.document_hash == record.candidate_hash
        and current_state.prd_hash == record.candidate_hash
        and operation_committed
    ):
        return
    atomic_write_text(document_ref_path, candidate_text)
    _invoke_step(step_hook, "document_written")
    if isinstance(prepared_state_payload, BaseModel):
        state_json = prepared_state_payload.model_dump(mode="json")
    else:
        state_json = prepared_state_payload
    atomic_write_json(state_path, state_json)
    _invoke_step(step_hook, "state_written")
    committed = record.model_copy(update={"status": "committed", "updated_at": datetime.now(UTC)})
    atomic_write_json(operation_path, committed)
    _invoke_step(step_hook, "operation_committed")


def recover_dry_run_candidate(
    private_root: Path,
    *,
    prd_id: str,
    step_hook: Callable[[str], None] | None = None,
) -> None:
    operation_path = dry_run_operation_path(private_root, prd_id)
    if not operation_path.exists():
        return
    record = read_model(operation_path, DryRunCandidateRecord)
    if record.status == "committed":
        return
    prepared_state_payload = read_model(Path(record.prepared_state_path), SessionState)
    commit_dry_run_candidate(
        private_root,
        record,
        state_payload=prepared_state_payload,
        step_hook=step_hook,
    )


def _fsync_dir(path: Path) -> None:
    if not hasattr(os, "O_DIRECTORY"):
        return
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        _fsync_dir(path.parent)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        finally:
            raise


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path, payload: BaseModel | dict) -> None:
    data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    atomic_write_text(path, text)


def is_temporary_write_error(error: OSError) -> bool:
    return error.errno in TEMPORARY_WRITE_ERRNOS


def atomic_write_json_with_retry(
    path: Path,
    payload: BaseModel | dict,
    *,
    max_retries: int = 3,
    retry_delays: tuple[float, ...] = (0.1, 0.25, 0.5),
    sleep: Callable[[float], None] = time.sleep,
    writer: Callable[[Path, BaseModel | dict], None] = atomic_write_json,
) -> int:
    for retry_index in range(max_retries + 1):
        attempt = retry_index + 1
        try:
            writer(path, payload)
            return attempt
        except OSError as exc:
            if not is_temporary_write_error(exc):
                raise
            if retry_index == max_retries:
                raise TemporaryWriteExhaustedError(attempt, exc) from exc
            sleep(retry_delays[min(retry_index, len(retry_delays) - 1)])
    raise AssertionError("unreachable retry state")


def probe_private_storage(private_root: Path) -> None:
    private_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".write-probe-", dir=private_root) as directory:
        probe_path = Path(directory) / "probe.json"
        atomic_write_json(probe_path, {"status": "created"})
        created = json.loads(probe_path.read_text(encoding="utf-8"))
        if created != {"status": "created"}:
            raise StorageError("private storage probe readback failed")
        atomic_write_json(probe_path, {"status": "replaced"})
        replaced = json.loads(probe_path.read_text(encoding="utf-8"))
        if replaced != {"status": "replaced"}:
            raise StorageError("private storage probe replace failed")
        probe_path.unlink()


def read_model[ModelT: BaseModel](path: Path, model: type[ModelT]) -> ModelT:
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except FileNotFoundError as exc:
        raise MissingStateError(f"missing state file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise CorruptedStateError(f"corrupted JSON in {path}: {exc.msg}") from exc
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise CorruptedStateError(f"invalid {model.__name__} in {path}: {exc}") from exc


def read_session_state(path: Path) -> SessionState:
    from prd_flow.contracts import SCHEMA_VERSION

    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except FileNotFoundError as exc:
        raise MissingStateError(f"missing state file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise CorruptedStateError(f"corrupted JSON in {path}: {exc.msg}") from exc
    if data.get("schema_version") != SCHEMA_VERSION:
        raise UnsupportedStateSchemaError("unsupported state schema version")
    try:
        return SessionState.model_validate(data)
    except ValidationError as exc:
        raise CorruptedStateError(f"invalid SessionState in {path}: {exc}") from exc


def append_jsonl(path: Path, payload: BaseModel | dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    line = json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("ab") as handle:
        handle.write(line.encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
