"""Public source intake contract, using isolated CLI processes and synthetic storage."""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NAMES = ("prd_template", "product_areas", "metric_tree")


def run(private, command, payload=None, *args):
    return subprocess.run(
        [
            str(ROOT / ".venv/bin/python"),
            "-I",
            "-B",
            "-m",
            "prd_flow",
            command,
            "--private-root",
            str(private),
            *args,
        ],
        input=json.dumps(payload or {}),
        text=True,
        capture_output=True,
        cwd=private.parent,
    )


def ok(private, command, payload=None, *args):
    result = run(private, command, payload, *args)
    assert result.returncode == 0, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def create(private, prd="prd-1", **fields):
    return ok(
        private,
        "session-create",
        {
            "session_id": prd,
            "prd_id": prd,
            "document_ref": str(private.parent / f"{prd}.md"),
            "initial_request": "Add inbound Messenger",
            **fields,
        },
    )


def configure(private, **fields):
    return ok(
        private,
        "configure",
        {
            "source_urls": {name: f"https://example.test/{name}" for name in NAMES},
            **fields,
        },
    )


def responses(version="1", text="source"):
    return {
        "versions": {name: {"version": version} for name in NAMES},
        "pages": {name: {"version": version, "markdown": f"# {name}\n{text}"} for name in NAMES},
    }


def question():
    return {
        "question_id": "q-1",
        "topic": "audience_problem_outcome",
        "decision_key": "audience",
        "context": "Known request",
        "decision": "Audience",
        "reason": "Clarify audience",
        "question_text": "Who uses this?",
        "changed_boundary_fields": ["audience"],
    }


def answer():
    return {
        "answer_id": "a-1",
        "question_id": "q-1",
        "topic": "audience_problem_outcome",
        "decision_key": "audience",
        "answer_text": "Support agents",
        "normalized_answer": "Support agents",
        "changed_boundary_fields": ["audience"],
        "boundary_updates": {"audience": "Support agents"},
    }


def state_path(private, prd="prd-1"):
    return private / "sessions" / prd / "state.json"


@pytest.mark.parametrize("command", ["intake-question", "intake-answer", "prd-dry-run"])
def test_sources_gate_before_mutation(tmp_path, command):
    private = tmp_path / "private"
    create(private)
    path = tmp_path / "input.json"
    path.write_text(
        json.dumps(
            question()
            if command == "intake-question"
            else {"question": question(), "answer": answer()}
        )
    )
    before = state_path(private).read_bytes()
    result = run(
        private,
        command,
        {"pm_result": {"status": "passed", "gaps": []}},
        "--prd-id",
        "prd-1",
        "--file",
        str(path),
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["code"] == "CANONICAL_SOURCES_REQUIRED"
    assert state_path(private).read_bytes() == before


def test_targeted_sync_and_public_readback(tmp_path):
    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    report = ok(private, "intake-status", None, "--prd-id", "prd-1")["canonical_sources"]
    assert report["sources_processed"]
    for name in NAMES:
        assert report["sources"][name]["markdown"] == f"# {name}\nsource"


def test_builtin_template_public_cli(tmp_path):
    private = tmp_path / "private"
    ok(private, "configure", {})
    result = ok(private, "sync-canonical-sources", {})
    assert result["summary"]["results"]["prd_template"]["status"] == "built-in"


def status(private, prd="prd-1"):
    return ok(private, "intake-status", None, "--prd-id", prd)["canonical_sources"]


def files(private):
    return {
        str(path.relative_to(private)): path.read_bytes()
        for path in private.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"versions": {name: {"version": "2"} for name in NAMES}},
        {"pages": {"prd_template": {"version": "1"}}},
        {"versions": []},
        [1],
        {"unknown": True},
    ],
)
def test_incomplete_sync_has_no_writes(tmp_path, payload):
    private = tmp_path / "private"
    create(private)
    configure(private)
    before = files(private)
    result = run(private, "sync-canonical-sources", payload, "--prd-id", "prd-1")
    assert result.returncode == 1
    assert result.stderr == ""
    assert json.loads(result.stdout)["code"] == "CANONICAL_SYNC_PAYLOAD_INVALID"
    assert files(private) == before


@pytest.mark.parametrize("corrupt", [False, True])
def test_invalid_target_never_writes_cache(tmp_path, corrupt):
    private = tmp_path / "private"
    create(private)
    configure(private)
    if corrupt:
        state_path(private).write_text("{broken")
    before = files(private)
    result = run(
        private,
        "sync-canonical-sources",
        responses(),
        "--prd-id",
        "prd-1" if corrupt else "missing",
    )
    assert result.returncode == 1
    assert result.stderr == ""
    assert json.loads(result.stdout)["code"] == (
        "SESSION_STATE_CORRUPT" if corrupt else "SESSION_STATE_MISSING"
    )
    assert files(private) == before


