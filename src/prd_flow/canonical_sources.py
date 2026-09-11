from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from pydantic import Field, computed_field, model_validator

from prd_flow.contracts import (
    AppConfig,
    CanonicalSourceBinding,
    CanonicalSourceConfig,
    McpConnectionConfig,
    SessionState,
    SourceAvailability,
    SourceName,
    StrictModel,
)
from prd_flow.paths import ensure_private_dir
from prd_flow.redaction import canonicalize_prd_text, hash_prd_text
from prd_flow.storage import CorruptedStateError, atomic_write_json, atomic_write_text, read_model

BUILTIN_TEMPLATE_VERSION = "builtin-prd-template-v2"


class SyncMode(StrEnum):
    NORMAL = "normal"
    FORCE = "force"


class SourceSyncStatus(StrEnum):
    SKIPPED = "skipped"
    BUILTIN = "built-in"
    UNCHANGED = "unchanged"
    UPDATED = "updated"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


class SetupPayload(StrictModel):
    source_urls: dict[SourceName, str | None] = Field(default_factory=dict)
    skipped_sources: set[SourceName] = Field(default_factory=set)
    atlassian_skipped: bool = False
    sequential_thinking_skipped: bool = False


class AtlassianVersionResponse(StrictModel):
    available: bool = True
    version: str | None = None
    error: str | None = None

    @model_validator(mode="after")
    def available_response_has_version(self) -> AtlassianVersionResponse:
        if self.available and not (self.version or "").strip():
            raise ValueError("available version response must include version")
        return self


class AtlassianPageResponse(StrictModel):
    available: bool = True
    version: str | None = None
    markdown: str | None = None
    error: str | None = None

    @model_validator(mode="after")
    def available_response_has_complete_page(self) -> AtlassianPageResponse:
        if self.available and (not (self.version or "").strip() or self.markdown is None):
            raise ValueError("available page response must include version and markdown")
        return self


class SequentialThinkingStatus(StrictModel):
    skipped: bool = False
    available: bool = False
    checked_at: datetime | None = None
    message: str | None = None


class SourceSyncResult(StrictModel):
    name: SourceName
    status: SourceSyncStatus
    changed: bool = False
    snapshot_id: str | None = None
    remote_version: str | None = None
    last_successful_sync: datetime | None = None
    error: str | None = None


class CanonicalReadiness(StrictModel):
    prd_template_available: bool
    product_areas_available: bool
    metric_tree_available: bool

    @computed_field
    @property
    def all_sources_available(self) -> bool:
        return (
            self.prd_template_available
            and self.product_areas_available
            and self.metric_tree_available
        )


class CanonicalSyncSummary(StrictModel):
    mode: SyncMode
    results: dict[SourceName, SourceSyncResult]
    changed_sources: list[SourceName]
    readiness: CanonicalReadiness
    document_review_started: bool = False


class AtlassianCanonicalAdapter(Protocol):
    def get_page_version(self, source: CanonicalSourceConfig) -> AtlassianVersionResponse: ...

    def read_page_markdown(self, source: CanonicalSourceConfig) -> AtlassianPageResponse: ...


class DictAtlassianAdapter:
    def __init__(
        self,
        *,
        versions: Mapping[SourceName | str, AtlassianVersionResponse | Mapping] | None = None,
        pages: Mapping[SourceName | str, AtlassianPageResponse | Mapping] | None = None,
    ) -> None:
        self.versions = {
            SourceName(name): _version_response(response)
            for name, response in (versions or {}).items()
        }
        self.pages = {
            SourceName(name): _page_response(response) for name, response in (pages or {}).items()
        }
        self.version_calls: list[SourceName] = []
        self.read_calls: list[SourceName] = []

    def get_page_version(self, source: CanonicalSourceConfig) -> AtlassianVersionResponse:
        self.version_calls.append(source.name)
        return self.versions.get(
            source.name,
            AtlassianVersionResponse(available=False, error="version response missing"),
        )

    def read_page_markdown(self, source: CanonicalSourceConfig) -> AtlassianPageResponse:
        self.read_calls.append(source.name)
        return self.pages.get(
            source.name,
            AtlassianPageResponse(available=False, error="page response missing"),
        )


