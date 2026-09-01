from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from prd_flow.contracts import (
    ChiefArchitectBasis,
    DocumentBasis,
    PrdStatus,
    ProcessStage,
    ProductBoundaryRegister,
    ProductReviewBasis,
    PublicationApproval,
    PublicationOperation,
    RevisionContext,
    RoleLaunchRecord,
    RoleName,
    SessionState,
)


def _document_basis() -> DocumentBasis:
    return DocumentBasis(
        document_revision=1,
        document_hash="sha256:" + "a" * 64,
        source_versions={
            "prd_template": "template-v1",
            "product_areas": "areas-v1",
            "metric_tree": "metrics-v1",
        },
    )


def _chief_basis() -> ChiefArchitectBasis:
    return ChiefArchitectBasis(
        product_review=ProductReviewBasis(document=_document_basis(), boundary_version=1)
    )


@pytest.mark.ac("AC-AGENT-01")
def test_role_launch_record_rejects_fork_context_true() -> None:
    with pytest.raises(ValidationError):
        RoleLaunchRecord.model_validate(
            {
                "role": "ai-slops-hunter",
                "requested_model": "gpt-5.6-luna",
                "requested_reasoning_effort": "medium",
                "requested_fork_context": True,
                "agent_id": "agent-1",
                "launch_status": "accepted",
                "launcher_response": {"agent_id": "agent-1"},
                "basis": _document_basis().model_dump(mode="json"),
                "created_at": datetime.now(UTC).isoformat(),
            }
        )


@pytest.mark.ac("AC-AGENT-02")
def test_role_launch_record_is_audit_record_not_runtime_proof() -> None:
    record = RoleLaunchRecord(
        role=RoleName.AI_SLOPS_HUNTER,
        requested_model="gpt-5.6-luna",
        requested_reasoning_effort="medium",
        requested_fork_context=False,
        agent_id="agent-1",
        launch_status="accepted",
        launcher_response={"agent_id": "agent-1", "nickname": "Language"},
        basis=_document_basis(),
        created_at=datetime.now(UTC),
    )

    assert "not proof" in record.note
    assert "actual model" in record.note


@pytest.mark.ac("AC-STATE-01")
def test_session_state_forbids_unknown_fields() -> None:
    payload = {
        "session_id": "session-1",
        "prd_id": "prd-1",
        "document_ref": "doc-ref",
        "boundary_register": {"original_request": "Need PRD"},
        "updated_at": datetime.now(UTC).isoformat(),
        "unknown": "rejected",
    }

    with pytest.raises(ValidationError):
        SessionState.model_validate(payload)


@pytest.mark.ac("AC-STATE-05")
def test_publication_approval_rejects_invalid_hash() -> None:
    with pytest.raises(ValidationError):
        PublicationApproval(
            basis=_chief_basis(),
            local_prd_hash="not-a-hash",
            operation=PublicationOperation.CREATE,
            target_ref="target-1",
            confirmed_at=datetime.now(UTC),
        )


@pytest.mark.ac("AC-FLOW-04")
def test_legacy_draft_status_and_removed_roles_are_rejected() -> None:
    with pytest.raises(ValueError):
        PrdStatus("draft")
    with pytest.raises(ValueError):
        RoleName("documenter")
    with pytest.raises(ValidationError):
        SessionState(
            session_id="session-1",
            prd_id="prd-1",
            document_ref="doc-ref",
            prd_status=PrdStatus.REVIEW,
            stage=ProcessStage.INTAKE,
            boundary_register=ProductBoundaryRegister(original_request="Need PRD"),
            updated_at=datetime.now(UTC),
        )


def test_revision_context_requires_clean_initial_and_linked_user_product() -> None:
    with pytest.raises(ValidationError):
        RevisionContext(origin="initial", kind="product")
    with pytest.raises(ValidationError):
        RevisionContext(origin="ai-slops", kind="product")

    valid = RevisionContext(
        origin="user",
        kind="product",
        decision_key="decision-1",
        answer_ids=["answer-1"],
    )
    assert valid.origin == "user"

    editorial = RevisionContext(
        origin="devils-advocate",
        kind="editorial",
        decision_key="decision-2",
        answer_ids=["answer-2"],
        applied_changes=["F1"],
    )
    assert editorial.origin == "devils-advocate"