def test_global_sync_and_unchanged_binding_are_session_specific(tmp_path):
    private = tmp_path / "private"
    create(private)
    create(private, "prd-2")
    configure(private)
    before = {prd: state_path(private, prd).read_bytes() for prd in ("prd-1", "prd-2")}
    ok(private, "sync-canonical-sources", responses())
    assert all(state_path(private, prd).read_bytes() == data for prd, data in before.items())
    unbound = status(private)
    assert not unbound["sources_processed"]
    assert all(
        item["markdown"] and item["session_binding"] is None for item in unbound["sources"].values()
    )
    result = ok(
        private,
        "sync-canonical-sources",
        {"versions": responses()["versions"]},
        "--prd-id",
        "prd-1",
    )
    assert all(item["status"] == "unchanged" for item in result["summary"]["results"].values())
    saved = json.loads(state_path(private).read_text())
    old = json.loads(before["prd-1"])
    for field in ("stage", "next_action", "intake_status", "current_question_id", "product_scopes"):
        assert saved[field] == old[field]
    assert saved["source_versions"] == dict.fromkeys(NAMES, "1")
    assert state_path(private, "prd-2").read_bytes() == before["prd-2"]
    ok(private, "sync-canonical-sources", responses("2", "new"))
    report = status(private)
    assert not report["sources_processed"]
    assert all(
        item["stale"] and item["markdown"].endswith("source") for item in report["sources"].values()
    )


@pytest.mark.parametrize("with_cache", [False, True])
@pytest.mark.parametrize("connection_skipped", [False, True])
def test_unavailable_sources_and_confirmations_are_independent(
    tmp_path, with_cache, connection_skipped
):
    private = tmp_path / "private"
    create(private, initial_turn={"question": question(), "answer": answer()})
    configure(private)
    if with_cache:
        ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    before = json.loads(state_path(private).read_text())
    if connection_skipped:
        configure(private, atlassian_skipped=True)
        payload = {}
    else:
        payload = {
            "versions": {name: {"available": False, "error": "secret raw error"} for name in NAMES}
        }
    result = ok(private, "sync-canonical-sources", payload, "--prd-id", "prd-1")
    readiness = result["summary"]["readiness"]
    assert set(readiness) == {
        "prd_template_available",
        "product_areas_available",
        "metric_tree_available",
        "all_sources_available",
    }
    assert readiness["all_sources_available"] is with_cache
    report = status(private)
    assert report["sources_processed"]
    for name, item in report["sources"].items():
        assert item["session_binding"]["configured_url"] == f"https://example.test/{name}"
        if with_cache:
            assert item["session_binding"]["outcome"] == "unavailable"
            assert item["markdown"].endswith("source") and item["reason"]
        elif name == "prd_template":
            assert item["session_binding"]["outcome"] == "built-in"
            assert "Критерии приёмки" in item["markdown"]
        else:
            assert item["session_binding"]["outcome"] == "unavailable"
            assert item["markdown"] is None and item["reason"]
    after = json.loads(state_path(private).read_text())
    for field in (
        "metric",
        "product_area_confirmed",
        "boundary_register",
        "answer_records",
        "intake_answers",
        "input_context_snapshot",
    ):
        assert before[field] == after[field]
    assert "secret raw error" not in json.dumps(report)


def test_explicit_skips_remove_versions_and_read_builtin(tmp_path):
    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    ok(private, "configure", {})
    ok(private, "sync-canonical-sources", {}, "--prd-id", "prd-1")
    report = status(private)
    assert report["sources_processed"]
    assert report["sources"]["prd_template"]["session_binding"]["outcome"] == "built-in"
    for name in NAMES[1:]:
        assert report["sources"][name]["session_binding"]["outcome"] == "skipped"
    assert json.loads(state_path(private).read_text())["source_versions"] == {
        "prd_template": "builtin-prd-template-v2"
    }


def test_missing_and_corrupt_configuration_are_not_skips(tmp_path):
    private = tmp_path / "private"
    create(private)
    report = status(private)
    assert report["configuration_status"] == "missing" and report["next_action"] == "configure"
    assert not (private / "config.json").exists()
    result = run(private, "sync-canonical-sources", {}, "--prd-id", "prd-1")
    assert json.loads(result.stdout)["code"] == "CANONICAL_CONFIG_REQUIRED"
    (private / "config.json").write_text("{broken")
    before = files(private)
    result = run(private, "intake-status", None, "--prd-id", "prd-1")
    assert json.loads(result.stdout)["code"] == "CANONICAL_CONFIG_CORRUPT"
    assert not result.stderr and files(private) == before


