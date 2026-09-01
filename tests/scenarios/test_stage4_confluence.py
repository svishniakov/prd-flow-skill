from __future__ import annotations

from pathlib import Path

import pytest

from prd_flow.contracts import PublicationOperation, PublicationTarget
from prd_flow.publication import (
    ConfluencePrdPage,
    PublicationResponse,
    build_publication_request,
    import_confluence_prd_once,
    record_publication_success,
)


@pytest.mark.ac("AC-ENTRY-02")
def test_confluence_prd_is_imported_once_then_local_markdown_is_source_of_truth(tmp_path) -> None:
    private_root = tmp_path / "private"
    first = import_confluence_prd_once(
        private_root,
        prd_id="prd-1",
        page=ConfluencePrdPage(
            source_ref="page-1",
            title="Remote PRD",
            markdown="# Remote PRD\r\nVersion 1\n",
            remote_version="1",
        ),
    )
    Path(first.local_path).write_text("# Local edit\n", encoding="utf-8")

    second = import_confluence_prd_once(
        private_root,
        prd_id="prd-1",
        page=ConfluencePrdPage(
            source_ref="page-1",
            title="Remote PRD",
            markdown="# Remote PRD\nVersion 2\n",
            remote_version="2",
        ),
        existing_document_ref=first.document_ref,
    )

    assert first.imported is True
    assert second.imported is False
    assert Path(second.local_path).read_text(encoding="utf-8") == "# Local edit\n"


@pytest.mark.ac("AC-FLOW-09")
def test_confluence_create_and_update_contracts_are_local_only(tmp_path) -> None:
    create_target = PublicationTarget(
        opaque_ref="target-create",
        operation=PublicationOperation.CREATE,
        space="TEST",
        parent="parent-1",
        title="PRD title",
    )
    update_target = PublicationTarget(
        opaque_ref="target-update",
        operation=PublicationOperation.UPDATE,
        page="page-1",
    )

    create_request = build_publication_request(create_target, "# PRD\n")
    update_request = build_publication_request(update_target, "# PRD\n")
    result = record_publication_success(
        tmp_path / "private",
        target=update_target,
        response=PublicationResponse(url="https://confluence.example/pages/1", version="8"),
    )

    assert create_request.space == "TEST"
    assert create_request.parent == "parent-1"
    assert create_request.title == "PRD title"
    assert update_request.page == "page-1"
    assert update_request.remote_version_condition is None
    assert update_request.retry is False
    assert result.actual_version == "8"
