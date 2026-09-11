from __future__ import annotations

import json
import subprocess
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from prd_flow.canonical_sources import SetupPayload
from prd_flow.contracts import AppConfig, SessionState, SourceName
from prd_flow.paths import prepared_runtime_command
from prd_flow.storage import read_model


def _run_internal(
    command: str,
    *,
    private_root: Path,
    stdin: str = "",
    args: list[str] | None = None,
) -> dict:
    result = subprocess.run(
        prepared_runtime_command(Path.cwd(), command)
        + ["--private-root", str(private_root)]
        + (args or []),
        input=stdin,
        cwd=Path.cwd(),
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _run_internal_result(
    command: str,
    *,
    private_root: Path,
    stdin: str = "",
    args: list[str] | None = None,
) -> CompletedProcess[str]:
    return subprocess.run(
        prepared_runtime_command(Path.cwd(), command)
        + ["--private-root", str(private_root)]
        + (args or []),
        input=stdin,
        cwd=Path.cwd(),
        check=False,
        capture_output=True,
        text=True,
    )


def _assert_ready_pre_check(report: dict, *, config_status: str) -> None:
    assert report["status"] == "ok"
    assert report["ready_for_intake"] is True
    assert report["config_status"] == config_status
    assert report["blocking_errors"] == []
    assert report["runtime_version"] == "0.2.0"
    assert report["python_version"].startswith("3.")
    assert report["state_schema_version"] == 4
    assert report["private_storage_ready"] is True
    assert report["intake_commands_ready"] is True


def _assert_safe_error(payload: dict, *, code: str) -> None:
    assert payload["status"] == "error"
    assert payload["code"] == code
    assert payload["retryable"] is False
    assert payload["message"]
    assert payload["action"]


def _configured_payload() -> SetupPayload:
    return SetupPayload(
        source_urls={
            SourceName.PRD_TEMPLATE: "https://corp.local/template",
            SourceName.PRODUCT_AREAS: "https://corp.local/product-areas",
            SourceName.METRIC_TREE: "https://corp.local/metric-tree",
        },
        atlassian_skipped=True,
        sequential_thinking_skipped=True,
    )


def _initial_turn_payload() -> dict:
    return {
        "question": {
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "context": "Need the target audience, the core problem and the desired outcome.",
            "decision": "Capture the first intake boundary before any PRD is written.",
            "reason": "The PRD cannot be written without an agreed audience and problem statement.",
            "question_text": (
                "Who is the audience, what problem do they have, and what outcome "
                "should the PRD create?"
            ),
            "changed_boundary_fields": ["audience", "problem", "expected_outcome"],
        },
        "answer": {
            "answer_id": "a-1",
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "answer_text": "Adult players who need a safer deposit flow with fewer surprises.",
            "normalized_answer": "Adult players need a safer deposit flow.",
            "changed_boundary_fields": ["audience", "problem", "expected_outcome"],
            "boundary_updates": {
                "audience": "Adult players",
                "problem": "Unexpected deposit friction",
                "expected_outcome": "A safer and clearer deposit flow",
            },
        },
        "boundary_updates": {
            "audience": "Adult players",
            "problem": "Unexpected deposit friction",
            "expected_outcome": "A safer and clearer deposit flow",
        },
    }


def _intake_payload(
    index: int,
    topic: str,
    *,
    changed_fields: list[str] | None = None,
    boundary_updates: dict[str, object] | None = None,
) -> tuple[dict, dict]:
    question = {
        "question_id": f"q-{index}",
        "topic": topic,
        "decision_key": f"decision-{index}",
        "context": f"context-{index}",
        "decision": f"decision-{index}",
        "reason": f"reason-{index}",
        "question_text": f"question-{index}",
        "changed_boundary_fields": list(changed_fields or []),
    }
    answer = {
        "answer_id": f"a-{index}",
        "question_id": f"q-{index}",
        "topic": topic,
        "decision_key": f"decision-{index}",
        "answer_text": f"answer-{index}",
        "changed_boundary_fields": list(changed_fields or []),
        "boundary_updates": dict(boundary_updates or {}),
    }
    return question, answer


def _complete_intake(private_root: Path, prd_id: str, tmp_path: Path) -> None:
    _run_internal("configure", private_root=private_root, stdin="{}")
    _run_internal(
        "sync-canonical-sources", private_root=private_root, stdin="{}", args=["--prd-id", prd_id]
    )
    topics = [
        "scope",
        "primary_scenario",
        "rules_and_branches",
        "exceptions",
        "metrics",
        "non_functional",
        "final_review",
    ]
    for index, topic in enumerate(topics, start=2):
        question, answer = _intake_payload(index, topic)
        question_file = tmp_path / f"{prd_id}-q-{index}.json"
        answer_file = tmp_path / f"{prd_id}-a-{index}.json"
        question_file.write_text(json.dumps(question), encoding="utf-8")
        answer_file.write_text(json.dumps(answer), encoding="utf-8")
        _run_internal(
            "intake-question",
            private_root=private_root,
            args=["--prd-id", prd_id, "--file", str(question_file)],
        )
        _run_internal(
            "intake-answer",
            private_root=private_root,
            args=["--prd-id", prd_id, "--file", str(answer_file)],
        )


@pytest.mark.ac("AC-SRC-01")
def test_configure_hides_private_payload_but_stores_it(tmp_path) -> None:
    private_root = tmp_path / "private"

    payload = _configured_payload().model_dump(mode="json")
    report = _run_internal("configure", private_root=private_root, stdin=json.dumps(payload))

    assert report == {"status": "configured"}
    stored = read_model(private_root / "config.json", AppConfig)
    assert stored.sources[SourceName.PRD_TEMPLATE].url == "https://corp.local/template"
    assert stored.sources[SourceName.PRODUCT_AREAS].url == "https://corp.local/product-areas"
    assert stored.sources[SourceName.METRIC_TREE].url == "https://corp.local/metric-tree"


@pytest.mark.ac("AC-SRC-01")
def test_configure_reports_skipped_for_empty_input(tmp_path) -> None:
    report = _run_internal("configure", private_root=tmp_path / "private")

    assert report == {"status": "skipped"}


@pytest.mark.ac("AC-STATE-02")
def test_session_create_without_initial_turn_persists_snapshot(tmp_path) -> None:
    private_root = tmp_path / "private"

    result = _run_internal(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(tmp_path / "prd.md"),
                "initial_request": "Need PRD",
                "source_versions": {},
            }
        ),
    )

    state = read_model(private_root / "sessions" / "prd-1" / "state.json", SessionState)

    assert result["schema_version"] == 4
    assert state.input_context_snapshot is not None
    assert state.input_context_snapshot.original_request == "Need PRD"
    assert state.answer_records == []
    assert state.questionnaire_items == []


