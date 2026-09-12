from __future__ import annotations

import argparse
import importlib.metadata
import json
import re
import sys
import tomllib
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import ValidationError

from .canonical_sources import (
    BUILTIN_TEMPLATE_VERSION,
    AtlassianVersionResponse,
    CanonicalSyncPayload,
    DictAtlassianAdapter,
    SetupPayload,
    SyncMode,
    canonical_sources_status,
    current_source_binding,
    load_app_config,
    load_builtin_template,
    read_snapshot,
    save_initial_config,
    sync_canonical_sources,
    validate_targeted_payload,
)
from .contracts import (
    SCHEMA_VERSION,
    AppConfig,
    ChangeClassification,
    CheckStatus,
    IntakeAnswerPayload,
    IntakeQuestionRecord,
    MetricDefinition,
    OpenQuestion,
    PublicationApproval,
    PublicationOperation,
    PublicationTarget,
    QuestionnaireItem,
    RevisionContext,
    RoleResult,
    SessionCreatePayload,
    SessionState,
    SourceName,
)
from .paths import (
    PathSafetyError,
    RuntimeEnvironmentError,
    check_runtime_environment,
    default_private_root,
    ensure_outside_git_repo,
    ensure_private_dir,
    skill_root_from_file,
)
from .publication import (
    PublicationResponse,
    consume_publication_approval,
    record_publication_success,
    validate_publication_allowed,
)
from .redaction import hash_prd_text
from .state_machine import (
    StateTransitionError,
    active_product_context,
    bind_canonical_sources,
    build_dry_run_generation_packet,
    confirm_publication,
    create_session_state,
    current_chief_architect_basis,
    determine_next_action,
    record_dry_run,
    record_role_result,
    record_sequential_result,
    record_template_check_result,
    register_intake_answer,
    register_intake_question,
    replace_active_scope_questionnaire_items,
    require_active_prd,
    save_prd_revision,
    select_scope,
)
from .storage import (
    CorruptedStateError,
    MissingStateError,
    StorageError,
    TemporaryWriteExhaustedError,
    UnsupportedStateSchemaError,
    append_jsonl,
    atomic_write_json,
    atomic_write_json_with_retry,
    commit_dry_run_candidate,
    prepare_dry_run_candidate,
    probe_private_storage,
    read_model,
    read_session_state,
    recover_dry_run_candidate,
)
from .template_checker import run_template_check, template_contract_hash


class EntryScenario(StrEnum):
    CREATE = "create"
    REVIEW_EXISTING = "review-existing"
    RESUME = "resume"
    SYNC_CANONICAL_SOURCES = "sync-canonical-sources"


JIRA_BROWSE_URL_RE = re.compile(
    r"^https://[^/\s]+\.atlassian\.net/browse/[A-Z][A-Z0-9]+-\d+$",
    re.IGNORECASE,
)
PRD_FLOW_NATIVE_MENTION_RE = re.compile(
    r"^\[\$prd-flow\]\((?:[^()\r\n]+/)?SKILL\.md\)",
    re.IGNORECASE,
)
CONFIGURE_FAILURE_MESSAGE = "configure failed"
PROJECT_DISTRIBUTION_NAME = "prd-flow-skill"
APPROVED_INTAKE_COMMANDS = {
    "session-create",
    "intake-status",
    "intake-question",
    "intake-answer",
    "scope-select",
    "prd-dry-run",
}

