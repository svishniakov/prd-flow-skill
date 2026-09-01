from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import ValidationError

from .canonical_sources import (
    BUILTIN_TEMPLATE_VERSION,
    DictAtlassianAdapter,
    SetupPayload,
    SyncMode,
    load_app_config,
    load_builtin_template,
    read_snapshot,
    save_initial_config,
    sync_canonical_sources,
)
from .contracts import (
    SCHEMA_VERSION,
    AppConfig,
    ChangeClassification,
    CheckStatus,
    InitialTurn,
    IntakeAnswerRecord,
    IntakeQuestionRecord,
    MetricDefinition,
    OpenQuestion,
    PublicationApproval,
    PublicationOperation,
    PublicationTarget,
    RevisionContext,
    RoleResult,
    SessionState,
    SourceName,
)
from .paths import PathSafetyError, default_private_root, ensure_outside_git_repo
from .publication import (
    PublicationResponse,
    consume_publication_approval,
    record_publication_success,
    validate_publication_allowed,
)
from .redaction import hash_prd_text
from .state_machine import (
    confirm_publication,
    create_session_state,
    current_chief_architect_basis,
    determine_next_action,
    open_intake_plan_items,
    record_role_result,
    record_sequential_result,
    record_template_check_result,
    register_intake_answer,
    register_intake_question,
    save_prd_revision,
)
from .storage import CorruptedStateError, append_jsonl, atomic_write_json, read_model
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
CONFIGURE_FAILURE_MESSAGE = "configure failed"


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

    initialize_prd = subparsers.add_parser("initialize-prd")
    initialize_prd.add_argument("--private-root")
    initialize_prd.add_argument("--prd-id", required=True)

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
        return _handle_sync(args.private_root, force=args.force)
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
    if args.command == "initialize-prd":
        return _handle_initialize_prd(args.private_root, args.prd_id)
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


def _handle_configure(private_root_arg: str | None) -> int:
    try:
        payload_data = _read_stdin_json()
        payload = SetupPayload.model_validate(payload_data)
        private_root = _private_root(private_root_arg)
        save_initial_config(private_root, payload)
    except (json.JSONDecodeError, ValidationError, PathSafetyError, OSError):
        print(CONFIGURE_FAILURE_MESSAGE, file=sys.stderr)
        return 1
    _print_json({"status": "skipped" if not payload_data else "configured"})
    return 0


def _handle_sync(private_root_arg: str | None, *, force: bool) -> int:
    payload = _read_stdin_json()
    private_root = _private_root(private_root_arg)
    config = read_model(_config_path(private_root), AppConfig)
    adapter = DictAtlassianAdapter(
        versions=payload.get("versions", {}),
        pages=payload.get("pages", {}),
    )
    _, summary = sync_canonical_sources(
        private_root=private_root,
        skill_root=Path(__file__).resolve().parents[1],
        config=config,
        adapter=adapter,
        mode=SyncMode.FORCE if force else SyncMode.NORMAL,
    )
    _print_json({"status": "ok", "summary": summary.model_dump(mode="json")})
    return 0


def _handle_session_create(private_root_arg: str | None) -> int:
    payload = _read_stdin_json()
    if "initial_turn" not in payload:
        print("session-create requires initial_turn", file=sys.stderr)
        return 1
    if "intake_plan" not in payload:
        print("session-create requires intake_plan", file=sys.stderr)
        return 1
    state = create_session_state(
        session_id=payload["session_id"],
        prd_id=payload["prd_id"],
        document_ref=payload["document_ref"],
        initial_request=payload["initial_request"],
        source_versions=payload.get("source_versions", {}),
        intake_plan=payload["intake_plan"],
        language=payload.get("language", "ru"),
        initial_turn=InitialTurn.model_validate(payload["initial_turn"]),
    )
    _save_state(_private_root(private_root_arg), state)
    _print_json(
        {
            "status": "ok",
            "stage": state.stage.value,
            "next_action": state.next_action.value,
            "schema_version": SCHEMA_VERSION,
        }
    )
    return 0


def _handle_session_status(private_root_arg: str | None, prd_id: str) -> int:
    try:
        state = _load_state(_private_root(private_root_arg), prd_id)
    except StateSchemaError:
        _print_json({"status": "error", "code": "STATE_SCHEMA_UNSUPPORTED"})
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


