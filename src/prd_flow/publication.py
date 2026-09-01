from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from pydantic import Field

from prd_flow.contracts import (
    PrdStatus,
    PublicationApproval,
    PublicationOperation,
    PublicationTarget,
    SessionState,
    StrictModel,
)
from prd_flow.paths import ensure_private_dir
from prd_flow.redaction import canonicalize_prd_text, hash_prd_text
from prd_flow.state_machine import current_chief_architect_basis
from prd_flow.storage import atomic_write_json, atomic_write_text


class PublicationBlocked(RuntimeError):
    pass


class PublicationRequest(StrictModel):
    operation: PublicationOperation
    body_markdown: str
    space: str | None = None
    parent: str | None = None
    title: str | None = None
    page: str | None = None
    retry: bool = False
    remote_version_condition: str | None = None


class PublicationResponse(StrictModel):
    url: str
    version: str


class PublicationTargetResult(StrictModel):
    target_ref: str
    operation: PublicationOperation
    actual_url: str
    actual_version: str
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ConfluencePrdPage(StrictModel):
    source_ref: str
    title: str
    markdown: str
    remote_version: str


class LocalPrdImport(StrictModel):
    document_ref: str
    local_path: str
    document_hash: str
    remote_version: str
    imported: bool


def validate_publication_allowed(
    state: SessionState,
    *,
    local_prd_text: str,
    operation: PublicationOperation,
    target_ref: str,
) -> PublicationApproval:
    if state.prd_status is not PrdStatus.APPROVED:
        raise PublicationBlocked("publication requires approved PRD")
    approval = state.publication_approval
    if approval is None:
        raise PublicationBlocked("publication requires separate confirmation")
    if approval.consumed:
        raise PublicationBlocked("publication confirmation was already consumed")
    if approval.basis != current_chief_architect_basis(state):
        raise PublicationBlocked("publication confirmation basis is stale")
    if approval.local_prd_hash != hash_prd_text(local_prd_text):
        raise PublicationBlocked("publication confirmation local PRD hash does not match")
    if approval.operation is not operation:
        raise PublicationBlocked("publication confirmation operation does not match")
    if approval.target_ref != target_ref:
        raise PublicationBlocked("publication confirmation target does not match")
    return approval


def build_publication_request(target: PublicationTarget, local_prd_text: str) -> PublicationRequest:
    body = canonicalize_prd_text(local_prd_text)
    if target.operation is PublicationOperation.CREATE:
        return PublicationRequest(
            operation=PublicationOperation.CREATE,
            space=target.space,
            parent=target.parent,
            title=target.title,
            body_markdown=body,
        )
    return PublicationRequest(
        operation=PublicationOperation.UPDATE,
        page=target.page,
        body_markdown=body,
    )


def consume_publication_approval(state: SessionState) -> SessionState:
    if state.publication_approval is None:
        raise PublicationBlocked("publication approval is missing")
    approval = state.publication_approval.model_copy(update={"consumed": True})
    return state.model_copy(update={"publication_approval": approval}, deep=True)


def publication_results_path(private_root: Path) -> Path:
    return ensure_private_dir(private_root) / "publication-target-results.json"


def record_publication_success(
    private_root: Path,
    *,
    target: PublicationTarget,
    response: PublicationResponse,
) -> PublicationTargetResult:
    result = PublicationTargetResult(
        target_ref=target.opaque_ref,
        operation=target.operation,
        actual_url=response.url,
        actual_version=response.version,
    )
    path = publication_results_path(private_root)
    payload: dict[str, dict] = {}
    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
    payload[target.opaque_ref] = result.model_dump(mode="json")
    atomic_write_json(path, payload)
    return result


def import_confluence_prd_once(
    private_root: Path,
    *,
    prd_id: str,
    page: ConfluencePrdPage,
    existing_document_ref: str | None = None,
) -> LocalPrdImport:
    if existing_document_ref:
        path = Path(existing_document_ref)
        text = path.read_text(encoding="utf-8")
        return LocalPrdImport(
            document_ref=str(path),
            local_path=str(path),
            document_hash=hash_prd_text(text),
            remote_version=page.remote_version,
            imported=False,
        )
    session_dir = ensure_private_dir(private_root) / "sessions" / prd_id
    path = session_dir / "prd.md"
    text = canonicalize_prd_text(page.markdown)
    atomic_write_text(path, text)
    return LocalPrdImport(
        document_ref=str(path),
        local_path=str(path),
        document_hash=hash_prd_text(text),
        remote_version=page.remote_version,
        imported=True,
    )
