from __future__ import annotations

import os
import shutil
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

from platformdirs import user_data_dir


class PathSafetyError(ValueError):
    pass


class RuntimeEnvironmentError(RuntimeError):
    pass


def skill_root_from_file(file: str | Path) -> Path:
    path = Path(file).resolve()
    if path.name == "SKILL.md":
        return path.parent
    for parent in [path, *path.parents]:
        if (parent / "SKILL.md").is_file() and (parent / "pyproject.toml").is_file():
            return parent
    raise PathSafetyError(f"cannot find skill root from {file}")


def default_private_root(app_name: str = "prd-flow") -> Path:
    return Path(user_data_dir(app_name, appauthor=False))


def git_ancestor(path: Path) -> Path | None:
    resolved = path.resolve() if path.exists() else path.absolute()
    candidates = [resolved, *resolved.parents]
    for candidate in candidates:
        if (candidate / ".git").exists():
            return candidate
    return None


def ensure_outside_git_repo(path: Path) -> Path:
    target = path.expanduser().absolute()
    ancestor = git_ancestor(target)
    if ancestor is not None:
        raise PathSafetyError(f"private storage path is inside git repository: {ancestor}")
    return target


def ensure_private_dir(path: Path) -> Path:
    target = ensure_outside_git_repo(path)
    target.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        os.chmod(target, 0o700)
    return target


def prepared_runtime_command(skill_root: Path, internal_command: str) -> list[str]:
    return [
        "uv",
        "run",
        "--project",
        str(skill_root),
        "--no-sync",
        "--no-python-downloads",
        "--quiet",
        "python",
        "-m",
        "prd_flow",
        internal_command,
    ]


def dependency_setup_command(skill_root: Path) -> list[str]:
    return ["uv", "sync", "--project", str(skill_root), "--frozen", "--no-python-downloads"]


def check_runtime_environment(skill_root: Path) -> None:
    if shutil.which("uv") is None:
        raise RuntimeEnvironmentError("uv is not installed or not on PATH")
    minimum_python = (3, 12)
    if sys.version_info[:2] < minimum_python:
        raise RuntimeEnvironmentError("Python 3.12 or newer is required")
    command = [
        "uv",
        "run",
        "--project",
        str(skill_root),
        "--no-sync",
        "--no-python-downloads",
        "python",
        "--version",
    ]
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        setup = " ".join(dependency_setup_command(skill_root))
        raise RuntimeEnvironmentError(
            "prepared environment is unavailable; run setup explicitly: " + setup
        )