SAFE_ERROR_DETAILS: dict[str, dict[str, object]] = {
    "CANONICAL_SOURCES_REQUIRED": {
        "message": "Process all canonical sources before continuing intake.",
        "action": "sync-canonical-sources",
    },
    "CANONICAL_CONFIG_REQUIRED": {
        "message": "Canonical source configuration is missing.",
        "action": "configure",
    },
    "CANONICAL_CONFIG_CORRUPT": {
        "message": "Canonical source configuration cannot be read.",
        "action": "Restore a valid canonical source configuration.",
    },
    "CANONICAL_SYNC_PAYLOAD_INVALID": {
        "message": "Canonical sync requires valid explicit responses for every configured source.",
        "action": "Read intake-status and supply the required versions/pages, then retry.",
    },
    "CANONICAL_SYNC_STORAGE_FAILED": {
        "message": "Canonical source cache could not be saved.",
        "action": "Retry sync-canonical-sources after restoring storage access.",
    },
    "CANONICAL_BINDING_STORAGE_FAILED": {
        "message": "The cache was updated, but the selected session was not bound.",
        "action": "Retry sync-canonical-sources with the same --prd-id.",
    },
    "INTAKE_QUESTION_PAYLOAD_INVALID": {
        "message": "The intake question payload is invalid.",
        "action": (
            "Pass a flat question object via --file as documented in "
            "references/runtime-contract.md; do not wrap it in question."
        ),
    },
    "INTAKE_QUESTION_CONFLICT": {
        "message": "The intake question conflicts with the current intake state.",
        "action": "Read intake-status and use the current question and decision identifiers.",
    },
    "SESSION_CREATE_PAYLOAD_INVALID": {
        "message": "Session create payload is invalid.",
        "action": (
            "Rebuild the session JSON from references/runtime-contract.md "
            "and retry without asking the user again."
        ),
    },
    "SESSION_STORE_TEMPORARY_FAILURE": {
        "message": (
            "Private storage returned a temporary write failure until the retry "
            "budget was exhausted."
        ),
        "action": (
            "Keep the flow in bootstrap recovery; do not continue intake until the "
            "filesystem write succeeds."
        ),
    },
    "SESSION_STORE_UNAVAILABLE": {
        "message": "Private storage is not available for safe writes.",
        "action": (
            "Allow writes to private storage or choose an approved private root "
            "outside the repository."
        ),
    },
    "RUNTIME_PYTHON_UNSUPPORTED": {
        "message": "The active Python runtime is older than 3.12.",
        "action": "Stop and report an incompatible installation; do not change it in-session.",
    },
    "RUNTIME_ENV_UNAVAILABLE": {
        "message": "The prepared runtime cannot start.",
        "action": (
            "Use the installed skill interpreter from references/runtime-contract.md. "
            "If that interpreter cannot start, stop and report the installation defect; "
            "do not install or sync dependencies in-session."
        ),
    },
    "RUNTIME_VERSION_MISMATCH": {
        "message": "The loaded runtime version does not match the current skill contract.",
        "action": "Stop and report a skill version mismatch; do not update the skill in-session.",
    },
    "SESSION_STATE_MISSING": {
        "message": "No saved session state exists for this PRD.",
        "action": "Return to bootstrap recovery and create a schema v4 session before continuing.",
    },
    "SESSION_STATE_CORRUPT": {
        "message": "Saved session state is corrupt or invalid.",
        "action": "Start a new session and preserve the corrupt state for diagnostics.",
    },
    "SESSION_CREATE_CONFLICT": {
        "message": "A saved session with this PRD id has different bootstrap content.",
        "action": (
            "Continue the saved session or start with a new prd_id; do not overwrite automatically."
        ),
    },
    "STATE_SCHEMA_UNSUPPORTED": {
        "message": "Saved session state uses an unsupported schema version.",
        "action": "Start a new schema v4 session.",
    },
    "PRIVATE_ROOT_UNSAFE": {
        "message": "Private storage must be outside the repository.",
        "action": "Choose a private root outside the repository.",
    },
    "CONFIG_CORRUPT": {
        "message": "Private configuration is corrupted and must be recreated.",
        "action": "Recreate private configuration before continuing.",
    },
    "INTAKE_ANSWER_PAYLOAD_INVALID": {
        "message": "The intake answer payload is invalid.",
        "action": "Rebuild the payload from IntakeAnswerPayload and retry the same answer.",
    },
    "INTAKE_ANSWER_BOUNDARY_FIELD_INVALID": {
        "message": "The intake answer uses a boundary field that does not exist.",
        "action": (
            "Use an existing ProductBoundaryRegister field; for product-specific decisions, "
            "retry with confirmed_decisions or rules_and_branches."
        ),
    },
    "INTAKE_ANSWER_BOUNDARY_VALUE_INVALID": {
        "message": "The intake answer uses a boundary value with the wrong type.",
        "action": (
            "Use strings for audience, problem, expected_outcome, and primary_scenario; "
            "use arrays of strings for every other writable boundary field."
        ),
    },
    "INTAKE_ANSWER_SUPERSEDES_REQUIRED": {
        "message": "This answer replaces an active decision and must name supersedes_answer_id.",
        "action": (
            "Call intake-status, take the active answer_id for the target decision_key, "
            "and retry intake-answer with supersedes_answer_id."
        ),
    },
    "INTAKE_ANSWER_SUPERSEDES_INVALID": {
        "message": "supersedes_answer_id does not reference the active answer for this decision.",
        "action": (
            "Call intake-status again and retry with an active answer_id from the active scope "
            "and the same decision_key."
        ),
    },
    "INTAKE_ANSWER_STALE_QUESTION": {
        "message": "The intake answer targets a stale or different pending question.",
        "action": (
            "Call intake-status and answer only the current question, or retry "
            "as a valid supersede."
        ),
    },
    "INTAKE_ANSWER_CONFLICT": {
        "message": "The intake answer conflicts with the current intake state.",
        "action": "Call intake-status, rebuild the answer from current state, and retry once.",
    },
    "INTAKE_ANSWER_STORAGE_FAILED": {
        "message": "The intake answer was valid but could not be saved.",
        "action": (
            "Keep the current question/action pending and retry after private storage is writable."
        ),
    },
}


