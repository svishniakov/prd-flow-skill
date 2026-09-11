from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from prd_flow.canonical_sources import (
    AtlassianPageResponse,
    DictAtlassianAdapter,
    SetupPayload,
    SourceSyncStatus,
    SyncMode,
    build_initial_config,
    canonical_readiness,
    load_app_config,
    read_snapshot,
    save_initial_config,
    sync_canonical_sources,
)
from prd_flow.contracts import CanonicalSourceConfig, SourceName


def _configured_payload() -> SetupPayload:
    return SetupPayload(
        source_urls={
            SourceName.PRD_TEMPLATE: "https://corp.local/template",
            SourceName.PRODUCT_AREAS: "https://corp.local/product-areas",
            SourceName.METRIC_TREE: "https://corp.local/metric-tree",
        }
    )


def _page(name: SourceName, version: str) -> dict[str, str]:
    return {"version": version, "markdown": f"# {name.value}\n\nВерсия {version}\n"}


@pytest.mark.ac("AC-SRC-01")
def test_setup_stores_three_sources_and_two_skippable_mcp_connections() -> None:
    config = build_initial_config(
        SetupPayload(
            source_urls={SourceName.PRD_TEMPLATE: "https://corp.local/template"},
            skipped_sources={SourceName.PRODUCT_AREAS, SourceName.METRIC_TREE},
            atlassian_skipped=True,
            sequential_thinking_skipped=True,
        )
    )

    assert set(config.sources) == set(SourceName)
    assert config.sources[SourceName.PRD_TEMPLATE].url == "https://corp.local/template"
    assert config.sources[SourceName.PRODUCT_AREAS].skipped is True
    assert config.sources[SourceName.METRIC_TREE].skipped is True
    assert config.mcp_connections["atlassian"].skipped is True
    assert config.mcp_connections["sequential_thinking"].skipped is True


@pytest.mark.ac("AC-SRC-03")
def test_normal_sync_updates_changed_versions_and_reports_changed_sources(tmp_path) -> None:
    private_root = tmp_path / "private"
    config = build_initial_config(_configured_payload())
    adapter = DictAtlassianAdapter(
        versions={name: {"version": "1"} for name in SourceName},
        pages={name: _page(name, "1") for name in SourceName},
    )

    updated_config, summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=adapter,
    )

    assert set(summary.changed_sources) == set(SourceName)
    assert summary.document_review_started is False
    assert summary.readiness.all_sources_available is True
    assert all(result.status is SourceSyncStatus.UPDATED for result in summary.results.values())
    assert read_snapshot(
        private_root,
        updated_config.sources[SourceName.PRD_TEMPLATE].snapshot_id or "",
    ).startswith("# prd_template")


@pytest.mark.ac("AC-SRC-03")
def test_normal_sync_reuses_snapshot_when_version_is_unchanged(tmp_path) -> None:
    private_root = tmp_path / "private"
    config = build_initial_config(_configured_payload())
    first_adapter = DictAtlassianAdapter(
        versions={name: {"version": "1"} for name in SourceName},
        pages={name: _page(name, "1") for name in SourceName},
    )
    config, _ = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=first_adapter,
    )
    second_adapter = DictAtlassianAdapter(versions={name: {"version": "1"} for name in SourceName})

    _, summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=second_adapter,
    )

    assert summary.changed_sources == []
    assert all(result.status is SourceSyncStatus.UNCHANGED for result in summary.results.values())
    assert second_adapter.read_calls == []


@pytest.mark.ac("AC-SRC-04")
@pytest.mark.ac("AC-ENTRY-04")
def test_force_sync_skips_version_check_and_does_not_start_document_review(tmp_path) -> None:
    private_root = tmp_path / "private"
    config = build_initial_config(_configured_payload())
    adapter = DictAtlassianAdapter(pages={name: _page(name, "2") for name in SourceName})

    _, summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=adapter,
        mode=SyncMode.FORCE,
    )

    assert adapter.version_calls == []
    assert set(adapter.read_calls) == set(SourceName)
    assert summary.mode is SyncMode.FORCE
    assert summary.document_review_started is False


@pytest.mark.ac("AC-SRC-05")
def test_partial_source_error_keeps_last_snapshot_and_updates_other_sources(tmp_path) -> None:
    private_root = tmp_path / "private"
    config = build_initial_config(_configured_payload())
    config, _ = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=DictAtlassianAdapter(
            versions={name: {"version": "1"} for name in SourceName},
            pages={name: _page(name, "1") for name in SourceName},
        ),
    )
    previous_product_snapshot = config.sources[SourceName.PRODUCT_AREAS].snapshot_id

    class PartialFailAdapter(DictAtlassianAdapter):
        def read_page_markdown(self, source: CanonicalSourceConfig) -> AtlassianPageResponse:
            if source.name is SourceName.PRODUCT_AREAS:
                raise ValueError("missing markdown")
            return super().read_page_markdown(source)

    _, summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=PartialFailAdapter(
            versions={name: {"version": "2"} for name in SourceName},
            pages={
                SourceName.PRD_TEMPLATE: _page(SourceName.PRD_TEMPLATE, "2"),
                SourceName.METRIC_TREE: _page(SourceName.METRIC_TREE, "2"),
            },
        ),
    )

    product_result = summary.results[SourceName.PRODUCT_AREAS]
    assert product_result.status is SourceSyncStatus.FAILED
    assert product_result.snapshot_id == previous_product_snapshot
    assert summary.results[SourceName.PRD_TEMPLATE].status is SourceSyncStatus.UPDATED
    assert summary.results[SourceName.METRIC_TREE].status is SourceSyncStatus.UPDATED