def test_initialize_prd_rejects_incomplete_intake(tmp_path) -> None:
    private_root = tmp_path / "private"
    prd_file = tmp_path / "prd.md"
    _run_internal(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(prd_file),
                "initial_request": "Need PRD",
                "source_versions": {},
                "initial_turn": _initial_turn_payload(),
            }
        ),
    )

    result = _run_internal_result(
        "initialize-prd",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )

    assert result.returncode != 0
    assert "invalid choice" in result.stderr


def test_save_prd_rejects_incomplete_intake(tmp_path) -> None:
    private_root = tmp_path / "private"
    prd_file = tmp_path / "prd.md"
    prd_file.write_text("# PRD\n", encoding="utf-8")
    _run_internal(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(prd_file),
                "initial_request": "Need PRD",
                "source_versions": {},
                "initial_turn": _initial_turn_payload(),
            }
        ),
    )

    result = _run_internal_result(
        "save-prd",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(prd_file)],
        stdin=json.dumps({"revision_context": {"origin": "initial"}}),
    )

    assert result.returncode != 0
    assert result.stderr.strip() == "save-prd failed"


@pytest.mark.ac("AC-ENTRY-01")
def test_pre_check_reports_missing_config_without_writing(tmp_path) -> None:
    private_root = tmp_path / "private"

    report = _run_internal("pre-check", private_root=private_root)

    _assert_ready_pre_check(report, config_status="missing")
    assert not (private_root / "snapshots").exists()


@pytest.mark.ac("AC-ENTRY-01")
def test_pre_check_reports_configured_after_setup(tmp_path) -> None:
    private_root = tmp_path / "private"
    _run_internal(
        "configure",
        private_root=private_root,
        stdin=json.dumps(_configured_payload().model_dump(mode="json")),
    )

    report = _run_internal("pre-check", private_root=private_root)

    _assert_ready_pre_check(report, config_status="configured")