class StateSchemaError(RuntimeError):
    pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="prd_flow")
    subparsers = parser.add_subparsers(dest="command", required=True)

    pre_check = subparsers.add_parser("pre-check")
    pre_check.add_argument("--private-root")

    configure = subparsers.add_parser("configure")
    configure.add_argument("--private-root")

    sync = subparsers.add_parser("sync-canonical-sources")
    sync.add_argument("--private-root")
    sync.add_argument("--prd-id")
    sync.add_argument("--force", action="store_true")

    subparsers.add_parser("route-entry")

    session_create = subparsers.add_parser("session-create")
    session_create.add_argument("--private-root")

    session_status = subparsers.add_parser("session-status")
    session_status.add_argument("--private-root")
    session_status.add_argument("--prd-id", required=True)

    intake_status = subparsers.add_parser("intake-status")
    intake_status.add_argument("--private-root")
    intake_status.add_argument("--prd-id", required=True)

    intake_question = subparsers.add_parser("intake-question")
    intake_question.add_argument("--private-root")
    intake_question.add_argument("--prd-id", required=True)
    intake_question.add_argument("--file", required=True)

    intake_answer = subparsers.add_parser("intake-answer")
    intake_answer.add_argument("--private-root")
    intake_answer.add_argument("--prd-id", required=True)
    intake_answer.add_argument("--file", required=True)

    scope_select = subparsers.add_parser("scope-select")
    scope_select.add_argument("--private-root")
    scope_select.add_argument("--prd-id", required=True)
    scope_select.add_argument("--file", required=True)

    prd_dry_run = subparsers.add_parser("prd-dry-run")
    prd_dry_run.add_argument("--private-root")
    prd_dry_run.add_argument("--prd-id", required=True)
    prd_dry_run.add_argument("--file", required=True)

    check_template = subparsers.add_parser("check-template")
    check_template.add_argument("--private-root")
    check_template.add_argument("--prd-id", required=True)

    save_prd = subparsers.add_parser("save-prd")
    save_prd.add_argument("--private-root")
    save_prd.add_argument("--prd-id", required=True)
    save_prd.add_argument("--file", required=True)

    record_check = subparsers.add_parser("record-check")
    record_check.add_argument("--private-root")
    record_check.add_argument("--prd-id", required=True)
    record_check.add_argument("--file", required=True)

    next_action = subparsers.add_parser("next-action")
    next_action.add_argument("--private-root")
    next_action.add_argument("--prd-id", required=True)

    prepare_publication = subparsers.add_parser("prepare-publication")
    prepare_publication.add_argument("--private-root")
    prepare_publication.add_argument("--prd-id", required=True)
    prepare_publication.add_argument("--file", required=True)

    record_publication = subparsers.add_parser("record-publication")
    record_publication.add_argument("--private-root")
    record_publication.add_argument("--prd-id", required=True)
    record_publication.add_argument("--file", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "pre-check":
        _print_json(_pre_check_report(_private_root(args.private_root)))
        return 0
    if args.command == "configure":
        return _handle_configure(args.private_root)
    if args.command == "sync-canonical-sources":
        return _handle_sync(args.private_root, force=args.force, prd_id=args.prd_id)
    if args.command == "route-entry":
        payload = _read_stdin_json()
        scenario = detect_entry_scenario(str(payload.get("request", "")))
        _print_json({"status": "ok", "scenario": scenario.value})
        return 0
    if args.command == "session-create":
        return _handle_session_create(args.private_root)
    if args.command == "session-status":
        return _handle_session_status(args.private_root, args.prd_id)
    if args.command == "intake-status":
        return _handle_intake_status(args.private_root, args.prd_id)
    if args.command == "intake-question":
        return _handle_intake_question(args.private_root, args.prd_id, args.file)
    if args.command == "intake-answer":
        return _handle_intake_answer(args.private_root, args.prd_id, args.file)
    if args.command == "scope-select":
        return _handle_scope_select(args.private_root, args.prd_id, args.file)
    if args.command == "prd-dry-run":
        return _handle_prd_dry_run(args.private_root, args.prd_id, args.file)
    if args.command == "check-template":
        return _handle_check_template(args.private_root, args.prd_id)
    if args.command == "save-prd":
        return _handle_save_prd(args.private_root, args.prd_id, args.file)
    if args.command == "record-check":
        return _handle_record_check(args.private_root, args.prd_id, args.file)
    if args.command == "next-action":
        return _handle_next_action(args.private_root, args.prd_id)
    if args.command == "prepare-publication":
        return _handle_prepare_publication(args.private_root, args.prd_id, args.file)
    if args.command == "record-publication":
        return _handle_record_publication(args.private_root, args.prd_id, args.file)
    return 2


def detect_entry_scenario(request: str) -> EntryScenario:
    normalized = request.strip()
    native_mention = PRD_FLOW_NATIVE_MENTION_RE.match(normalized)
    if native_mention:
        command = normalized[native_mention.end() :].strip()
    else:
        lowered = normalized.lower()
        for prefix in ("$prd-flow", "prd-flow", "prd flow", "прд-флоу"):
            if lowered.startswith(prefix):
                command = normalized[len(prefix) :].strip()
                break
        else:
            command = normalized
    command_lower = command.lower()
    if command_lower == "sync canonical sources":
        return EntryScenario.SYNC_CANONICAL_SOURCES
    if command_lower.startswith(("продолжи", "continue", "resume")):
        return EntryScenario.RESUME
    if _contains_jira_browse_url(command):
        return EntryScenario.CREATE
    if "http://" in command_lower or "https://" in command_lower:
        return EntryScenario.REVIEW_EXISTING
    if command_lower.endswith(".md") or "/" in command_lower:
        return EntryScenario.REVIEW_EXISTING
    return EntryScenario.CREATE


def _contains_jira_browse_url(command: str) -> bool:
    for token in command.split():
        candidate = token.rstrip(".,;:!?")
        if JIRA_BROWSE_URL_RE.fullmatch(candidate):
            return True
    return False


def _error_payload(
    code: str,
    *,
    retryable: bool = False,
    details: dict[str, object] | None = None,
    attempts: int | None = None,
    max_retries: int | None = None,
) -> dict[str, object]:
    descriptor = SAFE_ERROR_DETAILS[code]
    payload: dict[str, object] = {
        "status": "error",
        "code": code,
        "retryable": retryable,
        "message": descriptor["message"],
        "action": descriptor["action"],
    }
    if details:
        payload["details"] = details
    if attempts is not None:
        payload["attempts"] = attempts
    if max_retries is not None:
        payload["max_retries"] = max_retries
    return payload


def _print_error(
    code: str,
    *,
    retryable: bool = False,
    details: dict[str, object] | None = None,
    attempts: int | None = None,
    max_retries: int | None = None,
) -> None:
    _print_json(
        _error_payload(
            code,
            retryable=retryable,
            details=details,
            attempts=attempts,
            max_retries=max_retries,
        )
    )


def _validation_details(error: ValidationError) -> dict[str, object]:
    fields = {
        ".".join(str(part) for part in item["loc"]) for item in error.errors(include_input=False)
    }
    return {"fields": sorted(fields), "error_count": len(error.errors())}


def _json_error_details() -> dict[str, object]:
    return {"fields": ["<stdin-json>"], "error_count": 1}


def _session_create_fingerprint(state: SessionState) -> dict[str, object]:
    data = state.model_dump(mode="json")

    def _without_volatile_timestamps(value):
        if isinstance(value, dict):
            return {
                key: _without_volatile_timestamps(item)
                for key, item in value.items()
                if key not in {"updated_at", "asked_at", "answered_at"}
            }
        if isinstance(value, list):
            return [_without_volatile_timestamps(item) for item in value]
        return value

    return _without_volatile_timestamps(data)


def _skill_root() -> Path:
    return skill_root_from_file(__file__)


def _project_version(skill_root: Path) -> str:
    with (skill_root / "pyproject.toml").open("rb") as handle:
        pyproject = tomllib.load(handle)
    return str(pyproject["project"]["version"])


def _runtime_error_code(error: RuntimeEnvironmentError) -> str:
    message = str(error)
    if "Python 3.12" in message:
        return "RUNTIME_PYTHON_UNSUPPORTED"
    return "RUNTIME_ENV_UNAVAILABLE"


def _parser_commands() -> set[str]:
    parser = build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    return set()


def _runtime_report() -> tuple[dict[str, object] | None, dict[str, object] | None]:
    skill_root = _skill_root()
    try:
        check_runtime_environment(skill_root)
    except RuntimeEnvironmentError as exc:
        return None, _error_payload(_runtime_error_code(exc), retryable=False)
    expected_version = _project_version(skill_root)
    try:
        runtime_version = importlib.metadata.version(PROJECT_DISTRIBUTION_NAME)
    except importlib.metadata.PackageNotFoundError:
        return None, _error_payload("RUNTIME_ENV_UNAVAILABLE", retryable=False)
    if runtime_version != expected_version or SCHEMA_VERSION != 4:
        return (
            None,
            _error_payload(
                "RUNTIME_VERSION_MISMATCH",
                retryable=False,
                details={
                    "expected_version": expected_version,
                    "runtime_version": runtime_version,
                    "state_schema_version": SCHEMA_VERSION,
                },
            ),
        )
    if not _parser_commands() >= APPROVED_INTAKE_COMMANDS:
        return None, _error_payload("RUNTIME_VERSION_MISMATCH", retryable=False)
    return (
        {
            "runtime_version": runtime_version,
            "python_version": (
                f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
            ),
            "state_schema_version": SCHEMA_VERSION,
            "intake_commands_ready": True,
        },
        None,
    )


def _handle_configure(private_root_arg: str | None) -> int:
    try:
        payload_data = _read_stdin_json()
        payload = SetupPayload.model_validate(payload_data)
        private_root = _private_root(private_root_arg)
        save_initial_config(private_root, payload)
    except (json.JSONDecodeError, ValidationError, PathSafetyError, StorageError, OSError):
        print(CONFIGURE_FAILURE_MESSAGE, file=sys.stderr)
        return 1
    _print_json({"status": "skipped" if not payload_data else "configured"})
    return 0


def _handle_sync(private_root_arg: str | None, *, force: bool, prd_id: str | None = None) -> int:
    try:
        payload = CanonicalSyncPayload.model_validate(_read_stdin_json())
    except (json.JSONDecodeError, ValidationError, ValueError):
        _print_error("CANONICAL_SYNC_PAYLOAD_INVALID")
        return 1
    private_root = _private_root(private_root_arg)
    state = (
        _load_state_or_error(private_root, prd_id, recover=False) if prd_id is not None else None
    )
    if prd_id is not None and state is None:
        return 1
    if state is not None and state.prd_id != prd_id:
        _print_error("SESSION_STATE_CORRUPT")
        return 1
    try:
        config = load_app_config(private_root)
    except MissingStateError:
        _print_error("CANONICAL_CONFIG_REQUIRED")
        return 1
    except (StorageError, OSError, UnicodeError):
        _print_error("CANONICAL_CONFIG_CORRUPT")
        return 1
    mode = SyncMode.FORCE if force else SyncMode.NORMAL
    try:
        if state is not None:
            validate_targeted_payload(private_root, config, payload, mode)
    except ValueError:
        _print_error("CANONICAL_SYNC_PAYLOAD_INVALID")
        return 1
    if state is not None:
        state = _load_state_or_error(private_root, prd_id)
        if state is None:
            return 1
    adapter = DictAtlassianAdapter(
        versions={
            name: AtlassianVersionResponse(available=page.available, version=page.version)
            for name, page in payload.pages.items()
        }
        | payload.versions,
        pages=payload.pages,
    )
    try:
        config, summary = sync_canonical_sources(
            private_root=private_root,
            skill_root=_skill_root(),
            config=config,
            adapter=adapter,
            mode=mode,
        )
    except (StorageError, OSError, UnicodeError):
        _print_error("CANONICAL_SYNC_STORAGE_FAILED")
        return 1
    report = {"status": "ok", "summary": summary.model_dump(mode="json")}
    if state is not None:
        bindings = {name: current_source_binding(source) for name, source in config.sources.items()}
        next_state = bind_canonical_sources(state, bindings)
        try:
            if next_state is not state:
                _save_state(private_root, next_state)
        except (StorageError, OSError, PathSafetyError):
            _print_error(
                "CANONICAL_BINDING_STORAGE_FAILED",
                details={"cache_updated": True, "session_bound": False},
            )
            return 1
        report.update(
            prd_id=prd_id,
            session_bound=True,
            sources_processed=canonical_sources_status(private_root, next_state, config)[
                "sources_processed"
            ],
        )
    _print_json(report)
    return 0


def _handle_session_create(private_root_arg: str | None) -> int:
    try:
        payload = SessionCreatePayload.model_validate(_read_stdin_json())
    except json.JSONDecodeError:
        _print_error(
            "SESSION_CREATE_PAYLOAD_INVALID",
            retryable=False,
            details=_json_error_details(),
        )
        return 1
    except ValidationError as exc:
        _print_error(
            "SESSION_CREATE_PAYLOAD_INVALID",
            retryable=False,
            details=_validation_details(exc),
        )
        return 1
    try:
        state = create_session_state(
            session_id=payload.session_id,
            prd_id=payload.prd_id,
            document_ref=payload.document_ref,
            initial_request=payload.initial_request,
            source_versions=payload.source_versions,
            language=payload.language,
            initial_turn=payload.initial_turn,
        )
    except (ValidationError, ValueError) as exc:
        details = _validation_details(exc) if isinstance(exc, ValidationError) else None
        _print_error("SESSION_CREATE_PAYLOAD_INVALID", retryable=False, details=details)
        return 1
    private_root = _private_root(private_root_arg)
    try:
        state_path = _state_path(private_root, state.prd_id)
        existing_state = read_session_state(state_path)
    except MissingStateError:
        existing_state = None
    except UnsupportedStateSchemaError:
        _print_error("STATE_SCHEMA_UNSUPPORTED", retryable=False)
        return 1
    except CorruptedStateError:
        _print_error("SESSION_STATE_CORRUPT", retryable=False)
        return 1
    except (PathSafetyError, StorageError, OSError):
        _print_error("SESSION_STORE_UNAVAILABLE", retryable=False)
        return 1

    if existing_state is not None:
        if _session_create_fingerprint(existing_state) != _session_create_fingerprint(state):
            _print_error("SESSION_CREATE_CONFLICT", retryable=False)
            return 1
        _print_json(
            {
                "status": "ok",
                "stage": existing_state.stage.value,
                "next_action": existing_state.next_action.value,
                "schema_version": SCHEMA_VERSION,
                "state_saved": True,
                "write_attempts": 0,
                "max_retries": 3,
                "idempotent_replay": True,
            }
        )
        return 0

    try:
        write_attempts = _save_state_with_retry(private_root, state)
    except TemporaryWriteExhaustedError as exc:
        _print_error(
            "SESSION_STORE_TEMPORARY_FAILURE",
            retryable=False,
            attempts=exc.attempts,
            max_retries=3,
        )
        return 1
    except (PathSafetyError, StorageError, OSError):
        _print_error("SESSION_STORE_UNAVAILABLE", retryable=False)
        return 1
    _print_json(
        {
            "status": "ok",
            "stage": state.stage.value,
            "next_action": state.next_action.value,
            "schema_version": SCHEMA_VERSION,
            "state_saved": True,
            "write_attempts": write_attempts,
            "max_retries": 3,
            "idempotent_replay": False,
        }
    )
    return 0


def _load_state_or_error(
    private_root: Path, prd_id: str, *, recover: bool = True,
) -> SessionState | None:
    try:
        if recover:
            recover_dry_run_candidate(private_root, prd_id=prd_id)
        return _load_state(private_root, prd_id)
    except StateSchemaError:
        _print_error("STATE_SCHEMA_UNSUPPORTED", retryable=False)
        return None
    except MissingStateError:
        _print_error("SESSION_STATE_MISSING", retryable=False)
        return None
    except CorruptedStateError:
        _print_error("SESSION_STATE_CORRUPT", retryable=False)
        return None
    except (PathSafetyError, StorageError, OSError):
        _print_error("SESSION_STORE_UNAVAILABLE", retryable=False)
        return None


def _handle_session_status(private_root_arg: str | None, prd_id: str) -> int:
    state = _load_state_or_error(_private_root(private_root_arg), prd_id)
    if state is None:
        return 1
    safe_state = {
        "schema_version": state.schema_version,
        "prd_id": state.prd_id,
        "stage": state.stage.value,
        "next_action": determine_next_action(state).value,
        "prd_status": state.prd_status.value if state.prd_status else None,
        "document_revision": state.document_revision,
        "document_hash": state.document_hash,
        "prd_revision": state.prd_revision,
        "prd_hash": state.prd_hash,
        "template_snapshot_id": state.template_snapshot_id,
        "template_hash": state.template_hash,
        "contract_hash": state.contract_hash,
        "boundary_version": state.boundary_register.version,
        "metric_state": state.metric.state.value if state.metric else None,
        "intake_topic": state.intake_topic,
        "question_id": state.current_question_id,
        "decision_key": state.current_decision_key,
        "revision_context": state.revision_context.model_dump(mode="json")
        if state.revision_context
        else None,
    }
    _print_json({"status": "ok", "state": safe_state})
    return 0


def _source_status_or_error(private_root: Path, state: SessionState) -> dict | None:
    try:
        config = load_app_config(private_root)
    except MissingStateError:
        config = None
    except (StorageError, OSError, UnicodeError):
        _print_error("CANONICAL_CONFIG_CORRUPT")
        return None
    return canonical_sources_status(private_root, state, config)


def _require_sources(private_root: Path, state: SessionState) -> bool:
    sources = _source_status_or_error(private_root, state)
    if sources is None:
        return False
    if not sources["sources_processed"]:
        _print_error("CANONICAL_SOURCES_REQUIRED", details={"canonical_sources": sources})
        return False
    return True


def _handle_intake_status(private_root_arg: str | None, prd_id: str) -> int:
    state = _load_state_or_error(_private_root(private_root_arg), prd_id)
    if state is None:
        return 1
    sources = _source_status_or_error(_private_root(private_root_arg), state)
    if sources is None:
        return 1
    try:
        active_projection = active_product_context(state)
    except StateTransitionError:
        _print_error("SESSION_STATE_CORRUPT", retryable=False)
        return 1
    _print_json(
        {
            "status": "ok",
            "language": state.language,
            "control_state": {
                "intake_status": state.intake_status.value,
                "topic": state.intake_topic,
                "active_scope_id": state.active_scope_id,
                "current_question_id": state.current_question_id,
                "current_decision_key": state.current_decision_key,
                "next_action": sources["next_action"],
                "dry_run_status": None
                if state.dry_run_result is None
                else state.dry_run_result.status,
            },
            "active_projection": active_projection,
            "canonical_sources": sources,
        }
    )
    return 0


def _handle_intake_question(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    try:
        payload = json.loads(Path(file_path).read_text(encoding="utf-8"))
        question = IntakeQuestionRecord.model_validate(payload)
    except ValidationError as exc:
        _print_error("INTAKE_QUESTION_PAYLOAD_INVALID", details=_validation_details(exc))
        return 1
    except (json.JSONDecodeError, OSError):
        _print_error("INTAKE_QUESTION_PAYLOAD_INVALID")
        return 1
    state = _load_state_or_error(_private_root(private_root_arg), prd_id)
    if state is None:
        return 1
    if not _require_sources(_private_root(private_root_arg), state):
        return 1
    try:
        state = register_intake_question(state, question)
    except (StateTransitionError, ValueError):
        _print_error("INTAKE_QUESTION_CONFLICT")
        return 1
    try:
        _save_state(_private_root(private_root_arg), state)
    except (PathSafetyError, StorageError, OSError):
        _print_error("SESSION_STORE_UNAVAILABLE")
        return 1
    _print_json(
        {
            "status": "ok",
            "topic": state.intake_topic,
            "question_id": state.current_question_id,
            "decision_key": state.current_decision_key,
        }
    )
    return 0


def _handle_intake_answer(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    try:
        payload_data = json.loads(Path(file_path).read_text(encoding="utf-8"))
        payload = IntakeAnswerPayload.model_validate(payload_data)
    except json.JSONDecodeError:
        _print_error(
            "INTAKE_ANSWER_PAYLOAD_INVALID",
            retryable=False,
            details={"fields": ["<file-json>"], "error_count": 1},
        )
        return 1
    except ValidationError as exc:
        _print_error(
            "INTAKE_ANSWER_PAYLOAD_INVALID",
            retryable=False,
            details=_validation_details(exc),
        )
        return 1
    except OSError:
        _print_error("INTAKE_ANSWER_PAYLOAD_INVALID", retryable=False)
        return 1

    private_root = _private_root(private_root_arg)
    state = _load_state_or_error(private_root, prd_id)
    if state is None:
        return 1
    try:
        next_state = state
        if payload.question is not None:
            if next_state.current_question_id is None:
                if not any(
                    item.question_id == payload.question.question_id
                    for item in next_state.intake_questions
                ):
                    if not _require_sources(private_root, next_state):
                        return 1
                    next_state = register_intake_question(next_state, payload.question)
            elif (
                next_state.current_question_id != payload.question.question_id
                and not payload.answer.supersedes_answer_id
            ):
                raise StateTransitionError(
                    "intake question does not match the pending question",
                    code="INTAKE_ANSWER_STALE_QUESTION",
                )
        boundary_updates = (
            payload.boundary_updates
            if payload.boundary_updates is not None
            else payload.answer.boundary_updates
        )
        next_state = register_intake_answer(
            next_state,
            payload.answer,
            boundary_updates=boundary_updates,
        )
        if payload.questionnaire_items is not None:
            next_state = replace_active_scope_questionnaire_items(
                next_state,
                payload.questionnaire_items,
            )
    except StateTransitionError as exc:
        code = exc.code if exc.code in SAFE_ERROR_DETAILS else "INTAKE_ANSWER_CONFLICT"
        _print_error(code, retryable=False)
        return 1
    except (KeyError, ValidationError, ValueError):
        _print_error("INTAKE_ANSWER_CONFLICT", retryable=False)
        return 1

    try:
        _save_state(private_root, next_state)
    except (PathSafetyError, StorageError, OSError):
        _print_error("INTAKE_ANSWER_STORAGE_FAILED", retryable=False)
        return 1
    report = {
        "status": "ok",
        "topic": next_state.intake_topic,
        "boundary_version": next_state.boundary_register.version,
    }
    try:
        config = load_app_config(private_root)
    except (StorageError, OSError, UnicodeError):
        config = None
    sources = canonical_sources_status(private_root, next_state, config)
    if not sources["sources_processed"]:
        report.update(sources_processed=False, next_action="sync-canonical-sources")
    _print_json(report)
    return 0


def _handle_scope_select(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    payload = json.loads(Path(file_path).read_text(encoding="utf-8"))
    state = _load_state_or_error(_private_root(private_root_arg), prd_id)
    if state is None:
        return 1
    try:
        if payload.get("action") == "switch" and "questionnaire_items" not in payload:
            raise ValueError("scope switch requires a rebuilt questionnaire")
        questionnaire_items = (
            [
                QuestionnaireItem.model_validate(item)
                for item in payload.get("questionnaire_items", [])
            ]
            if "questionnaire_items" in payload
            else None
        )
        state = select_scope(
            state,
            action=payload["action"],
            scope_id=payload.get("scope_id"),
            questionnaire_items=questionnaire_items,
        )
        _save_state(_private_root(private_root_arg), state)
    except (StateTransitionError, KeyError, ValidationError, ValueError, OSError):
        print("scope-select failed", file=sys.stderr)
        return 1
    _print_json(
        {
            "status": "ok",
            "active_scope_id": state.active_scope_id,
            "intake_status": state.intake_status.value,
        }
    )
    return 0


def _handle_check_template(private_root_arg: str | None, prd_id: str) -> int:
    private_root = _private_root(private_root_arg)
    state = _load_state_or_error(private_root, prd_id)
    if state is None:
        return 1
    try:
        require_active_prd(state)
    except StateTransitionError:
        print("check-template failed", file=sys.stderr)
        return 1
    prd_text = Path(state.document_ref).read_text(encoding="utf-8")
    template_text, snapshot_id, template_hash_value = _active_template_text(private_root)
    contract_hash_value = template_contract_hash(template_text)
    passed, findings = run_template_check(
        prd_text,
        metric=state.metric,
        product_area_confirmed=state.product_area_confirmed,
        template_text=template_text,
    )
    state, _ = record_template_check_result(
        state,
        passed=passed,
        findings=findings,
        prd_revision=state.prd_revision,
        prd_hash=hash_prd_text(prd_text),
        template_snapshot_id=snapshot_id,
        template_hash=template_hash_value,
        contract_hash=contract_hash_value,
    )
    _save_state(private_root, state)
    _print_json(
        {
            "status": "ok",
            "passed": passed,
            "findings": [item.model_dump(mode="json") for item in findings],
            "template_snapshot_id": snapshot_id,
            "template_hash": template_hash_value,
            "contract_hash": contract_hash_value,
        }
    )
    return 0


def _handle_save_prd(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    payload = _read_stdin_json()
    state = _load_state_or_error(_private_root(private_root_arg), prd_id)
    if state is None:
        return 1
    try:
        require_active_prd(state)
    except StateTransitionError:
        print("save-prd failed", file=sys.stderr)
        return 1
    prd_text = Path(file_path).read_text(encoding="utf-8")
    revision_context = (
        RevisionContext.model_validate(payload["revision_context"])
        if "revision_context" in payload
        else None
    )
    change = (
        ChangeClassification.model_validate(payload["change"])
        if "change" in payload
        else None
    )
    metric = MetricDefinition.model_validate(payload["metric"]) if "metric" in payload else None
    questions = [OpenQuestion.model_validate(item) for item in payload.get("open_questions", [])]
    state = save_prd_revision(
        state,
        prd_text=prd_text,
        revision_context=revision_context,
        change=change,
        metric=metric,
        product_area=payload.get("product_area"),
        product_area_confirmed=payload.get("product_area_confirmed"),
        open_questions=questions if "open_questions" in payload else None,
    )
    _save_state(_private_root(private_root_arg), state)
    _print_json(
        {
            "status": "ok",
            "document_revision": state.document_revision,
            "document_hash": state.document_hash,
            "prd_status": state.prd_status.value if state.prd_status else None,
            "next_action": state.next_action.value,
        }
    )
    return 0


def _handle_prd_dry_run(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    private_root = _private_root(private_root_arg)
    payload = _read_stdin_json()
    pm_result = payload.get("pm_result", {})
    if not isinstance(pm_result, dict):
        print("prd-dry-run failed", file=sys.stderr)
        return 1
    state = _load_state_or_error(private_root, prd_id)
    if state is None:
        return 1
    if not _require_sources(private_root, state):
        return 1
    questionnaire_items = (
        [
            QuestionnaireItem.model_validate(item)
            for item in payload.get("questionnaire_items", [])
        ]
        if "questionnaire_items" in payload
        else None
    )
    candidate_text = Path(file_path).read_text(encoding="utf-8")
    candidate_hash = hash_prd_text(candidate_text)
    result_status = str(pm_result.get("status", "")).strip()
    try:
        if questionnaire_items is not None:
            state = replace_active_scope_questionnaire_items(state, questionnaire_items)
        packet = build_dry_run_generation_packet(state, candidate_hash=candidate_hash)
        provided_gaps = list(pm_result.get("gaps", []))
        if result_status not in {"passed", "failed"}:
            raise ValueError("pm_result status must be passed or failed")
        if result_status == "passed" and provided_gaps:
            raise ValueError("passed dry run cannot include gaps")
        if result_status == "failed" and not provided_gaps:
            raise ValueError("failed dry run requires gaps")
        if provided_gaps != packet.gaps:
            raise ValueError("dry run gaps are stale")
        packet = packet.model_copy(update={"gaps": list(provided_gaps)}, deep=True)
        state = record_dry_run(state, packet)
        if result_status == "failed":
            _save_state(private_root, state)
            _print_json(
                {
                    "status": "ok",
                    "dry_run_status": state.dry_run_result.status,
                    "intake_status": state.intake_status.value,
                    "next_action": state.next_action.value,
                }
            )
            return 0
        if packet.gaps:
            raise ValueError("passed dry run requires no gaps")
        state = save_prd_revision(
            state,
            prd_text=candidate_text,
            revision_context={"origin": "initial"},
        )
        record = prepare_dry_run_candidate(
            private_root,
            prd_id=prd_id,
            document_ref=state.document_ref,
            state_path=str(_state_path(private_root, prd_id)),
            candidate_text=candidate_text,
            candidate_hash=candidate_hash,
            context_hash=packet.context_hash,
            projection_hash=packet.projection_hash,
            prepared_state_payload=state,
        )
        commit_dry_run_candidate(private_root, record, state_payload=state)
        _print_json(
            {
                "status": "ok",
                "dry_run_status": state.dry_run_result.status,
                "document_revision": state.document_revision,
                "prd_status": state.prd_status.value if state.prd_status else None,
                "intake_status": state.intake_status.value,
                "next_action": state.next_action.value,
            }
        )
        return 0
    except StateTransitionError as exc:
        if exc.code == "SESSION_STATE_CORRUPT":
            _print_error("SESSION_STATE_CORRUPT", retryable=False)
        else:
            print("prd-dry-run failed", file=sys.stderr)
        return 1
    except (KeyError, ValidationError, ValueError, OSError):
        print("prd-dry-run failed", file=sys.stderr)
        return 1


def _handle_record_check(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    payload = _read_stdin_json()
    state = _load_state_or_error(_private_root(private_root_arg), prd_id)
    if state is None:
        return 1
    try:
        require_active_prd(state)
    except StateTransitionError:
        print("record-check failed", file=sys.stderr)
        return 1
    kind = payload["kind"]
    file_payload = json.loads(Path(file_path).read_text(encoding="utf-8"))
    if kind == "template-checker":
        print("template-checker verdict must use check-template", file=sys.stderr)
        return 1
    elif kind == "role":
        result = RoleResult.model_validate(file_payload)
        state, event = record_role_result(state, result)
    elif kind == "sequential-thinking":
        state, event = record_sequential_result(
            state,
            status=CheckStatus(file_payload["status"]),
            summary=file_payload["summary"],
        )
    else:
        raise ValueError(f"unknown check kind: {kind}")
    resolved_private_root = _private_root(private_root_arg)
    _save_state(resolved_private_root, state)
    append_jsonl(_timeline_path(resolved_private_root, prd_id), event)
    _print_json(
        {
            "status": "ok",
            "next_action": state.next_action.value,
            "stage": state.stage.value,
        }
    )
    return 0


def _handle_next_action(private_root_arg: str | None, prd_id: str) -> int:
    state = _load_state_or_error(_private_root(private_root_arg), prd_id)
    if state is None:
        return 1
    action = determine_next_action(state)
    _print_json({"status": "ok", "next_action": action.value})
    return 0


def _handle_prepare_publication(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    payload = _read_stdin_json()
    state = _load_state_or_error(_private_root(private_root_arg), prd_id)
    if state is None:
        return 1
    try:
        require_active_prd(state)
    except StateTransitionError:
        print("prepare-publication failed", file=sys.stderr)
        return 1
    prd_text = Path(file_path).read_text(encoding="utf-8")
    confirmed_at = payload.get("confirmed_at", datetime.now(UTC).isoformat())
    approval = PublicationApproval.model_validate(
        {
            "basis": current_chief_architect_basis(state).model_dump(mode="json"),
            "local_prd_hash": hash_prd_text(prd_text),
            "operation": payload["operation"],
            "target_ref": payload["target_ref"],
            "confirmed_at": confirmed_at,
        }
    )
    state = confirm_publication(state, approval=approval)
    _save_state(_private_root(private_root_arg), state)
    _print_json(
        {
            "status": "ok",
            "operation": approval.operation.value,
            "target_ref": approval.target_ref,
            "local_prd_hash": approval.local_prd_hash,
        }
    )
    return 0


def _handle_record_publication(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    payload = _read_stdin_json()
    private_root = _private_root(private_root_arg)
    state = _load_state_or_error(private_root, prd_id)
    if state is None:
        return 1
    try:
        require_active_prd(state)
    except StateTransitionError:
        print("record-publication failed", file=sys.stderr)
        return 1
    prd_text = Path(payload["local_prd_file"]).read_text(encoding="utf-8")
    operation = PublicationOperation(payload["operation"])
    target = PublicationTarget.model_validate(payload["target"])
    validate_publication_allowed(
        state,
        local_prd_text=prd_text,
        operation=operation,
        target_ref=target.opaque_ref,
    )
    response_payload = json.loads(Path(file_path).read_text(encoding="utf-8"))
    response = PublicationResponse.model_validate(response_payload)
    result = record_publication_success(private_root, target=target, response=response)
    state = consume_publication_approval(state)
    _save_state(private_root, state)
    _print_json({"status": "ok", "result": result.model_dump(mode="json")})
    return 0


def _pre_check_report(private_root: Path) -> dict[str, object]:
    try:
        safe_private_root = ensure_private_dir(private_root)
    except PathSafetyError:
        return {
            "status": "blocked",
            "ready_for_intake": False,
            "config_status": "missing",
            "blocking_errors": [_error_payload("PRIVATE_ROOT_UNSAFE", retryable=False)],
        }
    except OSError:
        return {
            "status": "blocked",
            "ready_for_intake": False,
            "config_status": "unknown",
            "blocking_errors": [_error_payload("SESSION_STORE_UNAVAILABLE", retryable=False)],
        }
    config_path = safe_private_root / "config.json"
    if not config_path.exists():
        config_status = "missing"
    else:
        try:
            read_model(config_path, AppConfig)
        except (CorruptedStateError, OSError):
            return {
                "status": "blocked",
                "ready_for_intake": False,
                "config_status": "corrupt",
                "blocking_errors": [_error_payload("CONFIG_CORRUPT", retryable=False)],
            }
        config_status = "configured"

    runtime, runtime_error = _runtime_report()
    if runtime_error is not None:
        return {
            "status": "blocked",
            "ready_for_intake": False,
            "config_status": config_status,
            "blocking_errors": [runtime_error],
        }
    try:
        probe_private_storage(safe_private_root)
    except (StorageError, OSError):
        return {
            "status": "blocked",
            "ready_for_intake": False,
            "config_status": config_status,
            "blocking_errors": [_error_payload("SESSION_STORE_UNAVAILABLE", retryable=False)],
        }
    return {
        "status": "ok",
        "ready_for_intake": True,
        "config_status": config_status,
        **(runtime or {}),
        "private_storage_ready": True,
        "blocking_errors": [],
    }


def _config_path(private_root: Path) -> Path:
    return ensure_outside_git_repo(private_root) / "config.json"


def _session_dir(private_root: Path, prd_id: str) -> Path:
    return ensure_outside_git_repo(private_root) / "sessions" / prd_id


def _state_path(private_root: Path, prd_id: str) -> Path:
    return _session_dir(private_root, prd_id) / "state.json"


def _timeline_path(private_root: Path, prd_id: str) -> Path:
    return _session_dir(private_root, prd_id) / "timeline.jsonl"


def _load_state(private_root: Path, prd_id: str) -> SessionState:
    path = _state_path(private_root, prd_id)
    try:
        return read_session_state(path)
    except UnsupportedStateSchemaError:
        raise StateSchemaError("unsupported schema version") from None


def _save_state(private_root: Path, state: SessionState) -> None:
    atomic_write_json(_state_path(private_root, state.prd_id), state)


def _save_state_with_retry(private_root: Path, state: SessionState) -> int:
    return atomic_write_json_with_retry(_state_path(private_root, state.prd_id), state)


def _read_stdin_json() -> dict:
    text = sys.stdin.read()
    return json.loads(text) if text.strip() else {}


def _private_root(value: str | None) -> Path:
    return Path(value).expanduser().absolute() if value else default_private_root()


def _active_template_text(private_root: Path) -> tuple[str, str, str]:
    skill_root = Path(__file__).resolve().parents[2]
    try:
        config = load_app_config(private_root)
    except (OSError, ValidationError, CorruptedStateError):
        text = load_builtin_template(skill_root)
        return text, BUILTIN_TEMPLATE_VERSION, hash_prd_text(text)
    source = config.sources.get(SourceName.PRD_TEMPLATE)
    if source and source.snapshot_id:
        try:
            text = read_snapshot(private_root, source.snapshot_id)
            return text, source.snapshot_id, hash_prd_text(text)
        except OSError:
            pass
    text = load_builtin_template(skill_root)
    return text, BUILTIN_TEMPLATE_VERSION, hash_prd_text(text)


def _print_json(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
