#!/usr/bin/env python3
"""Fast, structured environment readiness check for the legal Harness."""

from __future__ import annotations

import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
NAME_SEPARATOR = re.compile(r"[-_.]+")
EXACT_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s\\]+)(?:\s+\\)?$")


def normalize_project_name(name: str) -> str:
    return NAME_SEPARATOR.sub("-", name).lower()


def parse_lock(path: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw or raw.startswith(("#", " ", "\t")):
            continue
        match = EXACT_PIN.fullmatch(raw)
        if match is None:
            raise ValueError(f"non_exact_lock_entry:{line_number}")
        name = normalize_project_name(match.group(1))
        if name in pins:
            raise ValueError(f"duplicate_lock_entry:{name}")
        pins[name] = match.group(2)
    if not pins:
        raise ValueError("empty_lock")
    return pins


def locked_dependency_failures(
    pins: dict[str, str], installed: dict[str, str | None]
) -> list[str]:
    failures: list[str] = []
    normalized = {normalize_project_name(name): version for name, version in installed.items()}
    for name, expected in sorted(pins.items()):
        current = normalized.get(name)
        if current is None:
            failures.append(f"missing dependency: {name}=={expected}")
        elif current != expected:
            failures.append(
                f"dependency version drift: {name} locked={expected} installed={current}"
            )
    return failures


def installed_locked_versions(pins: dict[str, str]) -> dict[str, str | None]:
    versions: dict[str, str | None] = {}
    for name in pins:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return versions

def probe_writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix=".lh-doctor-", dir=directory, delete=True):
            pass
        return True
    except OSError:
        return False


def main() -> int:
    checks: dict[str, object] = {}
    failures: list[str] = []
    production_blocks: list[str] = []

    python_version = ".".join(str(part) for part in sys.version_info[:3])
    checks["python"] = {"executable": sys.executable, "version": python_version}
    if sys.version_info[:2] != (3, 12):
        failures.append(f"Python 3.12 required; found {python_version}")

    try:
        pins = parse_lock(ROOT / "requirements.lock")
    except (OSError, ValueError) as exc:
        pins = {}
        failures.append(f"invalid requirements.lock: {exc}")
    dependencies = installed_locked_versions(pins)
    failures.extend(locked_dependency_failures(pins, dependencies))
    checks["dependencies"] = {"locked": pins, "installed": dependencies}

    temp_root = Path(tempfile.gettempdir()).resolve()
    temp_writable = probe_writable(temp_root)
    checks["temp"] = {"path": str(temp_root), "writable": temp_writable}
    if not temp_writable:
        failures.append(f"TEMP is not writable: {temp_root}")

    state_root = Path(
        os.environ.get("LH_LEGAL_STATE_ROOT", Path.home() / ".workbuddy" / "state" / "legal-harness")
    ).expanduser().resolve()
    state_writable = probe_writable(state_root)
    checks["state_root"] = {"path": str(state_root), "writable": state_writable}
    if not state_writable:
        failures.append(f"state root is not writable: {state_root}")

    checks["state_schema"] = {"required": 6, "current_readiness": "BLOCKED"}

    git = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    hooks_path = None
    if git.returncode == 0:
        hooks_path = subprocess.run(
            ["git", "-C", str(ROOT), "config", "--local", "--get", "core.hooksPath"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip() or None
        if hooks_path != ".githooks":
            failures.append("Git worktree must configure core.hooksPath=.githooks")
    checks["git"] = {
        "worktree": git.returncode == 0,
        "hooks_path": hooks_path,
        "ci_workflow": (ROOT / ".github" / "workflows" / "verify.yml").is_file(),
    }
    if not checks["git"]["ci_workflow"]:
        failures.append("CI workflow is missing")

    for required in ("requirements.lock", "rules/package-allowlist.json", "rules/production-gates.yaml", "rules/current-readiness.json"):
        if not (ROOT / required).is_file():
            failures.append(f"missing release contract: {required}")
    readiness = json.loads((ROOT / "rules/current-readiness.json").read_bytes())
    if readiness.get("status") != "BLOCKED" or readiness.get("releaseable") is not False:
        failures.append("current readiness must remain BLOCKED/releaseable=false")
    production_blocks.extend(readiness.get("blockers", []))

    checks["encoding"] = {
        "filesystem": sys.getfilesystemencoding(),
        "stdout": sys.stdout.encoding,
        "utf8_mode": bool(sys.flags.utf8_mode),
    }
    if sys.getfilesystemencoding().lower() != "utf-8":
        failures.append("filesystem encoding is not UTF-8")

    report = {
        "status": "PASS" if not failures else "FAIL",
        "checks": checks,
        "failures": failures,
        "production_status": "CLOSED_BLOCK" if production_blocks else "READY",
        "production_blocks": production_blocks,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
