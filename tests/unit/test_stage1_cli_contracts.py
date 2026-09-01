from __future__ import annotations

import json
import subprocess
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from prd_flow.canonical_sources import SetupPayload, load_builtin_template
from prd_flow.contracts import AppConfig, SourceName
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
def test_session_create_rejects_missing_initial_turn(tmp_path) -> None:
    private_root = tmp_path / "private"

    result = _run_internal_result(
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

    assert result.returncode != 0
    assert "initial_turn" in result.stderr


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
    assert "completed intake" in result.stderr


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
    assert "completed intake" in result.stderr


@pytest.mark.ac("AC-ENTRY-01")
def test_pre_check_reports_missing_config_without_writing(tmp_path) -> None:
    private_root = tmp_path / "private"

    report = _run_internal("pre-check", private_root=private_root)

    assert report == {
        "status": "ok",
        "ready_for_intake": True,
        "config_status": "missing",
        "blocking_errors": [],
    }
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

    assert report == {
        "status": "ok",
        "ready_for_intake": True,
        "config_status": "configured",
        "blocking_errors": [],
    }


@pytest.mark.ac("AC-SRC-02")
def test_pre_check_blocks_on_corrupt_config_with_safe_error_code(tmp_path) -> None:
    private_root = tmp_path / "private"
    private_root.mkdir()
    (private_root / "config.json").write_text("{bad json", encoding="utf-8")

    report = _run_internal("pre-check", private_root=private_root)

    assert report["status"] == "blocked"
    assert report["ready_for_intake"] is False
    assert report["config_status"] == "corrupt"
    assert report["blocking_errors"] == [
        {
            "code": "CONFIG_CORRUPT",
            "message": "Private configuration is corrupted and must be recreated.",
        }
    ]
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
    assert report["blocking_errors"] == [
        {
            "code": "PRIVATE_ROOT_UNSAFE",
            "message": "Private storage must be outside the repository.",
        }
    ]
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

    assert created["schema_version"] == 3
    assert created["stage"] == "intake"
    assert status["state"]["prd_id"] == "prd-1"
    assert status["state"]["next_action"] == "ask-user"
    assert status["state"]["intake_topic"] == "scope"
    assert "document_ref" not in json.dumps(status)


@pytest.mark.ac("AC-ENTRY-03")
def test_session_status_rejects_incompatible_state_schema(tmp_path) -> None:
    private_root = tmp_path / "private"
    state_dir = private_root / "sessions" / "prd-1"
    state_dir.mkdir(parents=True)
    (state_dir / "state.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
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
        "session-status",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )

    assert result.returncode != 0
    assert json.loads(result.stdout) == {"code": "STATE_SCHEMA_UNSUPPORTED", "status": "error"}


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
        "save-prd",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(prd_file)],
        stdin=json.dumps(
                {
                    "revision_context": {"origin": "initial"},
                    "metric": {
                        "formulation": "Conversion",
                        "measurement_method": "ratio",
                        "source": "custom",
                    "state": "proposed",
                },
                "product_area": "cashier",
                "product_area_confirmed": False,
            }
        ),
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

    assert result == {"next_action": "ask-user", "status": "ok"}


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
    _run_internal(
        "initialize-prd",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )
    prd_file.write_text(
        "# PRD\n\n## Audience\nA\n\n## Problem\nP\n\n## Expected Outcome\nO\n\n"
        "## Scope\nS\n\n## Metrics\nM\nproduct_area: cashier\n",
        encoding="utf-8",
    )
    _run_internal(
        "save-prd",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(prd_file)],
        stdin=json.dumps(
            {
                "revision_context": {"origin": "initial"},
                "metric": {
                    "formulation": "Conversion",
                    "measurement_method": "ratio",
                    "source": "custom",
                    "state": "confirmed",
                },
                "product_area": "cashier",
                "product_area_confirmed": True,
            }
        ),
    )
    recorded = _run_internal(
        "check-template",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )
    result = _run_internal(
        "next-action",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )

    assert recorded["passed"] is False
    assert result == {"next_action": "ask-user", "status": "ok"}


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

    report = _run_internal(
        "initialize-prd",
        private_root=private_root,
        args=["--prd-id", "prd-1"],
    )

    assert prd_file.read_text(encoding="utf-8") == load_builtin_template(Path.cwd())
    assert report["template_snapshot_id"] == "builtin-prd-template-v2"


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
    assert "template-checker" in result.stderr
