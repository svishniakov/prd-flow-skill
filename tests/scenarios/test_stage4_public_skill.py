from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from prd_flow.cli import EntryScenario, build_parser, detect_entry_scenario
from prd_flow.contracts import SessionCreatePayload
from prd_flow.paths import prepared_runtime_command

PUBLIC_CONTRACT_FILES = (
    Path("SKILL.md"),
    Path("agents/orchestrator.md"),
    Path("references/workflow.md"),
    Path("references/quality-gates.md"),
)


def _public_contract_text() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in PUBLIC_CONTRACT_FILES)


def _documented_session_payloads() -> list[tuple[Path, dict]]:
    payloads: list[tuple[Path, dict]] = []
    for path in (Path("agents/orchestrator.md"), Path("references/workflow.md")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"```json\n(.*?)\n```", text, flags=re.DOTALL):
            payload = json.loads(match.group(1))
            if {"session_id", "prd_id", "document_ref", "initial_request"} <= set(payload):
                payloads.append((path, payload))
    return payloads


@pytest.mark.ac("AC-ENTRY-01")
@pytest.mark.ac("AC-ENTRY-02")
@pytest.mark.ac("AC-ENTRY-03")
@pytest.mark.ac("AC-ENTRY-04")
def test_public_entry_router_recognizes_four_scenarios() -> None:
    assert detect_entry_scenario("$prd-flow Добавить лимиты") is EntryScenario.CREATE
    assert detect_entry_scenario("$prd-flow Проверь https://confluence.example/prd") is (
        EntryScenario.REVIEW_EXISTING
    )
    assert detect_entry_scenario(
        "$prd-flow Проверь https://acme.atlassian.net/browse/PROJ-123"
    ) is EntryScenario.CREATE
    assert detect_entry_scenario("$prd-flow Продолжи работу над PRD-123") is EntryScenario.RESUME
    assert detect_entry_scenario("$prd-flow sync canonical sources") is (
        EntryScenario.SYNC_CANONICAL_SOURCES
    )


@pytest.mark.ac("AC-ENTRY-01")
@pytest.mark.ac("AC-ENTRY-04")
def test_public_entry_router_accepts_native_skill_mention() -> None:
    mention = "[$prd-flow](/Users/example/.codex/skills/prd-flow/SKILL.md)"

    assert detect_entry_scenario(mention) is EntryScenario.CREATE
    assert detect_entry_scenario(f"{mention} Продолжи работу над PRD-123") is (
        EntryScenario.RESUME
    )
    assert detect_entry_scenario(f"{mention} sync canonical sources") is (
        EntryScenario.SYNC_CANONICAL_SOURCES
    )


@pytest.mark.ac("AC-ENTRY-01")
def test_public_contract_accepts_native_skill_mention_as_same_token() -> None:
    marker = "[$prd-flow](.../SKILL.md)"

    assert marker in Path("SKILL.md").read_text(encoding="utf-8")
    assert marker in Path("agents/orchestrator.md").read_text(encoding="utf-8")


@pytest.mark.ac("AC-ENTRY-04")
def test_route_entry_command_reports_sync_without_starting_review() -> None:
    result = subprocess.run(
        prepared_runtime_command(Path.cwd(), "route-entry"),
        input=json.dumps({"request": "$prd-flow sync canonical sources"}),
        cwd=Path.cwd(),
        check=True,
        capture_output=True,
        text=True,
    )

    payload = json.loads(result.stdout)
    assert payload["scenario"] == "sync-canonical-sources"


@pytest.mark.ac("AC-ENTRY-01")
def test_route_entry_command_treats_jira_url_token_as_create() -> None:
    result = subprocess.run(
        prepared_runtime_command(Path.cwd(), "route-entry"),
        input=json.dumps(
            {"request": "$prd-flow Проверь https://acme.atlassian.net/browse/PROJ-123"}
        ),
        cwd=Path.cwd(),
        check=True,
        capture_output=True,
        text=True,
    )

    payload = json.loads(result.stdout)
    assert payload["scenario"] == "create"


@pytest.mark.ac("AC-ENTRY-01")
def test_runtime_command_runs_from_arbitrary_directory(tmp_path) -> None:
    command = prepared_runtime_command(Path.cwd(), "pre-check")
    result = subprocess.run(
        command + ["--private-root", str(tmp_path / "private")],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )

    assert json.loads(result.stdout)["status"] == "ok"


@pytest.mark.ac("AC-ENTRY-01")
def test_runtime_command_runs_from_symlinked_skill(tmp_path) -> None:
    link = tmp_path / "skill-link"
    link.symlink_to(Path.cwd(), target_is_directory=True)

    result = subprocess.run(
        prepared_runtime_command(link, "pre-check") + ["--private-root", str(tmp_path / "private")],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )

    assert json.loads(result.stdout)["status"] == "ok"


@pytest.mark.ac("AC-STATE-04")
def test_cli_exposes_exact_fixed_command_set() -> None:
    parser = build_parser()
    subcommands = set(parser._subparsers._group_actions[0].choices)

    assert subcommands == {
        "pre-check",
        "configure",
        "route-entry",
        "sync-canonical-sources",
        "session-create",
        "session-status",
        "intake-status",
        "intake-question",
        "intake-answer",
        "scope-select",
        "prd-dry-run",
        "check-template",
        "save-prd",
        "record-check",
        "next-action",
        "prepare-publication",
        "record-publication",
    }