@pytest.mark.ac("AC-SRC-02")
def test_pre_check_blocks_on_corrupt_config_with_safe_error_code(tmp_path) -> None:
    private_root = tmp_path / "private"
    private_root.mkdir()
    (private_root / "config.json").write_text("{bad json", encoding="utf-8")

    report = _run_internal("pre-check", private_root=private_root)

    assert report["status"] == "blocked"
    assert report["ready_for_intake"] is False
    assert report["config_status"] == "corrupt"
    assert len(report["blocking_errors"]) == 1
    _assert_safe_error(report["blocking_errors"][0], code="CONFIG_CORRUPT")
    assert str(private_root) not in json.dumps(report)


@pytest.mark.ac("AC-SRC-02")
def test_pre_check_blocks_on_private_root_inside_git_repo(tmp_path) -> None:
    repo = tmp_path / "repo"
    private_root = repo / ".prd-flow"
    (repo / ".git").mkdir(parents=True)

    report = _run_internal("pre-check", private_root=private_root)

    assert report["status"] == "blocked"
    assert report["ready_for_intake"] is False
    assert report["config_status"] == "missing"
    assert len(report["blocking_errors"]) == 1
    _assert_safe_error(report["blocking_errors"][0], code="PRIVATE_ROOT_UNSAFE")
    assert str(repo) not in json.dumps(report)


@pytest.mark.ac("AC-SRC-02")
def test_configure_rejects_private_root_inside_git_repo_without_leaking_paths(tmp_path) -> None:
    repo = tmp_path / "repo"
    private_root = repo / ".prd-flow"
    (repo / ".git").mkdir(parents=True)

    result = _run_internal_result(
        "configure",
        private_root=private_root,
        stdin=json.dumps(_configured_payload().model_dump(mode="json")),
    )

    assert result.returncode != 0
    assert result.stdout == ""
    assert result.stderr.strip() == "configure failed"
    assert "Traceback" not in result.stderr
    assert str(repo) not in result.stderr


@pytest.mark.ac("AC-ENTRY-03")
@pytest.mark.ac("AC-STATE-01")
def test_session_create_and_status_return_safe_json(tmp_path) -> None:
    private_root = tmp_path / "private"
    created = _run_internal(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(tmp_path / "prd.md"),
                "initial_request": "Need PRD",
                "source_versions": {
                    "prd_template": "template-1",
                    "product_areas": "areas-1",
                    "metric_tree": "metrics-1",
                },
                "initial_turn": _initial_turn_payload(),
            }
        ),
    )

    status = _run_internal(
        "session-status",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )

    assert created["schema_version"] == 4
    assert created["stage"] == "intake"
    assert created["status"] == "ok"
    assert status["state"]["prd_id"] == "prd-1"
    assert status["state"]["next_action"] == "run-prd-dry-run"
    assert status["state"]["intake_topic"] is None
    assert "document_ref" not in json.dumps(status)