def _version_response(response: AtlassianVersionResponse | Mapping) -> AtlassianVersionResponse:
    if isinstance(response, AtlassianVersionResponse):
        return response
    return AtlassianVersionResponse.model_validate(response)


def _page_response(response: AtlassianPageResponse | Mapping) -> AtlassianPageResponse:
    if isinstance(response, AtlassianPageResponse):
        return response
    return AtlassianPageResponse.model_validate(response)


def build_initial_config(payload: SetupPayload) -> AppConfig:
    sources: dict[SourceName, CanonicalSourceConfig] = {}
    for name in SourceName:
        url = payload.source_urls.get(name)
        skipped = name in payload.skipped_sources or not url
        sources[name] = CanonicalSourceConfig(
            name=name,
            url=None if skipped else url,
            skipped=skipped,
            availability=SourceAvailability.SKIPPED if skipped else SourceAvailability.CONFIGURED,
        )

    return AppConfig(
        sources=sources,
        mcp_connections={
            "atlassian": McpConnectionConfig(
                name="atlassian",
                skipped=payload.atlassian_skipped,
                available=not payload.atlassian_skipped,
            ),
            "sequential_thinking": McpConnectionConfig(
                name="sequential_thinking",
                skipped=payload.sequential_thinking_skipped,
                available=not payload.sequential_thinking_skipped,
            ),
        },
    )


def config_path(private_root: Path) -> Path:
    return ensure_private_dir(private_root) / "config.json"


def snapshots_root(private_root: Path) -> Path:
    return ensure_private_dir(private_root) / "snapshots"


def save_app_config(private_root: Path, config: AppConfig) -> None:
    atomic_write_json(config_path(private_root), config)


def load_app_config(private_root: Path) -> AppConfig:
    return read_model(config_path(private_root), AppConfig)


def save_initial_config(private_root: Path, payload: SetupPayload) -> AppConfig:
    config = build_initial_config(payload)
    if config_path(private_root).exists():
        try:
            previous = load_app_config(private_root)
        except (CorruptedStateError, UnicodeError):
            previous = None
        if previous is not None:
            for name, source in config.sources.items():
                old = previous.sources[name]
                if source.url == old.url and source.skipped == old.skipped:
                    config.sources[name] = old
            config.publication_targets = previous.publication_targets
    save_app_config(private_root, config)
    return config


def snapshot_path(private_root: Path, snapshot_id: str) -> Path:
    return snapshots_root(private_root) / f"{snapshot_id}.md"


def read_snapshot(private_root: Path, snapshot_id: str) -> str:
    return snapshot_path(private_root, snapshot_id).read_text(encoding="utf-8")


def builtin_template_path(skill_root: Path) -> Path:
    return skill_root / "assets" / "prd-template.md"


def load_builtin_template(skill_root: Path) -> str:
    return canonicalize_prd_text(builtin_template_path(skill_root).read_text(encoding="utf-8"))


def sync_canonical_sources(
    *,
    private_root: Path,
    skill_root: Path,
    config: AppConfig,
    adapter: AtlassianCanonicalAdapter | None,
    mode: SyncMode = SyncMode.NORMAL,
) -> tuple[AppConfig, CanonicalSyncSummary]:
    updated_config = config.model_copy(deep=True)
    results: dict[SourceName, SourceSyncResult] = {}

    for name in SourceName:
        source = updated_config.sources[name]
        if source.skipped or not source.url:
            results[name] = _sync_skipped_or_builtin(private_root, skill_root, source)
            updated_config.sources[name] = _apply_result_to_source(source, results[name])
            continue

        if adapter is None or _atlassian_is_skipped(updated_config):
            results[name] = _limited_mode_result(private_root, skill_root, source)
            updated_config.sources[name] = _apply_result_to_source(source, results[name])
            continue

        results[name] = _sync_configured_source(private_root, skill_root, source, adapter, mode)
        updated_config.sources[name] = _apply_result_to_source(source, results[name])

    save_app_config(private_root, updated_config)
    changed_sources = [name for name, result in results.items() if result.changed]
    summary = CanonicalSyncSummary(
        mode=mode,
        results=results,
        changed_sources=changed_sources,
        readiness=canonical_readiness(updated_config),
        document_review_started=False,
    )
    return updated_config, summary


