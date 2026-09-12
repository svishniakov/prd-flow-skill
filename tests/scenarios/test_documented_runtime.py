from __future__ import annotations

import argparse
import io
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from prd_flow.cli import build_parser, main
from prd_flow.contracts import DocumentBasis, ProductBoundaryRegister, RoleName, SessionState
from prd_flow.paths import RuntimeEnvironmentError, check_runtime_environment
from prd_flow.role_runtime import build_role_packet

CONTRACT = Path("references/runtime-contract.md")


def _language_command(tmp_path, command, *args, payload=None):
    return subprocess.run(
        [
            str(Path.cwd() / ".venv/bin/python"),
            "-I",
            "-B",
            "-m",
            "prd_flow",
            command,
            "--private-root",
            str(tmp_path / "private"),
            *args,
        ],
        input=json.dumps(payload) if payload is not None else "",
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
    )


def _create_language_session(tmp_path, prd_id, language):
    payload = {
        "session_id": f"session-{prd_id}",
        "prd_id": prd_id,
        "document_ref": str(tmp_path / f"{prd_id}.md"),
        "initial_request": "Document confirmed product behavior.",
    }
    if language is not None:
        payload["language"] = language
    result = _language_command(tmp_path, "session-create", payload=payload)
    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["state_saved"] is True
    return tmp_path / "private" / "sessions" / prd_id / "state.json"


@pytest.mark.parametrize("language", ["ru", "en", "ar", None])
def test_intake_status_restores_language_without_writing_state(tmp_path, language):
    state_path = _create_language_session(tmp_path, "language-prd", language)
    before = state_path.read_bytes()
    for _ in range(2):
        result = _language_command(tmp_path, "intake-status", "--prd-id", "language-prd")
        assert result.returncode == 0, result.stdout
        assert result.stderr == ""
        report = json.loads(result.stdout)
        assert report["language"] == (language or "ru")
        assert set(report) == {
            "status",
            "language",
            "control_state",
            "active_projection",
            "canonical_sources",
        }
        assert report["status"] == "ok"
        assert state_path.read_bytes() == before
        packet = build_role_packet(
            role=RoleName.AI_SLOPS_HUNTER,
            goal="Synthetic language handoff contract check",
            language=report["language"],
            prd_text="# PRD",
            basis=DocumentBasis(
                document_revision=1, document_hash="sha256:" + "a" * 64, source_versions={}
            ),
            boundary_register=ProductBoundaryRegister(original_request="Synthetic PRD"),
        )
        assert packet.language == (language or "ru")


def test_intake_status_selects_language_by_prd_id(tmp_path):
    paths = {lang: _create_language_session(tmp_path, f"prd-{lang}", lang) for lang in ("en", "ar")}
    before = {lang: path.read_bytes() for lang, path in paths.items()}
    for lang in ("ar", "en", "ar"):
        result = _language_command(tmp_path, "intake-status", "--prd-id", f"prd-{lang}")
        assert result.returncode == 0, result.stdout
        assert json.loads(result.stdout)["language"] == lang
    assert {lang: path.read_bytes() for lang, path in paths.items()} == before


@pytest.mark.parametrize("corrupt", [False, True])
def test_intake_status_language_does_not_replace_load_errors(tmp_path, corrupt):
    if corrupt:
        state_path = _create_language_session(tmp_path, "broken", "ar")
        state_path.write_text("{invalid", encoding="utf-8")
    result = _language_command(tmp_path, "intake-status", "--prd-id", "broken")
    assert result.returncode == 1
    assert result.stderr == ""
    report = json.loads(result.stdout)
    assert report["code"] == ("SESSION_STATE_CORRUPT" if corrupt else "SESSION_STATE_MISSING")
    assert "language" not in report
    assert str(tmp_path) not in result.stdout


def _example(text: str, filename: str) -> dict:
    section = text.split(f"### {filename}\n", 1)[1]
    block = re.search(r"```json\n(.*?)\n```", section, re.DOTALL)
    assert block is not None
    return json.loads(block.group(1))


def test_documented_command_table_matches_parser() -> None:
    text = CONTRACT.read_text(encoding="utf-8")
    invocations = re.findall(r"^\| `([^`]+)` \|", text, re.MULTILINE)
    parser = build_parser()
    subparsers = next(
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    )

    assert {shlex.split(command)[0] for command in invocations} == set(subparsers.choices)
    for invocation in invocations:
        tokens = shlex.split(invocation)
        parser.parse_args(tokens)
        if tokens[0] != "route-entry":
            parser.parse_args(tokens + ["--private-root", "/private/example"])
    parser.parse_args(["sync-canonical-sources", "--force"])


