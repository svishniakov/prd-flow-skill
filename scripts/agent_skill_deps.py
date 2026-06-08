"""Shared PRD Flow skill dependency helpers."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


FRONTMATTER_BOUNDARY = "---"
SKILL_FILE = "SKILL.md"
REGISTRY_VERSION = 1

TIERS = {"core", "recommended", "optional"}
SOURCE_TYPES = {"local", "manual", "plugin", "prompt"}
SCOPES = {"core", "full"}
TARGETS = {"auto", "global", "project"}


@dataclass
class RoleSkills:
    name: str
    path: Path
    skills: list[str]


@dataclass
class SkillHit:
    locations: set[str] = field(default_factory=set)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def default_agents_dir() -> Path:
    return repo_root() / "agents"


def default_registry_path() -> Path:
    return repo_root() / "registries" / "agent-skills.json"


def default_skill_roots() -> list[Path]:
    home = Path.home()
    return [home / ".codex" / "skills", home / ".agents" / "skills", home / ".claude" / "skills"]


def default_plugin_caches() -> list[Path]:
    return [Path.home() / ".codex" / "plugins" / "cache"]


def target_root(target: str) -> Path:
    if target == "global":
        return Path.home() / ".codex" / "skills"
    if target == "project":
        return Path.cwd() / ".codex" / "skills"
    return target_root(detect_target(target))


def strip_yaml_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def split_inline_list(value: str | None) -> list[str]:
    if not value:
        return []
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return [strip_yaml_quotes(item.strip()) for item in value.split(",") if item.strip()]


def parse_frontmatter(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != FRONTMATTER_BOUNDARY:
        return {}
    try:
        end_index = next(index for index, line in enumerate(lines[1:], start=1) if line.strip() == FRONTMATTER_BOUNDARY)
    except StopIteration as exc:
        raise ValueError(f"{path}: missing closing frontmatter marker") from exc

    metadata: dict[str, str] = {}
    for line_number, line in enumerate(lines[1:end_index], start=2):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in line:
            raise ValueError(f"{path}:{line_number}: invalid frontmatter line")
        key, raw_value = line.split(":", 1)
        metadata[key.strip()] = raw_value.strip()
    return metadata


def discover_role_skills(agents_dir: Path) -> list[RoleSkills]:
    roles: list[RoleSkills] = []
    for path in sorted(agents_dir.glob("*.md")):
        metadata = parse_frontmatter(path)
        role_name = strip_yaml_quotes(metadata.get("name", "")).strip() or path.stem
        roles.append(RoleSkills(name=role_name, path=path, skills=split_inline_list(metadata.get("skills"))))
    return roles


def role_skill_map(roles: list[RoleSkills]) -> dict[str, list[str]]:
    usage: dict[str, set[str]] = {}
    for role in roles:
        for skill in role.skills:
            usage.setdefault(skill, set()).add(role.name)
    return {skill: sorted(names) for skill, names in sorted(usage.items())}


def read_skill_name(skill_file: Path) -> str | None:
    try:
        metadata = parse_frontmatter(skill_file)
    except (OSError, ValueError):
        return None
    return strip_yaml_quotes(metadata.get("name", "")).strip() or None


def add_hit(index: dict[str, SkillHit], alias: str | None, location: Path) -> None:
    if not alias:
        return
    normalized = alias.strip()
    if normalized:
        index.setdefault(normalized, SkillHit()).locations.add(str(location))


def skill_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    if root.is_file():
        return [root] if root.name == SKILL_FILE else []
    return sorted(root.rglob(SKILL_FILE))


def index_skill_root(root: Path, index: dict[str, SkillHit]) -> None:
    for skill_file in skill_files(root.expanduser()):
        add_hit(index, skill_file.parent.name, skill_file)
        add_hit(index, read_skill_name(skill_file), skill_file)


def infer_plugin_slug(cache_root: Path, skill_file: Path) -> str | None:
    try:
        parts = skill_file.relative_to(cache_root).parts
    except ValueError:
        return None
    if "skills" not in parts:
        return None
    skills_index = parts.index("skills")
    if skills_index >= 2:
        return parts[skills_index - 2]
    if skills_index >= 1:
        return parts[skills_index - 1]
    return None


def index_plugin_cache(cache_root: Path, index: dict[str, SkillHit]) -> None:
    for skill_file in skill_files(cache_root.expanduser()):
        name = read_skill_name(skill_file)
        plugin_slug = infer_plugin_slug(cache_root.expanduser(), skill_file)
        add_hit(index, skill_file.parent.name, skill_file)
        add_hit(index, name, skill_file)
        if plugin_slug:
            add_hit(index, plugin_slug, skill_file)
            for alias in {skill_file.parent.name, name}:
                if alias:
                    add_hit(index, f"{plugin_slug}:{alias}", skill_file)
                    add_hit(index, f"{plugin_slug}::{alias}", skill_file)


def build_installed_index(skill_roots: list[Path], plugin_caches: list[Path]) -> dict[str, SkillHit]:
    index: dict[str, SkillHit] = {}
    for root in skill_roots:
        index_skill_root(root, index)
    for cache in plugin_caches:
        index_plugin_cache(cache, index)
    return index


def load_registry(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: registry must be a JSON object")
    if not isinstance(data.get("skills"), list):
        raise ValueError(f"{path}: registry field 'skills' must be an array")
    return data


def registry_entries(registry: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    if not registry:
        return entries
    for entry in registry.get("skills", []):
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            entries[entry["name"]] = entry
    return entries


def detect_target(explicit_target: str) -> str:
    if explicit_target != "auto":
        return explicit_target
    root = repo_root().resolve()
    global_skill = Path.home().resolve() / ".codex" / "skills" / "prd-flow"
    try:
        if global_skill.exists() and global_skill.resolve() == root:
            return "global"
    except OSError:
        pass
    return "global"


def entry_matches_installed(entry: dict[str, Any], installed: dict[str, SkillHit]) -> SkillHit | None:
    names = [entry.get("name", ""), *entry.get("aliases", [])]
    locations: set[str] = set()
    for name in names:
        hit = installed.get(name)
        if hit:
            locations.update(hit.locations)
    if not locations:
        return None
    return SkillHit(locations=locations)


def role_filter(roles: list[RoleSkills], scope: str) -> set[str] | None:
    if not scope.startswith("role:"):
        return None
    role_name = scope.split(":", 1)[1]
    for role in roles:
        if role.name == role_name:
            return set(role.skills)
    raise ValueError(f"unknown role scope: {role_name}")


def build_report(
    roles: list[RoleSkills],
    installed: dict[str, SkillHit],
    registry: dict[str, Any] | None,
    scope: str = "full",
    target: str = "auto",
) -> dict[str, Any]:
    usage = role_skill_map(roles)
    registry_by_name = registry_entries(registry)
    selected_role_skills = role_filter(roles, scope)
    selected_target = detect_target(target)

    skill_rows: list[dict[str, Any]] = []
    for skill in sorted(usage):
        entry = registry_by_name.get(skill)
        tier = entry.get("tier", "optional") if entry else "optional"
        if scope == "core" and tier != "core":
            continue
        if selected_role_skills is not None and skill not in selected_role_skills:
            continue
        hit = entry_matches_installed(entry, installed) if entry else installed.get(skill)
        skill_rows.append(
            {
                "name": skill,
                "status": "installed" if hit else "missing",
                "tier": tier,
                "locations": sorted(hit.locations) if hit else [],
                "roles": usage[skill],
                "registry_status": "known" if entry else "unregistered",
                "install": entry.get("install") if entry else None,
            }
        )

    selected_names = {row["name"] for row in skill_rows}
    missing_names = {row["name"] for row in skill_rows if row["status"] == "missing"}
    role_rows = [
        {
            "name": role.name,
            "path": str(role.path),
            "skills": sorted(skill for skill in role.skills if skill in selected_names),
            "missing_skills": sorted(skill for skill in role.skills if skill in missing_names),
        }
        for role in sorted(roles, key=lambda item: item.name)
    ]

    installed_count = sum(1 for row in skill_rows if row["status"] == "installed")
    missing_count = sum(1 for row in skill_rows if row["status"] == "missing")
    return {
        "summary": {
            "total": len(skill_rows),
            "installed": installed_count,
            "missing": missing_count,
            "scope": scope,
            "target": selected_target,
        },
        "skills": skill_rows,
        "roles": role_rows,
    }


def missing_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in report["skills"] if row["status"] == "missing"]


def install_text(row: dict[str, Any], target: str) -> list[str]:
    install = row.get("install") or {}
    target_info = install.get(target) or {}
    lines = [f"- {row['name']} [{row.get('tier', 'optional')}]"]
    roles = ", ".join(row.get("roles", []))
    if roles:
        lines.append(f"  roles: {roles}")
    if target_info.get("path"):
        lines.append(f"  target path: {target_info['path']}")
    if target_info.get("instructions"):
        lines.append(f"  instructions: {target_info['instructions']}")
    if install.get("local_source"):
        lines.append(f"  local source: {install['local_source']}")
    if install.get("prompt"):
        lines.append(f"  prompt: {install['prompt']}")
    if install.get("notes"):
        lines.append(f"  notes: {install['notes']}")
    return lines


def print_install_plan(report: dict[str, Any]) -> None:
    rows = missing_rows(report)
    target = report["summary"]["target"]
    if not rows:
        print(f"No missing skills for scope={report['summary']['scope']} target={target}.")
        return
    local_count = sum(1 for row in rows if (row.get("install") or {}).get("source_type") == "local")
    manual_count = len(rows) - local_count
    print(f"Install plan for scope={report['summary']['scope']} target={target}:")
    print(f"Local copy available: {local_count}")
    print(f"Manual/plugin/prompt: {manual_count}")
    for row in rows:
        for line in install_text(row, target):
            print(line)


def copy_local_skill(row: dict[str, Any], target: str) -> tuple[bool, str]:
    install = row.get("install") or {}
    if install.get("source_type") != "local":
        return False, "not local"
    local_source = install.get("local_source")
    if not isinstance(local_source, str) or not local_source:
        return False, "missing local_source"
    source = (repo_root() / local_source).resolve()
    if not source.exists() or not (source / SKILL_FILE).exists():
        return False, f"missing local source: {source}"
    destination = target_root(target) / row["name"]
    if destination.exists():
        return False, f"already exists: {destination}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination)
    return True, str(destination)


def run_guided_install(report: dict[str, Any]) -> int:
    rows = missing_rows(report)
    target = report["summary"]["target"]
    if not rows:
        print("No missing skills. Nothing to install.")
        return 0

    print_install_plan(report)
    local_rows = [row for row in rows if (row.get("install") or {}).get("source_type") == "local"]
    if not local_rows:
        print("No local-copy entries available for guided install.")
        return 0

    print("Local skills to copy:")
    for row in local_rows:
        print(f"- {row['name']} -> {target_root(target) / row['name']}")
    answer = input("Proceed with guided local install? Type yes: ").strip()
    if answer != "yes":
        print("Aborted.")
        return 1

    failed = False
    for row in local_rows:
        ok, message = copy_local_skill(row, target)
        if ok:
            print(f"installed {row['name']}: {message}")
        else:
            failed = True
            print(f"skipped {row['name']}: {message}")
    return 1 if failed else 0


def validate_registry(roles: list[RoleSkills], registry: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    usage = role_skill_map(roles)
    entries = registry_entries(registry)

    if registry.get("version") != REGISTRY_VERSION:
        errors.append(f"registry version must be {REGISTRY_VERSION}")
    missing = sorted(set(usage) - set(entries))
    if missing:
        errors.append(f"skills missing from registry: {', '.join(missing)}")
    stale = sorted(name for name in set(entries) - set(usage) if entries[name].get("status") != "retired")
    if stale:
        errors.append(f"stale registry entries must be retired or removed: {', '.join(stale)}")

    for name, entry in entries.items():
        tier = entry.get("tier")
        if tier not in TIERS:
            errors.append(f"{name}: invalid tier: {tier}")
        roles_value = entry.get("required_by_roles")
        if not isinstance(roles_value, list):
            errors.append(f"{name}: required_by_roles must be an array")
        elif entry.get("status") != "retired" and sorted(roles_value) != usage.get(name, []):
            errors.append(f"{name}: required_by_roles do not match agents/*.md")
        install = entry.get("install")
        if not isinstance(install, dict):
            errors.append(f"{name}: install must be an object")
            continue
        if install.get("source_type") not in SOURCE_TYPES:
            errors.append(f"{name}: invalid source_type: {install.get('source_type')}")
        if install.get("source_type") == "local" and not install.get("local_source"):
            errors.append(f"{name}: local install requires local_source")
        for target in ("global", "project"):
            target_info = install.get(target)
            if not isinstance(target_info, dict):
                errors.append(f"{name}: install.{target} must be an object")
                continue
            if not target_info.get("instructions"):
                errors.append(f"{name}: install.{target}.instructions is required")
    return errors