def canonical_readiness(config: AppConfig) -> CanonicalReadiness:
    template = config.sources[SourceName.PRD_TEMPLATE]
    product_areas = config.sources[SourceName.PRODUCT_AREAS]
    metric_tree = config.sources[SourceName.METRIC_TREE]
    return CanonicalReadiness(
        prd_template_available=bool(template.snapshot_id),
        product_areas_available=bool(product_areas.snapshot_id),
        metric_tree_available=bool(metric_tree.snapshot_id),
    )


def _atlassian_is_skipped(config: AppConfig) -> bool:
    connection = config.mcp_connections["atlassian"]
    return connection.skipped or not connection.available


def _sync_skipped_or_builtin(
    private_root: Path,
    skill_root: Path,
    source: CanonicalSourceConfig,
) -> SourceSyncResult:
    if source.name is not SourceName.PRD_TEMPLATE:
        return SourceSyncResult(name=source.name, status=SourceSyncStatus.SKIPPED)

    text = load_builtin_template(skill_root)
    snapshot_id = _snapshot_id(source.name, BUILTIN_TEMPLATE_VERSION, text)
    path = snapshot_path(private_root, snapshot_id)
    if source.snapshot_id != snapshot_id or not _has_usable_snapshot(private_root, source):
        atomic_write_text(path, text)

    changed = (
        not _has_usable_snapshot(private_root, source)
        or source.snapshot_id != snapshot_id
        or source.remote_version != BUILTIN_TEMPLATE_VERSION
    )
    return SourceSyncResult(
        name=source.name,
        status=SourceSyncStatus.BUILTIN,
        changed=changed,
        snapshot_id=snapshot_id,
        remote_version=BUILTIN_TEMPLATE_VERSION,
        last_successful_sync=datetime.now(UTC),
    )


def _limited_mode_result(
    private_root: Path,
    skill_root: Path,
    source: CanonicalSourceConfig,
) -> SourceSyncResult:
    if source.name is SourceName.PRD_TEMPLATE and not _has_usable_snapshot(private_root, source):
        return _sync_skipped_or_builtin(private_root, skill_root, source)
    if _has_usable_snapshot(private_root, source):
        return SourceSyncResult(
            name=source.name,
            status=SourceSyncStatus.UNAVAILABLE,
            snapshot_id=source.snapshot_id,
            remote_version=source.remote_version,
            last_successful_sync=source.last_successful_sync,
            error="Atlassian is unavailable; using last successful snapshot",
        )
    return SourceSyncResult(
        name=source.name,
        status=SourceSyncStatus.UNAVAILABLE,
        error="Atlassian is unavailable and no local snapshot exists",
    )


def _sync_configured_source(
    private_root: Path,
    skill_root: Path,
    source: CanonicalSourceConfig,
    adapter: AtlassianCanonicalAdapter,
    mode: SyncMode,
) -> SourceSyncResult:
    if mode is SyncMode.NORMAL:
        try:
            version = adapter.get_page_version(source)
        except ValueError as exc:
            return _failed_result(source, f"invalid version response: {exc}")
        if not version.available:
            return _limited_mode_result(private_root, skill_root, source)
        if (
            version.version == source.remote_version
            and source.snapshot_id
            and _has_usable_snapshot(private_root, source)
        ):
            return SourceSyncResult(
                name=source.name,
                status=SourceSyncStatus.UNCHANGED,
                snapshot_id=source.snapshot_id,
                remote_version=source.remote_version,
                last_successful_sync=source.last_successful_sync,
            )

    try:
        page = adapter.read_page_markdown(source)
    except ValueError as exc:
        return _failed_result(source, f"invalid page response: {exc}")
    if not page.available:
        return _limited_mode_result(private_root, skill_root, source)

    return _replace_snapshot(private_root, source, page)