@pytest.mark.ac("AC-SRC-06")
def test_unavailable_atlassian_uses_existing_snapshots_with_visible_sync_time(tmp_path) -> None:
    private_root = tmp_path / "private"
    config = build_initial_config(_configured_payload())
    config, _ = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=DictAtlassianAdapter(
            versions={name: {"version": "1"} for name in SourceName},
            pages={name: _page(name, "1") for name in SourceName},
        ),
    )
    config.mcp_connections["atlassian"].available = False

    _, summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=None,
    )

    assert all(result.status is SourceSyncStatus.UNAVAILABLE for result in summary.results.values())
    assert all(result.last_successful_sync is not None for result in summary.results.values())
    assert summary.readiness.all_sources_available is True


@pytest.mark.ac("AC-SRC-07")
def test_missing_product_area_or_metric_returns_not_ready(tmp_path) -> None:
    private_root = tmp_path / "private"
    config = build_initial_config(
        SetupPayload(
            skipped_sources={SourceName.PRODUCT_AREAS, SourceName.METRIC_TREE},
            atlassian_skipped=True,
        )
    )

    updated_config, summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=None,
    )

    assert summary.readiness.prd_template_available is True
    assert summary.readiness.product_areas_available is False
    assert summary.readiness.metric_tree_available is False
    assert canonical_readiness(updated_config).all_sources_available is False


@pytest.mark.ac("AC-SRC-08")
def test_builtin_template_is_used_when_external_template_is_skipped(tmp_path) -> None:
    private_root = tmp_path / "private"
    config = build_initial_config(
        SetupPayload(
            skipped_sources={
                SourceName.PRD_TEMPLATE,
                SourceName.PRODUCT_AREAS,
                SourceName.METRIC_TREE,
            }
        )
    )

    updated_config, summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=None,
    )

    result = summary.results[SourceName.PRD_TEMPLATE]
    assert result.status is SourceSyncStatus.BUILTIN
    assert result.remote_version == "builtin-prd-template-v2"
    assert "Критерии приёмки" in read_snapshot(private_root, result.snapshot_id or "")
    assert updated_config.sources[SourceName.PRD_TEMPLATE].snapshot_id == result.snapshot_id


@pytest.mark.ac("AC-SRC-08")
def test_external_template_uses_builtin_when_unavailable_and_no_snapshot(tmp_path) -> None:
    private_root = tmp_path / "private"
    config = build_initial_config(_configured_payload())

    updated_config, summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=None,
    )

    result = summary.results[SourceName.PRD_TEMPLATE]
    assert result.status is SourceSyncStatus.BUILTIN
    assert result.remote_version == "builtin-prd-template-v2"
    assert updated_config.sources[SourceName.PRD_TEMPLATE].url == "https://corp.local/template"
    assert updated_config.sources[SourceName.PRD_TEMPLATE].snapshot_id == result.snapshot_id
    assert "Критерии приёмки" in read_snapshot(private_root, result.snapshot_id or "")
    assert summary.results[SourceName.PRODUCT_AREAS].status is SourceSyncStatus.UNAVAILABLE
    assert summary.results[SourceName.METRIC_TREE].status is SourceSyncStatus.UNAVAILABLE


@pytest.mark.ac("AC-SRC-08")
def test_normal_sync_replaces_builtin_template_with_external_snapshot(tmp_path) -> None:
    private_root = tmp_path / "private"
    config = build_initial_config(_configured_payload())

    built_in_config, first_summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=None,
    )

    external_adapter = DictAtlassianAdapter(
        versions={name: {"version": "2"} for name in SourceName},
        pages={name: _page(name, "2") for name in SourceName},
    )
    updated_config, second_summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=built_in_config,
        adapter=external_adapter,
    )

    result = second_summary.results[SourceName.PRD_TEMPLATE]
    assert first_summary.results[SourceName.PRD_TEMPLATE].status is SourceSyncStatus.BUILTIN
    assert result.status is SourceSyncStatus.UPDATED
    assert result.remote_version == "2"
    assert SourceName.PRD_TEMPLATE in second_summary.changed_sources
    assert updated_config.sources[SourceName.PRD_TEMPLATE].url == "https://corp.local/template"
    assert updated_config.sources[SourceName.PRD_TEMPLATE].remote_version == "2"
    assert updated_config.sources[SourceName.PRD_TEMPLATE].snapshot_id == result.snapshot_id


@pytest.mark.ac("AC-SRC-02")
def test_config_and_snapshots_are_saved_outside_git_worktree(tmp_path) -> None:
    repo = tmp_path / "repo"
    private_root = tmp_path / "private"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)

    config = save_initial_config(private_root, _configured_payload())
    sync_canonical_sources(
        private_root=private_root,
        skill_root=Path.cwd(),
        config=config,
        adapter=DictAtlassianAdapter(
            versions={name: {"version": "1"} for name in SourceName},
            pages={name: _page(name, "1") for name in SourceName},
        ),
    )

    assert load_app_config(private_root).sources[SourceName.METRIC_TREE].snapshot_id
    status = subprocess.run(
        ["git", "status", "--short"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    assert status.stdout == ""
