from __future__ import annotations

import re
from pathlib import Path

import pytest

PUBLIC_PATHS = ["SKILL.md", "README.md", "agents", "references", "src"]
STALE_TOKENS = [
    '"doctor"',
    "show-runtime-command",
    "show-setup-command",
    "RoleName.DOCUMENTER",
    "RoleName.PRODUCT_MANAGER",
    "agents/documenter.md",
    "agents/product-manager.md",
    "agents/template-checker.md",
    "market-researcher",
]

FROZEN_ACCEPTANCE_CRITERIA = frozenset(
    {
        "AC-AGENT-01",
        "AC-AGENT-02",
        "AC-AGENT-03",
        "AC-AGENT-04",
        "AC-AGENT-05",
        "AC-AGENT-06",
        "AC-ENTRY-01",
        "AC-ENTRY-02",
        "AC-ENTRY-03",
        "AC-ENTRY-04",
        "AC-FLOW-01",
        "AC-FLOW-02",
        "AC-FLOW-03",
        "AC-FLOW-04",
        "AC-FLOW-05",
        "AC-FLOW-06",
        "AC-FLOW-07",
        "AC-FLOW-08",
        "AC-FLOW-09",
        "AC-LANG-01",
        "AC-LANG-02",
        "AC-LANG-03",
        "AC-LANG-04",
        "AC-SRC-01",
        "AC-SRC-02",
        "AC-SRC-03",
        "AC-SRC-04",
        "AC-SRC-05",
        "AC-SRC-06",
        "AC-SRC-07",
        "AC-SRC-08",
        "AC-STATE-01",
        "AC-STATE-02",
        "AC-STATE-03",
        "AC-STATE-04",
        "AC-STATE-05",
    }
)


@pytest.mark.ac("AC-STATE-04")
def test_required_runtime_resources_exist() -> None:
    root = Path.cwd()
    required = [
        "src/prd_flow/contracts.py",
        "src/prd_flow/cli.py",
        "src/prd_flow/state_machine.py",
        "src/prd_flow/role_runtime.py",
        "src/prd_flow/template_checker.py",
        "src/prd_flow/publication.py",
        "tests/unit/test_stage1_contracts.py",
        "tests/unit/test_stage3_state_machine.py",
    ]

    assert all((root / path).exists() for path in required)


@pytest.mark.ac("AC-STATE-04")
@pytest.mark.ac("AC-AGENT-06")
def test_runtime_files_do_not_reference_removed_runtime_surfaces() -> None:
    text = "\n".join(_public_texts())

    for token in STALE_TOKENS:
        assert token not in text


def test_all_36_acceptance_criteria_have_test_markers() -> None:
    spec_text = (Path.cwd() / "docs" / "design" / "prd-flow-v2.md").read_text(encoding="utf-8")
    expected = set(re.findall(r"`(AC-[A-Z]+-\d{2})`", spec_text))
    test_text = "\n".join(
        path.read_text(encoding="utf-8") for path in Path.cwd().glob("tests/**/*.py")
    )
    marked = set(re.findall(r'pytest\.mark\.ac\("(AC-[A-Z]+-\d{2})"\)', test_text))

    assert expected == set(FROZEN_ACCEPTANCE_CRITERIA)
    assert marked >= FROZEN_ACCEPTANCE_CRITERIA


def _public_texts() -> list[str]:
    root = Path.cwd()
    texts: list[str] = []
    for public_path in PUBLIC_PATHS:
        path = root / public_path
        if path.is_file():
            texts.append(path.read_text(encoding="utf-8"))
            continue
        for child in path.rglob("*"):
            if "__pycache__" in child.parts or child.suffix == ".pyc":
                continue
            if child.is_file():
                texts.append(child.read_text(encoding="utf-8"))
    return texts