def _replace_snapshot(
    private_root: Path,
    source: CanonicalSourceConfig,
    page: AtlassianPageResponse,
) -> SourceSyncResult:
    assert page.version is not None
    assert page.markdown is not None
    text = canonicalize_prd_text(page.markdown)
    snapshot_id = _snapshot_id(source.name, page.version, text)
    atomic_write_text(snapshot_path(private_root, snapshot_id), text)
    changed = snapshot_id != source.snapshot_id or page.version != source.remote_version
    return SourceSyncResult(
        name=source.name,
        status=SourceSyncStatus.UPDATED,
        changed=changed,
        snapshot_id=snapshot_id,
        remote_version=page.version,
        last_successful_sync=datetime.now(UTC),
    )


def _failed_result(source: CanonicalSourceConfig, error: str) -> SourceSyncResult:
    return SourceSyncResult(
        name=source.name,
        status=SourceSyncStatus.FAILED,
        snapshot_id=source.snapshot_id,
        remote_version=source.remote_version,
        last_successful_sync=source.last_successful_sync,
        error=error,
    )


def _has_usable_snapshot(private_root: Path, source: CanonicalSourceConfig) -> bool:
    if not source.snapshot_id or not source.remote_version:
        return False
    try:
        text = read_snapshot(private_root, source.snapshot_id)
    except (OSError, UnicodeError):
        return False
    return _snapshot_id(source.name, source.remote_version, text) == source.snapshot_id


def _apply_result_to_source(
    source: CanonicalSourceConfig,
    result: SourceSyncResult,
) -> CanonicalSourceConfig:
    if result.status in {
        SourceSyncStatus.BUILTIN,
        SourceSyncStatus.UNCHANGED,
        SourceSyncStatus.UPDATED,
        SourceSyncStatus.UNAVAILABLE,
    }:
        availability = (
            SourceAvailability.UNAVAILABLE
            if result.status is SourceSyncStatus.UNAVAILABLE
            else SourceAvailability.AVAILABLE
        )
        return source.model_copy(
            update={
                "remote_version": result.remote_version,
                "snapshot_id": result.snapshot_id,
                "last_successful_sync": result.last_successful_sync,
                "availability": availability,
            }
        )
    return source


def _snapshot_id(name: SourceName, version: str, text: str) -> str:
    content_hash = hash_prd_text(f"{version}\n{text}").removeprefix("sha256:")
    return f"{name.value}-{content_hash[:16]}"


class CanonicalSyncPayload(StrictModel):
    versions: dict[SourceName, AtlassianVersionResponse] = Field(default_factory=dict)
    pages: dict[SourceName, AtlassianPageResponse] = Field(default_factory=dict)


def validate_targeted_payload(
    private_root: Path,
    config: AppConfig,
    payload: CanonicalSyncPayload,
    mode: SyncMode,
) -> None:
    if _atlassian_is_skipped(config):
        return
    for name, source in config.sources.items():
        if source.skipped or not source.url:
            continue
        if mode is SyncMode.NORMAL:
            version = payload.versions.get(name)
            page = payload.pages.get(name)
            if (
                version is not None
                and page is not None
                and version.available
                and page.available
                and version.version != page.version
            ):
                raise ValueError("page version contradicts the version response")
            if version is None and name in payload.pages:
                page = payload.pages[name]
                version = AtlassianVersionResponse(available=page.available, version=page.version)
            if version is None:
                raise ValueError("configured source requires an explicit version response")
            if not version.available:
                continue
            if version.version == source.remote_version and _has_usable_snapshot(
                private_root, source
            ):
                continue
        if name not in payload.pages:
            raise ValueError("configured source requires an explicit page response")


