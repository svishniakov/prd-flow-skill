from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from prd_flow.cli import EntryScenario, build_parser, detect_entry_scenario
from prd_flow.paths import prepared_runtime_command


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


@pytest.mark.ac("AC-ENTRY-04")
def test_route_entry_command_reports_sync_without_starting_review() -> None:
    result = subprocess.run(
        [
            "uv",
            "run",
            "--project",
            str(Path.cwd()),
            "--no-sync",
            "--no-python-downloads",
            "python",
            "-m",
            "prd_flow",
            "route-entry",
        ],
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
        [
            "uv",
            "run",
            "--project",
            str(Path.cwd()),
            "--no-sync",
            "--no-python-downloads",
            "python",
            "-m",
            "prd_flow",
            "route-entry",
        ],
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
    result = subprocess.run(command, cwd=tmp_path, check=True, capture_output=True, text=True)

    assert json.loads(result.stdout)["status"] == "ok"


@pytest.mark.ac("AC-ENTRY-01")
def test_runtime_command_runs_from_symlinked_skill(tmp_path) -> None:
    link = tmp_path / "skill-link"
    link.symlink_to(Path.cwd(), target_is_directory=True)

    result = subprocess.run(
        prepared_runtime_command(link, "pre-check"),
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
        "initialize-prd",
        "check-template",
        "save-prd",
        "record-check",
        "next-action",
        "prepare-publication",
        "record-publication",
    }
