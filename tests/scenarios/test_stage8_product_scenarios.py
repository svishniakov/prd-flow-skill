from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from prd_flow.paths import prepared_runtime_command


def _run(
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


def _run_result(
    command: str,
    *,
    private_root: Path,
    stdin: str = "",
    args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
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


def _write_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _session_payload(tmp_path: Path, *, initial_turn: dict | None = None) -> str:
    payload = {
        "session_id": "session-1",
        "prd_id": "prd-1",
        "document_ref": str(tmp_path / "prd.md"),
        "initial_request": "Need a safer deposit flow",
        "source_versions": {},
    }
    if initial_turn is not None:
        payload["initial_turn"] = initial_turn
    return json.dumps(payload)


def _turn(
    *,
    question_id: str,
    answer_id: str,
    decision_key: str,
    question_text: str,
    answer_text: str,
    topic: str = "audience_problem_outcome",
    changed_fields: list[str] | None = None,
    boundary_updates: dict[str, object] | None = None,
    scope_boundary_decision: dict[str, object] | None = None,
) -> dict:
    changed_fields = list(changed_fields or ["audience"])
    boundary_updates = dict(boundary_updates or {"audience": "Adult players"})
    question = {
        "question_id": question_id,
        "topic": topic,
        "decision_key": decision_key,
        "context": "context",
        "decision": "capture the next product boundary",
        "reason": "the product boundary still needs clarification",
        "question_text": question_text,
        "changed_boundary_fields": changed_fields,
    }
    answer = {
        "answer_id": answer_id,
        "question_id": question_id,
        "topic": topic,
        "decision_key": decision_key,
        "answer_text": answer_text,
        "normalized_answer": answer_text,
        "changed_boundary_fields": changed_fields,
        "boundary_updates": boundary_updates,
    }
    if scope_boundary_decision is not None:
        answer["scope_boundary_decision"] = scope_boundary_decision
    return {
        "question": question,
        "answer": answer,
        "boundary_updates": boundary_updates,
    }


@pytest.mark.ac("AC-FLOW-01")
def test_cashier_and_kyc_pending_remains_dependency(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(
            tmp_path,
            initial_turn=_turn(
                question_id="q-1",
                answer_id="a-1",
                decision_key="cashier-kyc",
                question_text="Should cashier and KYC be handled together?",
                answer_text="Cashier stays first; KYC remains a dependency.",
                boundary_updates={"audience": "Cashier users"},
                scope_boundary_decision={
                    "scope_id": "scope-1",
                    "decision": "dependency_only",
                    "details": "KYC remains an external dependency",
                },
            ),
        ),
    )

    report = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["control_state"]["intake_status"] == "dry_run"
    assert report["active_projection"]["scope"]["status"] == "active"
    assert report["active_projection"]["scope_boundary_decisions"][0]["decision"] == (
        "dependency_only"
    )


@pytest.mark.ac("AC-FLOW-02")
def test_two_independent_features_enter_awaiting_scope_choice(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run(
        "session-create",
        private_root=private_root,
        stdin=_session_payload(
            tmp_path,
            initial_turn=_turn(
                question_id="q-1",
                answer_id="a-1",
                decision_key="split-scope",
                question_text="Do we need two independent features?",
                answer_text="Yes, split them.",
                boundary_updates={"audience": "Adult players"},
                scope_boundary_decision={
                    "scope_id": "scope-2",
                    "decision": "separate_scope",
                    "details": "Independent feature requires its own scope",
                },
            ),
        ),
    )

    report = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["control_state"]["intake_status"] == "awaiting_scope_choice"
    assert report["active_projection"]["scope"]["scope_id"] == "scope-1"
    assert report["active_projection"]["scope_boundary_decisions"] == []


@pytest.mark.ac("AC-FLOW-03")
def test_already_answered_reuses_active_answer_and_advances(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    first_question = {
        "question_id": "q-1",
        "topic": "metrics",
        "decision_key": "primary-kpi",
        "context": "context",
        "decision": "capture the primary KPI once",
        "reason": "need the primary KPI once",
        "question_text": "Which primary KPI should this PRD move?",
        "changed_boundary_fields": ["confirmed_decisions"],
    }
    first_answer = {
        "answer_id": "a-1",
        "question_id": "q-1",
        "topic": "metrics",
        "decision_key": "primary-kpi",
        "answer_text": "Primary KPI is deposit conversion.",
        "normalized_answer": "Primary KPI is deposit conversion.",
        "changed_boundary_fields": ["confirmed_decisions"],
        "boundary_updates": {"confirmed_decisions": ["Primary KPI is deposit conversion"]},
    }
    second_question = {
        "question_id": "q-2",
        "topic": "scope",
        "decision_key": "cashier-details",
        "context": "context",
        "decision": "capture the next product boundary",
        "reason": "we already have the first answer but need a new decision",
        "question_text": "What cashier detail should the PRD now cover?",
        "changed_boundary_fields": ["audience"],
    }

    _run(
        "intake-question",
        private_root=private_root,
        args=[
            "--prd-id",
            "prd-1",
            "--file",
            str(_write_json(tmp_path / "q1.json", first_question)),
        ],
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=[
            "--prd-id",
            "prd-1",
            "--file",
            str(_write_json(tmp_path / "a1.json", first_answer)),
        ],
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=[
            "--prd-id",
            "prd-1",
            "--file",
            str(_write_json(tmp_path / "q2.json", second_question)),
        ],
    )
    report = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["control_state"]["intake_status"] == "in_progress"
    assert report["control_state"]["current_question_id"] == "q-2"
    assert report["control_state"]["current_decision_key"] == "cashier-details"
    assert report["active_projection"]["questionnaire_items"][0]["decision_key"] == (
        "primary-kpi"
    )
    assert report["active_projection"]["answer_records"][0]["answer_text"] == (
        "Primary KPI is deposit conversion."
    )
    assert report["active_projection"]["answer_records"][0]["answer_id"] == "a-1"


@pytest.mark.ac("AC-FLOW-04")
def test_capture_gap_without_saved_answer_keeps_snapshot_history(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    candidate_file = tmp_path / "candidate.md"
    candidate_file.write_text("# PRD\n\nDraft candidate\n", encoding="utf-8")

    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))
    _run(
        "prd-dry-run",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(candidate_file)],
        stdin=json.dumps(
            {
                "pm_result": {
                    "status": "failed",
                    "gaps": ["What exact cashier gap needs to be captured?"],
                },
                "questionnaire_items": [
                    {
                        "question_id": "q-2",
                        "decision_key": "cashier-gap",
                        "scope_id": "scope-1",
                        "intent": "Track the gap",
                        "status": "open",
                        "ask_count": 0,
                        "question_text": "What exact cashier gap needs to be captured?",
                    }
                ],
            }
        ),
    )

    report = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["control_state"]["dry_run_status"] == "failed"
    assert report["control_state"]["current_question_id"] is None
    assert report["active_projection"]["questionnaire_items"] == []
    assert report["active_projection"]["answer_records"] == []
    assert report["active_projection"]["input_context_snapshot"]["original_request"] == (
        "Need a safer deposit flow"
    )
    state_path = private_root / "sessions" / "prd-1" / "state.json"
    assert "What exact cashier gap needs to be captured?" in state_path.read_text(
        encoding="utf-8"
    )

    gap_question = _write_json(
        tmp_path / "gap-followup.json",
        {
            "question_id": "q-3",
            "topic": "scope",
            "decision_key": "cashier-gap",
            "context": "context",
            "decision": "capture the missing detail",
            "reason": "the gap is now concrete",
            "question_text": "What exact cashier gap needs to be captured?",
            "changed_boundary_fields": ["audience"],
        },
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(gap_question)],
    )
    followup = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])
    assert followup["control_state"]["current_question_id"] == "q-3"