@pytest.mark.ac("AC-INTAKE-01")
@pytest.mark.ac("AC-INTAKE-02")
@pytest.mark.ac("AC-INTAKE-03")
def test_public_contracts_define_bootstrap_recovery_hard_gate() -> None:
    text = _public_contract_text()

    assert "SessionCreatePayload" not in Path("SKILL.md").read_text(encoding="utf-8")
    assert '"session_id"' in text
    assert '"prd_id"' in text
    assert '"document_ref"' in text
    assert '"initial_request"' in text
    assert '"initial_turn"' in text
    assert "schema v4 session" in text
    assert "одну начальную запись и до трёх retry" in text
    assert "следующий вопрос" in text
    assert "source sync" in text
    assert "artifact mutation" in Path("SKILL.md").read_text(encoding="utf-8")


@pytest.mark.ac("AC-INTAKE-02")
@pytest.mark.ac("AC-INTAKE-03")
def test_documented_session_create_payload_matches_runtime_contract() -> None:
    payloads = _documented_session_payloads()

    assert {path.as_posix() for path, _ in payloads} == {
        "agents/orchestrator.md",
        "references/workflow.md",
    }
    for _, payload in payloads:
        model = SessionCreatePayload.model_validate(payload)
        assert model.initial_turn is not None
        assert model.initial_turn.question.question_id == model.initial_turn.answer.question_id
        assert model.initial_turn.question.decision_key == model.initial_turn.answer.decision_key


@pytest.mark.ac("AC-INTAKE-11")
@pytest.mark.ac("AC-INTAKE-12")
@pytest.mark.ac("AC-INTAKE-13")
@pytest.mark.ac("AC-INTAKE-15")
def test_public_contracts_require_active_only_dry_run_basis() -> None:
    text = _public_contract_text()

    assert "active-only projection" in text
    assert "Первая редакция `prd.md` не пишется напрямую" in text
    assert "private candidate" in text
    assert "active PRD gate" in text
    assert "продуктовой правке" in text
    assert "dry-run basis" in text
    assert "downstream gates аннулируются" in text


@pytest.mark.ac("AC-INTAKE-05")
@pytest.mark.ac("AC-INTAKE-14")
@pytest.mark.ac("AC-INTAKE-16")
def test_public_contracts_reject_fail_open_and_removed_surfaces() -> None:
    text = _public_contract_text()

    assert "Чат разрешён только чтобы восстановить первый ответ после bootstrap-сбоя" in text
    assert "Не продолжай интервью из памяти чата" in text
    assert "schema v3" in text
    assert "С какой продуктовой задачей работаем?" in text

    forbidden = (
        "intake_plan",
        "service profile",
        "профиль сервиса",
        "parent_decision_key",
        "lineage_id",
        "С каким сервисом работаем?",
        "automatic second PRD",
        "старый UAT gate",
        "deferred scopes",
        "полный Q&A",
        "полную историю ответов",
        "полной истории ответов",
        "истории ответов",
        "список отложенных scope",
        "отложенных scope",
        "intake-review",
    )
    for phrase in forbidden:
        assert phrase not in text


@pytest.mark.ac("AC-CORRECTION-08")
@pytest.mark.ac("AC-CORRECTION-09")
@pytest.mark.ac("AC-CORRECTION-10")
@pytest.mark.ac("AC-CORRECTION-11")
def test_public_contracts_define_generic_correction_backtrack_route() -> None:
    text = _public_contract_text()

    required = (
        "Старый `answer_id` бери из active-only projection текущего scope",
        "Исправить можно любой ранее активный ответ в этом scope",
        "обычный supersede текущего active answer",
        "отдельный вопрос для разрешения конфликта",
        "Уже отвеченный пункт не возвращается в `open`",
        "structured JSON",
        "без traceback",
        "без private paths",
        "один вопрос или одно действие",
        "Для продуктовых решений без отдельного поля используй `confirmed_decisions` "
        "или `rules_and_branches`",
        "не придумывай поля вроде `conversation_ownership`",
    )
    for phrase in required:
        assert phrase in text


def test_public_contracts_define_boundary_value_shapes_and_original_request_reuse() -> None:
    text = _public_contract_text()

    required = (
        "Даже для одного пункта передавай массив",
        "не создавай для него `intake-question`",
        "не означает, что текущий вопрос потерян",
    )
    for phrase in required:
        assert phrase in text


@pytest.mark.ac("AC-CORRECTION-09")
@pytest.mark.ac("AC-CORRECTION-10")
@pytest.mark.ac("AC-CORRECTION-11")
def test_public_contracts_forbid_correction_overreach_wording() -> None:
    text = _public_contract_text()

    forbidden = (
        "fixed questionnaire",
        "service profile",
        "профиль сервиса",
        "semantic dedupe",
        "parent/lineage/graph",
        "new public CLI command",
        "полную историю ответов",
        "superseded answers пользователю",
    )
    for phrase in forbidden:
        assert phrase not in text