@pytest.mark.parametrize("symlinked", [False, True])
def test_documented_bootstrap_runs_without_package_manager(tmp_path, symlinked) -> None:
    text = CONTRACT.read_text(encoding="utf-8")
    skill_root = Path.cwd()
    if symlinked:
        link = tmp_path / "installed skill"
        link.symlink_to(skill_root, target_is_directory=True)
        skill_root = link
    replacements = {
        "<skill-root>": str(skill_root),
        "<scratch>": str(tmp_path),
        "<prd-id>": "contract-prd",
        "<session-id>": "contract-session",
        "<private-prd-path>": str(tmp_path / "private" / "prd.md"),
    }
    for token, value in replacements.items():
        text = text.replace(token, value)
    for name in ("session.json", "question.json", "answer.json", "dry-run.json"):
        (tmp_path / name).write_text(json.dumps(_example(text, name)), encoding="utf-8")
    sources = {
        "pages": {
            name: {"version": "1", "markdown": f"# {name}"}
            for name in ("prd_template", "product_areas", "metric_tree")
        }
    }
    (tmp_path / "sources.json").write_text(json.dumps(sources), encoding="utf-8")
    subprocess.run(
        [
            str(skill_root / ".venv/bin/python"),
            "-I",
            "-B",
            "-m",
            "prd_flow",
            "configure",
            "--private-root",
            str(tmp_path / "private"),
        ],
        input=json.dumps(
            {"source_urls": {name: f"https://example.test/{name}" for name in sources["pages"]}}
        ),
        text=True,
        capture_output=True,
        check=True,
    )
    (tmp_path / "candidate.md").write_text("# PRD\n\nConfirmed request handling.\n")
    # A product repository must not shadow the installed skill or supply its Python packages.
    (tmp_path / "prd_flow.py").write_text("raise RuntimeError('project import leaked')\n")
    env = {
        **os.environ,
        "PATH": "",
        "PYTHONPATH": str(tmp_path),
        "UV_CACHE_DIR": str(tmp_path / "unused-uv-cache"),
    }
    blocks = re.findall(r"```bash\n(.*?)\n```", text, re.DOTALL)
    commands = [line for block in blocks[1:] for line in block.splitlines() if line]
    reports = []
    for command in commands:
        tokens = shlex.split(command)
        stdin = ""
        if "<" in tokens:
            index = tokens.index("<")
            stdin = Path(tokens[index + 1]).read_text(encoding="utf-8")
            tokens = tokens[:index]
        result = subprocess.run(
            tokens + ["--private-root", str(tmp_path / "private")],
            input=stdin,
            cwd=tmp_path,
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        assert result.stderr == ""
        report = json.loads(result.stdout)
        assert report["status"] == "ok"
        reports.append(report)

    assert reports[0]["ready_for_intake"] is True
    assert reports[1]["state_saved"] is True
    assert reports[-1]["dry_run_status"] == "passed"
    state_path = tmp_path / "private" / "sessions" / "contract-prd" / "state.json"
    state = SessionState.model_validate_json(state_path.read_text(encoding="utf-8"))
    assert (
        state.intake_answers[0].answer_text
        == _example(text, "answer.json")["answer"]["answer_text"]
    )
    assert state.boundary_register.rules_and_branches
    assert Path(state.document_ref).read_text() == (tmp_path / "candidate.md").read_text()
    assert not (tmp_path / "unused-uv-cache").exists()
    assert not (tmp_path / ".venv").exists()
    assert not (tmp_path / "__pycache__").exists()


def test_runtime_probe_does_not_spawn_processes(monkeypatch) -> None:
    def unexpected_process(*args, **kwargs):
        pytest.fail("An installed-runtime check must not spawn another process")

    monkeypatch.setattr(subprocess, "run", unexpected_process)
    monkeypatch.setenv("PATH", "")
    check_runtime_environment(Path.cwd())


def test_runtime_probe_rejects_another_environment(tmp_path) -> None:
    with pytest.raises(RuntimeEnvironmentError, match="installed skill interpreter"):
        check_runtime_environment(tmp_path)


@pytest.mark.parametrize("malformation", ["wrapper", "invalid-json", "conflict"])
def test_invalid_question_preserves_state_without_traceback(
    tmp_path, monkeypatch, capsys, malformation
) -> None:
    text = CONTRACT.read_text(encoding="utf-8")
    session = _example(text, "session.json")
    session.update(session_id="session-1", prd_id="prd-1", document_ref=str(tmp_path / "prd.md"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(session)))
    private_args = ["--private-root", str(tmp_path / "private")]
    assert main(["session-create", *private_args]) == 0
    capsys.readouterr()
    for command in ("configure", "sync-canonical-sources"):
        subprocess.run(
            [
                str(Path.cwd() / ".venv/bin/python"),
                "-I",
                "-B",
                "-m",
                "prd_flow",
                command,
                *private_args,
                *(["--prd-id", "prd-1"] if command.startswith("sync") else []),
            ],
            input="{}",
            text=True,
            capture_output=True,
            check=True,
        )
    question = _example(text, "question.json")
    question_file = tmp_path / "question.json"
    question_file.write_text(json.dumps(question), encoding="utf-8")
    args = ["intake-question", *private_args, "--prd-id", "prd-1", "--file", str(question_file)]
    if malformation == "conflict":
        assert main(args) == 0
        capsys.readouterr()
        question["question_id"] = "q-2"
        question["decision_key"] = "another-decision"
        question_file.write_text(json.dumps(question), encoding="utf-8")
    else:
        content = (
            "{invalid" if malformation == "invalid-json" else json.dumps({"question": question})
        )
        question_file.write_text(content, encoding="utf-8")
    state_path = tmp_path / "private" / "sessions" / "prd-1" / "state.json"
    before = state_path.read_bytes()

    assert main(args) == 1

    captured = capsys.readouterr()
    report = json.loads(captured.out)
    expected = (
        "INTAKE_QUESTION_CONFLICT"
        if malformation == "conflict"
        else "INTAKE_QUESTION_PAYLOAD_INVALID"
    )
    assert report["code"] == expected
    assert captured.err == ""
    assert str(tmp_path) not in captured.out
    assert state_path.read_bytes() == before