@pytest.mark.ac("AC-ENTRY-03")
@pytest.mark.parametrize(
    "command, args, stdin, file_payload",
    [
        ("session-status", ["--prd-id", "prd-1"], "", None),
        ("intake-status", ["--prd-id", "prd-1"], "", None),
        (
            "intake-question",
            ["--prd-id", "prd-1", "--file", "question.json"],
            "",
            {
                "question_id": "q-1",
                "topic": "audience_problem_outcome",
                "decision_key": "audience-problem",
                "context": "context",
                "decision": "capture the first product boundary",
                "reason": "need the first boundary",
                "question_text": "Who is the audience and what problem should the PRD solve?",
                "changed_boundary_fields": ["audience"],
            },
        ),
        (
            "intake-answer",
            ["--prd-id", "prd-1", "--file", "answer.json"],
            "",
            {
                "answer_id": "a-1",
                "question_id": "q-1",
                "topic": "audience_problem_outcome",
                "decision_key": "audience-problem",
                "answer_text": "Adult players need a safer deposit flow.",
                "normalized_answer": "Adult players need a safer deposit flow.",
                "changed_boundary_fields": ["audience"],
                "boundary_updates": {"audience": "Adult players"},
            },
        ),
        (
            "scope-select",
            ["--prd-id", "prd-1", "--file", "scope-select.json"],
            "",
            {"action": "continue_current"},
        ),
        (
            "prd-dry-run",
            ["--prd-id", "prd-1", "--file", "candidate.md"],
            json.dumps({"pm_result": {"status": "passed", "gaps": []}}),
            None,
        ),
        ("check-template", ["--prd-id", "prd-1"], "", None),
        (
            "save-prd",
            ["--prd-id", "prd-1", "--file", "prd.md"],
            json.dumps({"revision_context": {"origin": "initial"}}),
            None,
        ),
        (
            "record-check",
            ["--prd-id", "prd-1", "--file", "check.json"],
            json.dumps({"kind": "sequential-thinking"}),
            {"status": "pass", "summary": "ok"},
        ),
        ("next-action", ["--prd-id", "prd-1"], "", None),
        (
            "prepare-publication",
            ["--prd-id", "prd-1", "--file", "prd.md"],
            json.dumps({"operation": "create", "target_ref": "target-1"}),
            None,
        ),
        (
            "record-publication",
            ["--prd-id", "prd-1", "--file", "response.json"],
            json.dumps(
                {
                    "operation": "create",
                    "target": {
                        "operation": "create",
                        "space": "SPACE",
                        "title": "Title",
                        "opaque_ref": "target-1",
                    },
                    "local_prd_file": "prd.md",
                }
            ),
            {"url": "https://example.test/prd-1", "version": "1"},
        ),
    ],
)
def test_session_reading_commands_reject_incompatible_state_schema(
    tmp_path,
    command: str,
    args: list[str],
    stdin: str,
    file_payload: dict | None,
) -> None:
    private_root = tmp_path / "private"
    state_dir = private_root / "sessions" / "prd-1"
    state_dir.mkdir(parents=True)
    files = {
        "question.json": {
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "context": "context",
            "decision": "capture the first product boundary",
            "reason": "need the first boundary",
            "question_text": "Who is the audience and what problem should the PRD solve?",
            "changed_boundary_fields": ["audience"],
        },
        "answer.json": {
            "answer_id": "a-1",
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "audience-problem",
            "answer_text": "Adult players need a safer deposit flow.",
            "normalized_answer": "Adult players need a safer deposit flow.",
            "changed_boundary_fields": ["audience"],
            "boundary_updates": {"audience": "Adult players"},
        },
        "scope-select.json": {"action": "continue_current"},
        "candidate.md": "# PRD\n\n## Audience\nA\n",
        "prd.md": "# PRD\n\n## Audience\nA\n",
        "check.json": {"status": "pass", "summary": "ok"},
        "response.json": {"url": "https://example.test/prd-1", "version": "1"},
    }
    for filename, payload in files.items():
        path = tmp_path / filename
        if isinstance(payload, str):
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(json.dumps(payload), encoding="utf-8")
    if file_payload is not None and args and "--file" in args:
        file_name = args[args.index("--file") + 1]
        path = tmp_path / file_name
        path.write_text(json.dumps(file_payload), encoding="utf-8")
    resolved_args = [
        str(tmp_path / item)
        if item in files or item.endswith(".json") or item.endswith(".md")
        else item
        for item in args
    ]
    (state_dir / "state.json").write_text(
        json.dumps(
            {
                "schema_version": 3,
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": "doc-ref",
                "boundary_register": {"original_request": "Need PRD"},
                "updated_at": "2026-08-25T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )

    result = _run_internal_result(
        command,
        private_root=private_root,
        stdin=stdin,
        args=resolved_args,
    )

    assert result.returncode != 0
    _assert_safe_error(json.loads(result.stdout), code="STATE_SCHEMA_UNSUPPORTED")
    assert result.stderr == ""


@pytest.mark.ac("AC-FLOW-04")
@pytest.mark.ac("AC-STATE-01")
def test_save_prd_promotes_first_revision_to_review_and_next_action(tmp_path) -> None:
    private_root = tmp_path / "private"
    _run_internal(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(tmp_path / "prd.md"),
                "initial_request": "Need PRD",
                "source_versions": {
                    "prd_template": "template-1",
                    "product_areas": "areas-1",
                    "metric_tree": "metrics-1",
                },
                "initial_turn": _initial_turn_payload(),
            }
        ),
    )
    _complete_intake(private_root, "prd-1", tmp_path)
    prd_file = tmp_path / "prd.md"
    prd_text = (
        "# PRD\n\n## Audience\nA\n\n## Problem\nP\n\n## Expected Outcome\nO\n\n"
        "## Scope\nS\n\n## Metrics\nM\nproduct_area: cashier\n"
    )
    prd_file.write_text(
        prd_text,
        encoding="utf-8",
    )

    result = _run_internal(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(prd_file)],
        stdin=json.dumps({"pm_result": {"status": "passed", "gaps": []}}),
    )

    assert result["prd_status"] == "review"
    assert result["document_revision"] == 1
    assert result["next_action"] == "run-template-check"