@pytest.mark.parametrize("name", NAMES)
def test_url_change_does_not_reuse_old_cache_even_with_same_version(tmp_path, name):
    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    urls = {key: f"https://example.test/{key}" for key in NAMES}
    urls[name] += "-B"
    configure(private, source_urls=urls)
    report = status(private)
    assert not report["sources_processed"]
    assert report["sources"][name]["stale"]
    assert report["sources"][name]["markdown"].endswith("source")
    assert report["sources"][name]["current_identity"] is None
    before = files(private)
    result = run(
        private,
        "sync-canonical-sources",
        {"versions": responses()["versions"]},
        "--prd-id",
        "prd-1",
    )
    assert result.returncode == 1 and files(private) == before
    path = tmp_path / "question.json"
    path.write_text(json.dumps(question()))
    for command in ("intake-question", "prd-dry-run"):
        result = run(
            private,
            command,
            {"pm_result": {"status": "passed", "gaps": []}},
            "--prd-id",
            "prd-1",
            "--file",
            str(path),
        )
        assert json.loads(result.stdout)["code"] == "CANONICAL_SOURCES_REQUIRED"
    payload = {"versions": responses()["versions"]}
    payload["versions"][name] = {"available": False}
    ok(private, "sync-canonical-sources", payload, "--prd-id", "prd-1")
    item = status(private)["sources"][name]
    assert item["session_binding"]["configured_url"] == urls[name]
    assert item["session_binding"]["outcome"] == (
        "built-in" if name == "prd_template" else "unavailable"
    )
    assert item["markdown"] is None or item["markdown"].splitlines()[-1] != "source"


@pytest.mark.parametrize("damage", ["missing", "invalid-utf8", "changed-content"])
def test_promised_snapshot_must_be_readable_and_intact(tmp_path, damage):
    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    binding = status(private)["sources"]["product_areas"]["session_binding"]
    path = private / "snapshots" / f"{binding['snapshot_id']}.md"
    if damage == "missing":
        path.unlink()
    else:
        path.write_bytes(b"\xff" if damage == "invalid-utf8" else b"corrupted")
    assert not status(private)["sources_processed"]
    payload = {"versions": responses()["versions"]}
    payload["versions"]["product_areas"] = {"available": False}
    ok(private, "sync-canonical-sources", payload, "--prd-id", "prd-1")
    assert status(private)["sources_processed"]
    assert status(private)["sources"]["product_areas"]["markdown"] is None


def test_legacy_pending_answer_correction_and_replay_survive_without_sources(tmp_path):
    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    path = tmp_path / "turn.json"
    path.write_text(json.dumps(question()))
    ok(private, "intake-question", None, "--prd-id", "prd-1", "--file", str(path))
    legacy = json.loads(state_path(private).read_text())
    del legacy["canonical_source_bindings"]
    state_path(private).write_text(json.dumps(legacy))
    path.write_text(json.dumps({"answer": answer()}))
    result = ok(private, "intake-answer", None, "--prd-id", "prd-1", "--file", str(path))
    assert result["next_action"] == "sync-canonical-sources"
    ok(private, "intake-answer", None, "--prd-id", "prd-1", "--file", str(path))
    corrected = answer() | {
        "answer_id": "a-2",
        "supersedes_answer_id": "a-1",
        "answer_text": "Sales agents",
        "normalized_answer": "Sales agents",
        "boundary_updates": {"audience": "Sales agents"},
    }
    path.write_text(json.dumps({"answer": corrected}))
    ok(private, "intake-answer", None, "--prd-id", "prd-1", "--file", str(path))
    before = ok(private, "intake-status", None, "--prd-id", "prd-1")["active_projection"]
    assert before["decisions"]["audience"]["value"] == "Sales agents"
    state_before = json.loads(state_path(private).read_text())
    ok(
        private,
        "sync-canonical-sources",
        {"versions": responses()["versions"]},
        "--prd-id",
        "prd-1",
    )
    after = ok(private, "intake-status", None, "--prd-id", "prd-1")["active_projection"]
    assert after == before
    saved = json.loads(state_path(private).read_text())
    for field in ("intake_answers", "answer_records", "product_scopes", "input_context_snapshot"):
        assert saved[field] == state_before[field]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("same_version", [False, True])