def _handle_intake_status(private_root_arg: str | None, prd_id: str) -> int:
    state = _load_state(_private_root(private_root_arg), prd_id)
    _print_json(
        {
            "status": "ok",
            "intake_status": state.intake_status.value,
            "topic": state.intake_topic,
            "plan": [item.model_dump(mode="json") for item in state.intake_plan],
            "open_plan_items": [
                item.model_dump(mode="json") for item in open_intake_plan_items(state)
            ],
            "questions": [item.model_dump(mode="json") for item in state.intake_questions],
            "answers": [item.model_dump(mode="json") for item in state.intake_answers],
            "boundary_register": state.boundary_register.model_dump(mode="json"),
            "used_decision_keys": list(state.used_decision_keys),
        }
    )
    return 0


def _handle_intake_question(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    payload = json.loads(Path(file_path).read_text(encoding="utf-8"))
    question = IntakeQuestionRecord.model_validate(payload)
    state = _load_state(_private_root(private_root_arg), prd_id)
    state = register_intake_question(state, question)
    _save_state(_private_root(private_root_arg), state)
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
    payload = json.loads(Path(file_path).read_text(encoding="utf-8"))
    answer = IntakeAnswerRecord.model_validate(payload)
    boundary_updates = payload.get("boundary_updates", {})
    state = _load_state(_private_root(private_root_arg), prd_id)
    state = register_intake_answer(state, answer, boundary_updates=boundary_updates)
    _save_state(_private_root(private_root_arg), state)
    _print_json(
        {
            "status": "ok",
            "topic": state.intake_topic,
            "boundary_version": state.boundary_register.version,
        }
    )
    return 0


def _handle_initialize_prd(private_root_arg: str | None, prd_id: str) -> int:
    private_root = _private_root(private_root_arg)
    state = _load_state(private_root, prd_id)
    from .state_machine import require_completed_intake

    require_completed_intake(state)
    template_text, snapshot_id, template_hash_value = _active_template_text(private_root)
    document_ref = Path(state.document_ref)
    document_ref.parent.mkdir(parents=True, exist_ok=True)
    document_ref.write_text(template_text, encoding="utf-8")
    contract_hash_value = template_contract_hash(template_text)
    state = state.model_copy(
        update={
            "template_snapshot_id": snapshot_id,
            "template_hash": template_hash_value,
            "contract_hash": contract_hash_value,
        },
        deep=True,
    )
    _save_state(private_root, state)
    _print_json(
        {
            "status": "ok",
            "document_ref": state.document_ref,
            "template_snapshot_id": snapshot_id,
            "template_hash": template_hash_value,
            "contract_hash": contract_hash_value,
        }
    )
    return 0


def _handle_check_template(private_root_arg: str | None, prd_id: str) -> int:
    private_root = _private_root(private_root_arg)
    state = _load_state(private_root, prd_id)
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
    state = _load_state(_private_root(private_root_arg), prd_id)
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


def _handle_record_check(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    payload = _read_stdin_json()
    state = _load_state(_private_root(private_root_arg), prd_id)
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
    state = _load_state(_private_root(private_root_arg), prd_id)
    action = determine_next_action(state)
    _print_json({"status": "ok", "next_action": action.value})
    return 0


def _handle_prepare_publication(private_root_arg: str | None, prd_id: str, file_path: str) -> int:
    payload = _read_stdin_json()
    state = _load_state(_private_root(private_root_arg), prd_id)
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
    state = _load_state(private_root, prd_id)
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
        safe_private_root = ensure_outside_git_repo(private_root)
    except PathSafetyError:
        return {
            "status": "blocked",
            "ready_for_intake": False,
            "config_status": "missing",
            "blocking_errors": [
                {
                    "code": "PRIVATE_ROOT_UNSAFE",
                    "message": "Private storage must be outside the repository.",
                }
            ],
        }
    config_path = safe_private_root / "config.json"
    if not config_path.exists():
        return {
            "status": "ok",
            "ready_for_intake": True,
            "config_status": "missing",
            "blocking_errors": [],
        }
    try:
        read_model(config_path, AppConfig)
    except (CorruptedStateError, OSError):
        return {
            "status": "blocked",
            "ready_for_intake": False,
            "config_status": "corrupt",
            "blocking_errors": [
                {
                    "code": "CONFIG_CORRUPT",
                    "message": "Private configuration is corrupted and must be recreated.",
                }
            ],
        }
    return {
        "status": "ok",
        "ready_for_intake": True,
        "config_status": "configured",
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
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise StateSchemaError("unsupported schema version")
    return SessionState.model_validate(raw)


def _save_state(private_root: Path, state: SessionState) -> None:
    atomic_write_json(_state_path(private_root, state.prd_id), state)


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