def current_source_binding(source: CanonicalSourceConfig) -> CanonicalSourceBinding:
    if source.skipped and source.name is not SourceName.PRD_TEMPLATE:
        outcome = "skipped"
    elif source.availability is SourceAvailability.UNAVAILABLE:
        outcome = "unavailable"
    elif (
        source.name is SourceName.PRD_TEMPLATE and source.remote_version == BUILTIN_TEMPLATE_VERSION
    ):
        outcome = "built-in"
    elif source.snapshot_id:
        outcome = "snapshot"
    else:
        outcome = "unavailable"
    return CanonicalSourceBinding(
        configured_url=source.url,
        outcome=outcome,
        snapshot_id=source.snapshot_id,
        remote_version=source.remote_version,
        reason="Atlassian is unavailable" if outcome == "unavailable" else None,
    )


def source_basis(bindings: dict[SourceName, CanonicalSourceBinding]) -> dict:
    return {
        name.value: {
            "configured_url": binding.configured_url,
            "snapshot_id": binding.snapshot_id,
            "remote_version": binding.remote_version,
            "content_outcome": "snapshot" if binding.snapshot_id else binding.outcome,
        }
        for name, binding in bindings.items()
    }


def canonical_sources_status(
    private_root: Path,
    state: SessionState,
    config: AppConfig | None,
) -> dict:
    sources = {}
    processed = config is not None
    expected_versions = {}
    for name in SourceName:
        source = config.sources[name] if config else None
        binding = state.canonical_source_bindings.get(name)
        current = (
            current_source_binding(source)
            if source
            and source.availability is not SourceAvailability.CONFIGURED
            and (source.snapshot_id or name is not SourceName.PRD_TEMPLATE)
            else None
        )
        stale = binding is not None and (current is None or binding != current)
        # Diagnostics do not change the identity of the source.
        if binding and current:
            stale = binding.model_dump(exclude={"reason"}) != current.model_dump(exclude={"reason"})
        selected = binding or current
        markdown = None
        reason = None
        if selected and selected.snapshot_id:
            try:
                markdown = read_snapshot(private_root, selected.snapshot_id)
                if _snapshot_id(name, selected.remote_version, markdown) != selected.snapshot_id:
                    raise ValueError("snapshot content does not match its identity")
            except (OSError, UnicodeError, ValueError):
                markdown = None
                reason = "The promised snapshot cannot be read; synchronize this source again."
                stale = binding is not None
        elif selected:
            reason = selected.reason or "Source was explicitly skipped."
        else:
            reason = (
                "Canonical source has not been synchronized yet."
                if source
                else "Canonical source configuration is missing."
            )
        valid = binding is not None and not stale
        if binding:
            if binding.snapshot_id:
                valid = valid and markdown is not None
                expected_versions[name] = binding.remote_version
            if binding.outcome == "built-in":
                valid = valid and name is SourceName.PRD_TEMPLATE
            if binding.outcome == "skipped":
                valid = (
                    valid
                    and name is not SourceName.PRD_TEMPLATE
                    and bool(source and source.skipped)
                )
        processed = processed and valid
        sources[name.value] = {
            "configured_url": source.url if source else None,
            "skipped": source.skipped if source else None,
            "current_identity": current.model_dump(mode="json") if current else None,
            "session_binding": binding.model_dump(mode="json") if binding else None,
            "markdown": markdown,
            "reason": reason or (selected.reason if selected else None),
            "stale": stale,
        }
    processed = bool(processed and expected_versions == state.source_versions)
    return {
        "configuration_status": "configured" if config else "missing",
        "sources_processed": processed,
        "next_action": state.next_action.value
        if processed
        else ("sync-canonical-sources" if config else "configure"),
        "sources": sources,
    }