def test_changed_source_invalidates_dry_run_but_noop_preserves_it(tmp_path, name, same_version):
    private = tmp_path / "private"
    create(private, initial_turn={"question": question(), "answer": answer()})
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    candidate = tmp_path / "candidate.md"
    candidate.write_text("# PRD\nSupport agents handle inbound messages.\n")
    ok(
        private,
        "prd-dry-run",
        {"pm_result": {"status": "passed", "gaps": []}},
        "--prd-id",
        "prd-1",
        "--file",
        str(candidate),
    )
    before = json.loads(state_path(private).read_text())
    for payload, flags in [(responses(), ["--force"]), ({"versions": responses()["versions"]}, [])]:
        ok(private, "sync-canonical-sources", payload, "--prd-id", "prd-1", *flags)
        assert (
            json.loads(state_path(private).read_text())["dry_run_result"]
            == before["dry_run_result"]
        )
    changed = responses()
    changed["pages"][name] = {"version": "1" if same_version else "2", "markdown": "Changed rules"}
    ok(private, "sync-canonical-sources", changed, "--prd-id", "prd-1", "--force")
    saved = json.loads(state_path(private).read_text())
    assert saved["dry_run_result"] is None
    assert saved["answer_records"] == before["answer_records"]
    assert saved["intake_answers"] == before["intake_answers"]
    assert saved["publication_approval"] is None
    ok(
        private,
        "prd-dry-run",
        {"pm_result": {"status": "passed", "gaps": []}},
        "--prd-id",
        "prd-1",
        "--file",
        str(candidate),
    )
    assert (
        json.loads(state_path(private).read_text())["dry_run_result"]["context_hash"]
        != (before["dry_run_result"]["context_hash"])
    )


