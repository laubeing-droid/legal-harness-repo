#!/usr/bin/env python3
"""Block private data, secrets and retired execution surfaces from publication."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[2]
RETAINED_ARCHIVE = "docs/changelog-archive/external-material-source-ledger-pre-s5.jsonl"
FORBIDDEN_EXACT_PATHS = {
    "docs/upgrade-plan-2026-08-09-v5.7.md",
    "docs/upgrades/20260819-workbuddy-production-code-audit.md",
    "tools/release/workbuddy-hooks.settings.json",
}
FORBIDDEN_PATH_PREFIXES = (
    ".codegraph/",
    "docs/nightly-triage/",
    "docs/upgrades/20260816-",
    "docs/upgrades/20260817-",
    "scripts/",
    "tools/legal-data/",
    "tools/nightly-triage/",
)
RUNTIME_PREFIXES = (
    "agents/",
    "commands/",
    "rules/",
    "skills/legal-harness/",
    "tools/release/",
    "tools/workflow-tools/harness/",
)
RUNTIME_ROOT_FILES = {"install.ps1", "plugin.json", "uninstall.ps1"}
BACKSLASH = chr(92)
LEGACY_RUNTIME_MARKERS = (
    ".workbuddy/skills/legal-harness/scripts/",
    f".workbuddy{BACKSLASH}skills{BACKSLASH}legal-harness{BACKSLASH}scripts{BACKSLASH}",
    "CLAUDE_SESSION_ID",
    "cleanup-runtime.py",
    "hook-user-prompt-submit",
    "scripts/hook-",
    "scripts\\hook-",
    "tools/nightly-triage/",
    "tools\\nightly-triage\\",
    "workbuddy-hooks.settings.json",
)

WINDOWS_ABSOLUTE_PATH = re.compile(r"(?i)(?<![A-Za-z0-9+.-])[A-Z]:(?:\\+|/+)")
WINDOWS_UNC_PATH = re.compile(
    r"""(?ix)
    (?<!\\)\\{2,4}
    (?:
        [A-Z0-9.$_-]+\\{1,2}[A-Z0-9.$ _-]+
        |
        [?.]\\{1,2}(?:
            UNC\\{1,2}[A-Z0-9.$_-]+\\{1,2}[A-Z0-9.$ _-]+
            |
            [A-Z]:\\{1,2}
        )
    )
    """
)
WINDOWS_NAMED_PIPE = re.compile(r"(?i)(?<!\\)\\{2,4}\.\\{1,2}pipe\\{1,2}")
POSIX_HOME_PATH = re.compile(r"(?i)(?<![A-Za-z0-9])/(?:Users|home)/[A-Za-z0-9._-]+(?:/|\\)")
PRIVATE_IPV4 = re.compile(
    r"(?<!\d)(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})(?!\d)"
)
EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@([A-Z0-9.-]+\.[A-Z]{2,})\b")
PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
CN_ID = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
HEX_DIGEST = re.compile(r"(?i)(?<![0-9a-f])(?:[0-9a-f]{64}|[0-9a-f]{40})(?![0-9a-f])")
CASE_CAPTION = re.compile(
    r"(?<![\u4e00-\u9fff])([\u4e00-\u9fff]{2,4})(?<![投申起撤上抗])诉(?![讼求状权])"
    r"([\u4e00-\u9fff]{2,20})(?:案|纠纷|$)"
)
GENERIC_PARTIES = {
    "原告",
    "被告",
    "申请人",
    "被申请人",
    "甲方",
    "乙方",
    "甲",
    "乙",
    "张三",
    "李四",
    "王五",
}

TOKEN_SIGNATURES = (
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,255}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
)
CREDENTIAL_URI = re.compile(
    r"(?i)\b[a-z][a-z0-9+.-]{1,15}://([^/\s:@]+):([^@\s/]+)@"
)
CONNECTION_PASSWORD = re.compile(
    r"(?i)\b(?:server|host|data\s+source)\s*=\s*[^;\r\n]+;[^\r\n]*(?:password|pwd)\s*=\s*([^;\s\"']+)"
)
BEARER_VALUE = re.compile(r"(?i)\bBearer\s+([A-Za-z0-9._~+/=-]{16,})")
SENSITIVE_ASSIGNMENT = re.compile(
    r"""(?ix)
    \b(?:api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|
       password|passwd|private[_-]?key|refresh[_-]?token)\b
    ["']?\s*[:=]\s*["']?([^"'\s,;}\]]{8,})
    """
)
PRIVATE_KEY_HEADER = re.compile(
    r"-{5}BEGIN (?:(?:RSA|EC|DSA|OPENSSH) )?PRIVATE KEY-{5}"
)


@dataclass(frozen=True)
class Finding:
    kind: str
    path: str
    line: int


def normalize_path(path: str) -> str:
    value = path.replace("\\", "/")
    return value[2:] if value.startswith("./") else value


def publication_paths(root: Path) -> list[str]:
    paths: set[str] = set()
    commands = (
        ("git", "ls-files", "-z"),
        ("git", "ls-files", "--others", "--exclude-standard", "-z"),
    )
    for command in commands:
        completed = subprocess.run(
            command,
            cwd=root,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        paths.update(
            part.decode("utf-8")
            for part in completed.stdout.split(b"\0")
            if part
        )
    return sorted(paths, key=lambda value: value.encode("utf-8"))


def forbidden_path(path: str) -> bool:
    lowered = normalize_path(path).lower()
    if lowered.startswith("docs/changelog-archive/"):
        return lowered != RETAINED_ARCHIVE
    return lowered in FORBIDDEN_EXACT_PATHS or lowered.startswith(FORBIDDEN_PATH_PREFIXES)


def is_runtime_surface(path: str) -> bool:
    lowered = normalize_path(path).lower()
    return lowered in RUNTIME_ROOT_FILES or lowered.startswith(RUNTIME_PREFIXES)


def placeholder_or_fixture(value: str) -> bool:
    normalized = value.strip().strip("\"'").lower()
    if not normalized:
        return True
    if normalized.startswith(("<", "$" + "{", "$env:", "os.environ", "env(", "secretref:")):
        return True
    if normalized in {
        "changeme",
        "dummy",
        "example",
        "external",
        "fixture",
        "missing",
        "none",
        "null",
        "placeholder",
        "redacted",
        "secret",
        "test",
        "token",
        "unknown",
    }:
        return True
    return normalized.endswith((".invalid", ".example"))


def inside_digest(match: re.Match[str], digest_spans: list[tuple[int, int]]) -> bool:
    return any(start <= match.start() and match.end() <= end for start, end in digest_spans)


def valid_private_ipv4(value: str) -> bool:
    try:
        return all(0 <= int(octet) <= 255 for octet in value.split("."))
    except ValueError:
        return False


def scan_line(path: str, line_number: int, line: str) -> list[Finding]:
    findings: list[Finding] = []

    def add(kind: str) -> None:
        findings.append(Finding(kind, path, line_number))

    named_pipe_starts = {match.start() for match in WINDOWS_NAMED_PIPE.finditer(line)}
    has_filesystem_path = any(WINDOWS_ABSOLUTE_PATH.finditer(line)) or any(
        match.start() not in named_pipe_starts for match in WINDOWS_UNC_PATH.finditer(line)
    )
    if has_filesystem_path:
        add("personal_absolute_path")
    if any(POSIX_HOME_PATH.finditer(line)):
        add("personal_absolute_path")
    for match in PRIVATE_IPV4.finditer(line):
        if valid_private_ipv4(match.group(0)):
            add("private_network_topology")
            break
    for match in EMAIL.finditer(line):
        domain = match.group(1).lower()
        if domain not in {"example.com", "example.net", "example.org"} and not domain.endswith(".invalid"):
            add("personal_email")
            break

    synthetic_fixture = (
        path.startswith("tests/fixtures/")
        or path == "tools/benchmark/build-scenario-packages.py"
    )
    if not synthetic_fixture:
        digest_spans = [match.span() for match in HEX_DIGEST.finditer(line)]
        if any(not inside_digest(match, digest_spans) for match in PHONE.finditer(line)):
            add("cn_mobile_identifier")
        if any(not inside_digest(match, digest_spans) for match in CN_ID.finditer(line)):
            add("cn_identity_identifier")

    for match in CASE_CAPTION.finditer(line):
        if match.group(1) not in GENERIC_PARTIES or match.group(2) not in GENERIC_PARTIES:
            add("case_party_caption")
            break

    for _match in PRIVATE_KEY_HEADER.finditer(line):
        add("private_key")
        break
    for kind, pattern in TOKEN_SIGNATURES:
        for _match in pattern.finditer(line):
            add(kind)
            break
    for credential in CREDENTIAL_URI.finditer(line):
        if not placeholder_or_fixture(credential.group(2)):
            add("credential_uri")
            break
    for connection in CONNECTION_PASSWORD.finditer(line):
        if not placeholder_or_fixture(connection.group(1)):
            add("plaintext_connection_password")
            break
    for bearer in BEARER_VALUE.finditer(line):
        if not placeholder_or_fixture(bearer.group(1)):
            add("bearer_token")
            break
    for assignment in SENSITIVE_ASSIGNMENT.finditer(line):
        if not placeholder_or_fixture(assignment.group(1)):
            add("plaintext_secret_assignment")
            break

    if is_runtime_surface(path):
        lowered = line.lower()
        for marker in LEGACY_RUNTIME_MARKERS:
            if marker.lower() in lowered:
                add("retired_runtime_marker")
                break
    return findings


def scan_publication(root: Path, paths: Iterable[str] | None = None) -> list[Finding]:
    findings: list[Finding] = []
    for supplied in paths if paths is not None else publication_paths(root):
        relative = normalize_path(supplied)
        lowered = relative.lower()
        if forbidden_path(relative):
            findings.append(Finding("forbidden_publication_path", relative, 1))
            continue
        absolute = root / Path(relative)
        if not absolute.is_file():
            continue
        raw = absolute.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            findings.append(Finding("unexpected_binary", relative, 1))
            continue
        if "\0" in text:
            findings.append(Finding("unexpected_binary", relative, 1))
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            findings.extend(scan_line(relative, line_number, line))
    return sorted(set(findings), key=lambda item: (item.path, item.line, item.kind))


def main() -> int:
    paths = publication_paths(ROOT)
    findings = scan_publication(ROOT, paths)
    for finding in findings:
        print(f"[FAIL] publication_sanitization:{finding.kind}:{finding.path}:{finding.line}")
    if findings:
        print(f"[SUMMARY] publication sanitization failures: {len(findings)}")
        return 1
    print(f"[OK] publication sanitization: {len(paths)} tracked/untracked files checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