@pytest.mark.ac("AC-FLOW-05")
def test_two_failed_clarifications_replace_broad_item_without_blocking(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    _run("session-create", private_root=private_root, stdin=_session_payload(tmp_path))

    first_question = _write_json(
        tmp_path / "broad-q1.json",
        {
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "clarification",
            "context": "context",
            "decision": "capture the first product boundary",
            "reason": "the first pass is intentionally broad",
            "question_text": "What should the PRD cover?",
            "changed_boundary_fields": ["audience"],
        },
    )
    first_answer = _write_json(
        tmp_path / "broad-a1.json",
        {
            "answer_id": "a-1",
            "question_id": "q-1",
            "topic": "audience_problem_outcome",
            "decision_key": "clarification",
            "answer_text": "Adult players need a safer deposit flow.",
            "normalized_answer": "Adult players need a safer deposit flow.",
            "changed_boundary_fields": ["audience"],
            "boundary_updates": {"audience": "Adult players"},
        },
    )
    second_question = _write_json(
        tmp_path / "broad-q2.json",
        {
            "question_id": "q-2",
            "topic": "audience_problem_outcome",
            "decision_key": "clarification",
            "context": "context",
            "decision": "capture the same boundary more precisely",
            "reason": "the first clarification stayed too broad",
            "question_text": "Which adult players and which cashier flow are in scope?",
            "changed_boundary_fields": ["audience"],
        },
    )
    snapshot_items = [
        {
            "question_id": "q-1",
            "decision_key": "clarification",
            "scope_id": "scope-1",
            "intent": "capture the first product boundary",
            "status": "replaced",
            "ask_count": 2,
            "question_text": "What should the PRD cover?",
            "answer_id": "a-2",
        },
        {
            "question_id": "q-3",
            "decision_key": "exact-scope",
            "scope_id": "scope-1",
            "intent": "capture the refined boundary",
            "status": "open",
            "ask_count": 0,
            "question_text": "What exact cashier flow must the PRD include?",
        },
        {
            "question_id": "q-4",
            "decision_key": "exact-rules",
            "scope_id": "scope-1",
            "intent": "capture a precise follow-up",
            "status": "open",
            "ask_count": 0,
            "question_text": "What exact cashier rule must be explicit?",
        },
    ]
    second_answer = _write_json(
        tmp_path / "broad-a2.json",
        {
            "answer": {
                "answer_id": "a-2",
                "question_id": "q-2",
                "topic": "audience_problem_outcome",
                "decision_key": "clarification",
                "answer_text": "Adult players who need a cashier-friendly deposit flow.",
                "normalized_answer": "Adult players who need a cashier-friendly deposit flow.",
                "changed_boundary_fields": ["audience"],
                "boundary_updates": {"audience": "Adult players"},
                "supersedes_answer_id": "a-1",
            },
            "questionnaire_items": snapshot_items,
        },
    )
    third_question = _write_json(
        tmp_path / "exact-q3.json",
        {
            "question_id": "q-3",
            "topic": "audience_problem_outcome",
            "decision_key": "exact-scope",
            "context": "context",
            "decision": "capture the refined boundary",
            "reason": "the broad item is now precise enough",
            "question_text": "What exact cashier flow must the PRD include?",
            "changed_boundary_fields": ["audience"],
        },
    )

    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(first_question)],
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(first_answer)],
    )
    _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(second_question)],
    )
    _run(
        "intake-answer",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(second_answer)],
    )
    report = _run(
        "intake-question",
        private_root=private_root,
        args=["--prd-id", "prd-1", "--file", str(third_question)],
    )

    status = _run("intake-status", private_root=private_root, args=["--prd-id", "prd-1"])

    assert report["status"] == "ok"
    assert status["control_state"]["current_question_id"] == "q-3"
    assert status["active_projection"]["questionnaire_items"] == []
    assert status["active_projection"]["answer_records"][0]["answer_id"] == "a-2"
    persisted = json.loads(
        (private_root / "sessions" / "prd-1" / "state.json").read_text(encoding="utf-8")
    )
    broad_item = next(
        item for item in persisted["questionnaire_items"] if item["decision_key"] == "clarification"
    )
    assert broad_item["status"] == "replaced"
    assert broad_item["ask_count"] == 2
