#!/usr/bin/env python3
"""Fast, structured environment readiness check for the legal Harness."""

from __future__ import annotations

import importlib.metadata
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]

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

    dependencies: dict[str, str | None] = {}
    for package in ("python-docx", "lxml", "cryptography", "tzdata"):
        try:
            dependencies[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            dependencies[package] = None
            failures.append(f"missing dependency: {package}")
    checks["dependencies"] = dependencies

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

    checks["state_schema"] = {"required": 5, "current_readiness": "BLOCKED"}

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