def test_failed_session_write_reports_cache_success_and_retry_binds_unchanged(tmp_path):
    private = tmp_path / "private"
    create(private)
    configure(private)
    session_dir = state_path(private).parent
    before = state_path(private).read_bytes()
    session_dir.chmod(0o500)
    try:
        result = run(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    finally:
        session_dir.chmod(0o700)
    assert result.returncode == 1 and not result.stderr
    report = json.loads(result.stdout)
    assert report["code"] == "CANONICAL_BINDING_STORAGE_FAILED"
    assert report["details"] == {"cache_updated": True, "session_bound": False}
    assert state_path(private).read_bytes() == before
    result = ok(
        private,
        "sync-canonical-sources",
        {"versions": responses()["versions"]},
        "--prd-id",
        "prd-1",
    )
    assert all(item["status"] == "unchanged" for item in result["summary"]["results"].values())
    assert status(private)["sources_processed"]


def test_binding_preserves_pending_question_and_rejects_forged_input(tmp_path):
    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    path = tmp_path / "question.json"
    path.write_text(json.dumps(question()))
    ok(private, "intake-question", None, "--prd-id", "prd-1", "--file", str(path))
    before = json.loads(state_path(private).read_text())
    before.pop("canonical_source_bindings")
    state_path(private).write_text(json.dumps(before))
    ok(private, "sync-canonical-sources", responses("2"), "--prd-id", "prd-1")
    after = json.loads(state_path(private).read_text())
    for field in (
        "stage",
        "next_action",
        "intake_status",
        "current_question_id",
        "intake_questions",
        "boundary_register",
    ):
        assert after[field] == before[field]
    saved = files(private)
    result = run(
        private, "sync-canonical-sources", {"canonical_source_bindings": {}}, "--prd-id", "prd-1"
    )
    assert json.loads(result.stdout)["code"] == "CANONICAL_SYNC_PAYLOAD_INVALID"
    assert files(private) == saved


def test_binding_basis_ignores_reason_and_available_cached_outcome(tmp_path):
    from prd_flow.contracts import SessionState
    from prd_flow.state_machine import bind_canonical_sources, build_dry_run_generation_packet

    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    state = SessionState.model_validate_json(state_path(private).read_text())
    before = build_dry_run_generation_packet(state, candidate_hash="sha256:" + "a" * 64)
    bindings = {
        name: item.model_copy(update={"outcome": "unavailable", "reason": "Offline"})
        for name, item in state.canonical_source_bindings.items()
    }
    changed = bind_canonical_sources(state, bindings)
    after = build_dry_run_generation_packet(changed, candidate_hash="sha256:" + "a" * 64)
    assert before.context_hash == after.context_hash
    assert before.projection_hash == after.projection_hash


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("with_cache", [False, True])
def test_normal_sync_rejects_contradictory_versions_before_writes(tmp_path, name, with_cache):
    private = tmp_path / "private"
    create(private)
    configure(private)
    if with_cache:
        ok(private, "sync-canonical-sources", responses("2"))
    payload = responses()
    payload["versions"][name]["version"] = "2"
    before = files(private)
    result = run(private, "sync-canonical-sources", payload, "--prd-id", "prd-1")
    assert result.returncode == 1
    assert not result.stderr
    assert json.loads(result.stdout)["code"] == "CANONICAL_SYNC_PAYLOAD_INVALID"
    assert files(private) == before
    assert not status(private)["sources_processed"]


@pytest.mark.parametrize("version", ["", " \t\n"])
def test_config_empty_snapshot_version_returns_safe_error(tmp_path, version):
    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    config_path = private / "config.json"
    config = json.loads(config_path.read_text())
    config["sources"]["metric_tree"]["remote_version"] = version
    config_path.write_text(json.dumps(config))
    before = files(private)
    result = run(private, "intake-status", None, "--prd-id", "prd-1")
    assert result.returncode == 1
    assert not result.stderr
    assert json.loads(result.stdout)["code"] == "CANONICAL_CONFIG_CORRUPT"
    assert files(private) == before


def test_force_sync_ignores_version_comparison(tmp_path):
    private = tmp_path / "private"
    create(private)
    configure(private)
    payload = responses()
    payload["versions"]["metric_tree"]["version"] = "2"
    result = ok(private, "sync-canonical-sources", payload, "--prd-id", "prd-1", "--force")
    assert result["sources_processed"]
    assert status(private)["sources"]["metric_tree"]["session_binding"]["remote_version"] == "1"


@pytest.mark.parametrize("part", ["versions", "pages"])
def test_blank_response_version_is_rejected_before_writes(tmp_path, part):
    private = tmp_path / "private"
    create(private)
    configure(private)
    payload = responses()
    payload[part]["metric_tree"]["version"] = " \t"
    before = files(private)
    result = run(private, "sync-canonical-sources", payload, "--prd-id", "prd-1")
    assert result.returncode == 1 and not result.stderr
    assert json.loads(result.stdout)["code"] == "CANONICAL_SYNC_PAYLOAD_INVALID"
    assert files(private) == before


@pytest.mark.parametrize("name", NAMES[1:])
def test_skipped_catalog_with_snapshot_returns_safe_config_error(tmp_path, name):
    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    config_path = private / "config.json"
    config = json.loads(config_path.read_text())
    config["sources"][name].update(skipped=True, url=None)
    config_path.write_text(json.dumps(config))
    before = files(private)
    result = run(private, "intake-status", None, "--prd-id", "prd-1")
    assert result.returncode == 1
    assert not result.stderr
    assert json.loads(result.stdout)["code"] == "CANONICAL_CONFIG_CORRUPT"
    assert files(private) == before


@pytest.mark.parametrize("damage", ["broken-json", "semantic", "bad-utf8"])
def test_configure_recovers_corruption_and_preserves_session_answers(tmp_path, damage):
    private = tmp_path / "private"
    create(private, initial_turn={"question": question(), "answer": answer()})
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    before = state_path(private).read_bytes()
    config_path = private / "config.json"
    if damage == "semantic":
        config = json.loads(config_path.read_text())
        config["sources"]["metric_tree"]["remote_version"] = ""
        config_path.write_text(json.dumps(config))
    else:
        config_path.write_bytes(b"{broken" if damage == "broken-json" else b"\xff")
    configure(private)
    assert state_path(private).read_bytes() == before
    report = status(private)
    assert report["configuration_status"] == "configured"
    assert not report["sources_processed"]
    assert all(item["current_identity"] is None for item in report["sources"].values())
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    report = status(private)
    assert report["sources_processed"]
    assert all(item["markdown"].endswith("source") for item in report["sources"].values())
    assert state_path(private).read_bytes() == before


def test_configure_preserves_valid_snapshots_and_publication_targets(tmp_path):
    private = tmp_path / "private"
    create(private)
    configure(private)
    ok(private, "sync-canonical-sources", responses(), "--prd-id", "prd-1")
    config_path = private / "config.json"
    config = json.loads(config_path.read_text())
    config["publication_targets"] = {"prd-1": "synthetic-target"}
    config_path.write_text(json.dumps(config))
    configure(private)
    assert json.loads(config_path.read_text()) == config
    assert status(private)["sources_processed"]


def test_configure_does_not_mask_previous_config_read_permission_failure(tmp_path):
    private = tmp_path / "private"
    configure(private)
    config_path = private / "config.json"
    before = config_path.read_bytes()
    config_path.chmod(0)
    try:
        result = run(private, "configure", {"atlassian_skipped": True})
    finally:
        config_path.chmod(0o600)
    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    assert config_path.read_bytes() == before