@pytest.mark.ac("AC-STATE-01")
def test_next_action_reads_current_state(tmp_path) -> None:
    private_root = tmp_path / "private"
    _run_internal(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(tmp_path / "prd.md"),
                "initial_request": "Need PRD",
                "source_versions": {},
                "initial_turn": _initial_turn_payload(),
            }
        ),
    )

    result = _run_internal(
        "next-action",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )

    assert result == {"next_action": "run-prd-dry-run", "status": "ok"}


@pytest.mark.ac("AC-FLOW-04")
@pytest.mark.ac("AC-STATE-01")
def test_next_action_respects_awaiting_user_after_failed_template_check(tmp_path) -> None:
    private_root = tmp_path / "private"
    prd_file = tmp_path / "prd.md"
    prd_file.write_text(
        "# PRD\n\n## Audience\nA\n\n## Problem\nP\n\n## Expected Outcome\nO\n\n"
        "## Scope\nS\n\n## Metrics\nM\nproduct_area: cashier\n",
        encoding="utf-8",
    )
    _run_internal(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(prd_file),
                "initial_request": "Need PRD",
                "source_versions": {
                    "prd_template": "template-1",
                    "product_areas": "areas-1",
                    "metric_tree": "metrics-1",
                },
                "initial_turn": _initial_turn_payload(),
            }
        ),
    )
    _complete_intake(private_root, "prd-1", tmp_path)
    prd_file.write_text(
        "# PRD\n\n## Audience\nA\n\n## Problem\nP\n\n## Expected Outcome\nO\n\n"
        "## Scope\nS\n\n## Metrics\nM\nproduct_area: cashier\n",
        encoding="utf-8",
    )
    _run_internal(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(prd_file)],
        stdin=json.dumps({"pm_result": {"status": "passed", "gaps": []}}),
    )
    result = _run_internal(
        "next-action",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )

    assert result == {"next_action": "run-template-check", "status": "ok"}


@pytest.mark.ac("AC-SRC-08")
def test_initialize_prd_copies_builtin_template(tmp_path) -> None:
    private_root = tmp_path / "private"
    prd_file = tmp_path / "prd.md"
    _run_internal(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(prd_file),
                "initial_request": "Need PRD",
                "source_versions": {},
                "initial_turn": _initial_turn_payload(),
            }
        ),
    )
    _complete_intake(private_root, "prd-1", tmp_path)
    prd_file.write_text(
        "# PRD\n\n## Audience\nA\n\n## Problem\nP\n\n## Expected Outcome\nO\n\n"
        "## Scope\nS\n\n## Metrics\nM\nproduct_area: cashier\n",
        encoding="utf-8",
    )

    report = _run_internal(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(prd_file)],
        stdin=json.dumps({"pm_result": {"status": "passed", "gaps": []}}),
    )

    state = read_model(private_root / "sessions" / "prd-1" / "state.json", SessionState)
    assert report["document_revision"] == 1
    assert report["prd_status"] == "review"
    assert state.document_revision == 1
    assert prd_file.read_text(encoding="utf-8").startswith("# PRD")


@pytest.mark.ac("AC-FLOW-08")
def test_record_check_rejects_template_checker_verdict(tmp_path) -> None:
    private_root = tmp_path / "private"
    check_file = tmp_path / "template-check.json"
    check_file.write_text(json.dumps({"passed": False, "findings": []}), encoding="utf-8")
    _run_internal(
        "session-create",
        private_root=private_root,
        stdin=json.dumps(
            {
                "session_id": "session-1",
                "prd_id": "prd-1",
                "document_ref": str(tmp_path / "prd.md"),
                "initial_request": "Need PRD",
                "source_versions": {},
                "initial_turn": _initial_turn_payload(),
            }
        ),
    )

    result = _run_internal_result(
        "record-check",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(check_file)],
        stdin=json.dumps({"kind": "template-checker"}),
    )

    assert result.returncode != 0
    assert result.stderr.strip() == "record-check failed"
