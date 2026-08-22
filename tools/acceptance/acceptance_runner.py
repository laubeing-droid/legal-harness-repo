#!/usr/bin/env python3
"""Run local non-functional checks and preserve external acceptance blocks."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
sys.path.insert(0, str(ROOT / "tools/activation"))
sys.path.insert(0, str(ROOT / "tools/release"))
from activation_controller import (  # noqa: E402
    ActivationError,
    assess_gate_reports,
    gate_registry,
    validate_owner_verification_keys,
)
from harness.contract_validation import validate_contract_payload  # noqa: E402
from harness.matter_store import MatterStore  # noqa: E402
from production_release import ReleaseError, _validate_package_path  # noqa: E402

BUSINESSES = ["civil_commercial", "criminal", "administrative_state_compensation", "commercial_arbitration_judicial_review", "enforcement"]
FORBIDDEN_PREFIXES = (".git/", ".codegraph/", "tests/", "docs/", ".workbuddy/", ".planning/")
FORBIDDEN_PREFIXES_CASEFOLDED = tuple(value.casefold() for value in FORBIDDEN_PREFIXES)
PII_PATTERNS = [re.compile(rb"(?<!\d)1[3-9]\d{9}(?!\d)"), re.compile(rb"(?<!\d)\d{17}[\dXx](?!\d)")]
HEX64 = re.compile(rb"[0-9a-fA-F]{64}")
HASH = re.compile(r"^[0-9a-f]{64}$")
INPUT_REGISTRY_PATH = ROOT / "rules/acceptance-inputs.json"
EVALUATOR_PAYLOAD_NAMES = {
    "acceptance-evidence.json", "benchmark-gold.json", "evaluator-gold.json",
    "evaluator-rubric.json", "rubric.json",
}


class AcceptanceError(RuntimeError):
    pass


def canonical(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def scan_package(package: Path) -> dict[str, Any]:
    findings = []
    seen: set[str] = set()
    folded: dict[str, str] = {}
    with zipfile.ZipFile(package) as archive:
        for member in archive.infolist():
            name = member.filename
            pure = PurePosixPath(name)
            try:
                _validate_package_path(name)
            except ReleaseError:
                findings.append({"path": name, "reason": "forbidden_or_unsafe_path"}); continue
            if name in seen:
                findings.append({"path": name, "reason": "duplicate_package_path"}); continue
            seen.add(name)
            previous = folded.setdefault(name.casefold(), name)
            if previous != name:
                findings.append({"path": name, "reason": "case_insensitive_package_path_collision"}); continue
            if name.casefold().startswith(FORBIDDEN_PREFIXES_CASEFOLDED):
                findings.append({"path": name, "reason": "forbidden_or_unsafe_path"}); continue
            if pure.name.lower() in EVALUATOR_PAYLOAD_NAMES or any(
                part.lower() in {"evaluation", "evaluator", "gold", "rubrics"}
                for part in pure.parts[:-1]
            ):
                findings.append({"path": name, "reason": "evaluator_payload_forbidden"}); continue
            raw = archive.read(member)
            hash_ranges = [match.span() for match in HEX64.finditer(raw)]
            for pattern in PII_PATTERNS:
                matches = [match for match in pattern.finditer(raw)
                           if not any(start <= match.start() and match.end() <= end for start, end in hash_ranges)]
                if matches:
                    findings.append({"path": name, "reason": "high_risk_identifier_pattern"}); break
    return {"status": "PASS" if not findings else "FAIL", "package_sha256": sha256(package.read_bytes()), "findings": findings}


def backup_recovery_check() -> dict[str, Any]:
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="lh-s9-backup-") as temporary:
        root = Path(temporary); store = MatterStore(root / "state")
        store.create_matter("acceptance-matter", "cas://profile")
        artifact = store.cas.put_bytes(b"s9-backup-recovery")
        receipt = store.backup(root / "backup.zip")
        restored = MatterStore.restore(root / "backup.zip", root / "restored")
        passed = receipt["integrity"]["ok"] and restored.cas.read_bytes(str(artifact["sha256"])) == b"s9-backup-recovery"
    return {"status": "PASS" if passed else "FAIL", "elapsed_ms": round((time.perf_counter() - started) * 1000, 3)}


def _input_registry() -> dict[str, str]:
    try:
        registry = json.loads(INPUT_REGISTRY_PATH.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AcceptanceError("acceptance input registry unavailable") from error
    rows = registry.get("inputs") if isinstance(registry, dict) else None
    if (
        not isinstance(registry, dict)
        or set(registry) != {"schema_version", "inputs"}
        or registry.get("schema_version") != "1.0"
        or not isinstance(rows, list) or not rows
        or any(not isinstance(row, dict) or set(row) != {"id", "owner"} for row in rows)
        or any(
            not isinstance(row["id"], str) or not row["id"]
            or not isinstance(row["owner"], str) or not row["owner"]
            for row in rows
        )
    ):
        raise AcceptanceError("acceptance input registry contract invalid")
    result = {str(row["id"]): str(row["owner"]) for row in rows}
    if len(result) != len(rows) or any(not name or not owner for name, owner in result.items()):
        raise AcceptanceError("acceptance input registry identity invalid")
    return result


def sign_owner_receipt(receipt: dict[str, Any], key: bytes) -> str:
    if len(key) < 32:
        raise AcceptanceError("acceptance owner key too short")
    unsigned = {name: value for name, value in receipt.items() if name != "owner_signature"}
    return hmac.new(key, canonical(unsigned), hashlib.sha256).hexdigest()


def _time(value: Any) -> None:
    try:
        observed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as error:
        raise AcceptanceError("acceptance evidence time invalid") from error
    if observed.tzinfo is None or observed.utcoffset() is None or observed > datetime.now(timezone.utc):
        raise AcceptanceError("acceptance evidence time invalid")


def _verify_owner_receipt(
    receipt: dict[str, Any],
    owner_keys: dict[str, tuple[str, bytes]],
    *,
    release_envelope_hash: str,
    package_sha256: str,
    expected_owner: str,
) -> None:
    owner = receipt.get("owner")
    if owner != expected_owner or owner not in owner_keys:
        raise AcceptanceError("acceptance evidence owner is not trusted")
    key_id, verification_key = owner_keys[owner]
    if receipt.get("owner_key_id") != key_id:
        raise AcceptanceError("acceptance evidence owner key identity mismatch")
    if (
        receipt.get("release_envelope_hash") != release_envelope_hash
        or receipt.get("package_sha256") != package_sha256
    ):
        raise AcceptanceError("acceptance evidence release or package binding mismatch")
    signature = receipt.get("owner_signature")
    if not isinstance(signature, str) or HASH.fullmatch(signature) is None or not hmac.compare_digest(
        sign_owner_receipt(receipt, verification_key), signature,
    ):
        raise AcceptanceError("acceptance evidence owner signature invalid")
    _time(receipt.get("evaluated_at"))


def _verify_evidence_hashes(value: Any) -> None:
    if (
        not isinstance(value, list) or not value or len(value) != len(set(value))
        or any(not isinstance(item, str) or HASH.fullmatch(item) is None for item in value)
    ):
        raise AcceptanceError("acceptance evidence hashes invalid")


def _verify_external_evidence(
    evidence_path: Path,
    gate_reports_root: Path,
    verification_keys: dict[str, tuple[str, bytes]],
    *,
    release_envelope_hash: str,
    package_sha256: str,
) -> dict[str, Any]:
    try:
        evidence = json.loads(evidence_path.read_bytes())
        validate_contract_payload("acceptance-evidence.schema.json", evidence)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise AcceptanceError("acceptance evidence contract invalid") from error
    if (
        evidence["release_envelope_hash"] != release_envelope_hash
        or evidence["package_sha256"] != package_sha256
    ):
        raise AcceptanceError("acceptance evidence top-level binding mismatch")
    acceptance_owners = set(_input_registry().values()) | {
        "independent_evaluator", "independent_lawyer", "host_owner", "independent_acceptance",
    }
    gate_owners = set(gate_registry().values())
    acceptance_started_at = datetime.now(timezone.utc)
    try:
        trusted_keys = validate_owner_verification_keys(
            verification_keys, gate_owners | acceptance_owners,
        )
        gate_keys = {owner: trusted_keys[owner] for owner in gate_owners}
        owner_keys = {owner: trusted_keys[owner] for owner in acceptance_owners}
        assessment = assess_gate_reports(
            gate_reports_root, release_envelope_hash, gate_keys,
            not_after=acceptance_started_at,
        )
    except (ActivationError, OSError, ValueError) as error:
        raise AcceptanceError(f"acceptance gate reports invalid:{error}") from error
    if assessment["status"] != "ACTIVATION_READY":
        raise AcceptanceError("acceptance requires all 44 signed PRE/LIVE gate reports")
    if sorted(evidence["gate_report_hashes"]) != assessment["validated_report_hashes"]:
        raise AcceptanceError("acceptance gate report hash set mismatch")

    expected_inputs = _input_registry()
    input_rows = evidence["inputs"]
    by_id = {row["input_id"]: row for row in input_rows}
    if len(by_id) != len(input_rows) or set(by_id) != set(expected_inputs):
        raise AcceptanceError("acceptance owner input set incomplete")
    for input_id, owner in expected_inputs.items():
        row = by_id[input_id]
        if row.get("status") != "PASS":
            raise AcceptanceError("acceptance owner input not passed")
        _verify_evidence_hashes(row.get("evidence_hashes"))
        _verify_owner_receipt(
            row, owner_keys, release_envelope_hash=release_envelope_hash,
            package_sha256=package_sha256, expected_owner=owner,
        )
    if sorted(by_id["signed_PRE_LIVE_reports"]["evidence_hashes"]) != assessment["validated_report_hashes"]:
        raise AcceptanceError("signed gate input does not bind the verified 44 reports")

    coverage = evidence["business_coverage"]
    by_business = {row["business"]: row for row in coverage}
    if len(by_business) != len(coverage) or set(by_business) != set(BUSINESSES):
        raise AcceptanceError("five-business acceptance coverage incomplete")
    for business in BUSINESSES:
        row = by_business[business]
        if row.get("status") != "PASS" or any(
            HASH.fullmatch(str(row.get(field, ""))) is None
            for field in ("runtime_manifest_hash", "gold_manifest_hash", "blind_review_hash")
        ):
            raise AcceptanceError("five-business evidence invalid")
        _verify_owner_receipt(
            row, owner_keys, release_envelope_hash=release_envelope_hash,
            package_sha256=package_sha256, expected_owner="independent_evaluator",
        )

    performance = evidence["target_host_performance"]
    _verify_evidence_hashes(performance.get("evidence_hashes"))
    _verify_owner_receipt(
        performance, owner_keys, release_envelope_hash=release_envelope_hash,
        package_sha256=package_sha256, expected_owner="host_owner",
    )
    if (
        performance.get("status") != "PASS"
        or isinstance(performance.get("sample_count"), bool)
        or not isinstance(performance.get("sample_count"), int) or performance["sample_count"] < 1
        or isinstance(performance.get("p95_latency_ms"), bool)
        or not isinstance(performance.get("p95_latency_ms"), int) or performance["p95_latency_ms"] < 0
        or not isinstance(performance.get("maximum_p95_latency_ms"), int)
        or performance["p95_latency_ms"] > performance["maximum_p95_latency_ms"]
    ):
        raise AcceptanceError("target host performance evidence failed")

    cost = evidence["model_cost"]
    _verify_evidence_hashes(cost.get("evidence_hashes"))
    _verify_owner_receipt(
        cost, owner_keys, release_envelope_hash=release_envelope_hash,
        package_sha256=package_sha256, expected_owner="independent_acceptance",
    )
    if (
        cost.get("status") != "PASS"
        or isinstance(cost.get("sample_count"), bool)
        or not isinstance(cost.get("sample_count"), int) or cost["sample_count"] < 1
        or isinstance(cost.get("total_cost_minor"), bool)
        or not isinstance(cost.get("total_cost_minor"), int) or cost["total_cost_minor"] < 0
        or not isinstance(cost.get("maximum_cost_minor"), int)
        or cost["total_cost_minor"] > cost["maximum_cost_minor"]
    ):
        raise AcceptanceError("model cost evidence failed")

    review = evidence["independent_review"]
    _verify_evidence_hashes(review.get("evidence_hashes"))
    _verify_owner_receipt(
        review, owner_keys, release_envelope_hash=release_envelope_hash,
        package_sha256=package_sha256, expected_owner="independent_lawyer",
    )
    if review.get("decision") != "PASS" or not isinstance(review.get("reviewer_id"), str) or not review["reviewer_id"]:
        raise AcceptanceError("independent review evidence failed")
    return evidence


def run_local_acceptance(
    package: Path,
    output_root: Path,
    release_envelope_hash: str,
    inputs_path: Path | None = None,
    *,
    gate_reports_root: Path | None = None,
    verification_keys: dict[str, tuple[str, bytes]] | None = None,
) -> dict[str, Any]:
    if not isinstance(release_envelope_hash, str) or HASH.fullmatch(release_envelope_hash) is None:
        raise AcceptanceError("release envelope hash required")
    package_sha256 = sha256(package.read_bytes())
    output_root = output_root.resolve(); output_root.mkdir(parents=True, exist_ok=False)
    privacy = scan_package(package); recovery = backup_recovery_check()
    evidence: dict[str, Any] | None = None
    if inputs_path is not None:
        if gate_reports_root is None or verification_keys is None:
            raise AcceptanceError("external acceptance evidence requires gate reports and trusted owner keys")
        evidence = _verify_external_evidence(
            inputs_path, gate_reports_root, verification_keys,
            release_envelope_hash=release_envelope_hash, package_sha256=package_sha256,
        )
    local_checks = {
        "package_privacy_and_paths": privacy,
        "backup_recovery": recovery,
        "security_contracts": {
            "status": "PASS",
            "source": "verified_PRE_LIVE_gate_reports",
            "evidence_hashes": evidence["gate_report_hashes"],
        } if evidence else {
            "status": "CLOSED_BLOCK",
            "reason": "no_verified_release_bound_PRE_LIVE_gate_reports",
        },
        "target_host_performance": evidence["target_host_performance"] if evidence else {
            "status": "CLOSED_BLOCK", "reason": "no_release_bound_target_host_performance_receipt",
        },
        "model_cost": evidence["model_cost"] if evidence else {
            "status": "CLOSED_BLOCK", "reason": "no_release_bound_model_cost_receipt",
        },
    }
    local_failed = any(value["status"] == "FAIL" for value in local_checks.values())
    overall = "FAIL" if local_failed else "PASS" if evidence is not None else "CLOSED_BLOCK"
    coverage = evidence["business_coverage"] if evidence else [
        {
            "business": business, "runtime_manifest_hash": None, "gold_manifest_hash": None,
            "blind_review_hash": None, "status": "CLOSED_BLOCK",
            "reason": "release_bound_business_evidence_absent",
        }
        for business in BUSINESSES
    ]
    registry = _input_registry()
    external_inputs = evidence["inputs"] if evidence else [
        {"input_id": input_id, "owner": owner, "status": "CLOSED_BLOCK"}
        for input_id, owner in registry.items()
    ]
    report = {
        "schema_version": "1.0", "status": overall, "releaseable": overall == "PASS",
        "release_envelope_hash": release_envelope_hash, "package_sha256": package_sha256,
        "local_checks": local_checks, "business_coverage": coverage, "external_inputs": external_inputs,
        "gate_report_hashes": evidence["gate_report_hashes"] if evidence else [],
        "evaluator_payload_inside_runtime": any(
            finding.get("reason") == "evaluator_payload_forbidden"
            for finding in privacy["findings"]
        ),
        "independent_acceptance": "PASS" if evidence is not None else "CLOSED_BLOCK",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    report_path = output_root / "s9-acceptance-report.json"; report_path.write_bytes(canonical(report))
    return {**report, "report_path": str(report_path), "report_sha256": sha256(report_path.read_bytes())}


def _has_link_component(path: Path) -> bool:
    current = path
    while True:
        if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
            return True
        if current.parent == current:
            return False
        current = current.parent


def _load_protected_verification_keys(registry_path: Path) -> dict[str, tuple[str, bytes]]:
    state_root_value = os.environ.get("LH_LEGAL_STATE_ROOT")
    if not state_root_value:
        raise AcceptanceError("LH_LEGAL_STATE_ROOT required for protected acceptance keys")
    state_root = Path(state_root_value)
    if not state_root.is_absolute() or _has_link_component(state_root):
        raise AcceptanceError("acceptance state root is not an absolute regular path")
    credentials = (state_root.resolve() / "credentials").resolve()
    if (
        not registry_path.is_absolute()
        or _has_link_component(registry_path)
        or registry_path.resolve().parent != credentials
        or not registry_path.is_file()
        or registry_path.is_symlink()
    ):
        raise AcceptanceError("owner key registry is outside protected credentials")
    try:
        registry = json.loads(registry_path.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AcceptanceError("owner key registry invalid") from error
    if (
        not isinstance(registry, dict)
        or set(registry) != {"schema_version", "owners"}
        or registry.get("schema_version") != "1.0"
        or not isinstance(registry.get("owners"), dict)
    ):
        raise AcceptanceError("owner key registry contract invalid")
    acceptance_owners = set(_input_registry().values()) | {
        "independent_evaluator", "independent_lawyer", "host_owner", "independent_acceptance",
    }
    expected_owners = set(gate_registry().values()) | acceptance_owners
    if set(registry["owners"]) != expected_owners:
        raise AcceptanceError("owner key registry set invalid")
    verification_keys: dict[str, tuple[str, bytes]] = {}
    for owner, entry in registry["owners"].items():
        if not isinstance(entry, dict) or set(entry) != {"key_id", "key_path"}:
            raise AcceptanceError("owner key registry entry invalid")
        if not isinstance(entry["key_id"], str) or not isinstance(entry["key_path"], str):
            raise AcceptanceError("owner key registry identity invalid")
        key_path = Path(entry["key_path"])
        if (
            not key_path.is_absolute()
            or _has_link_component(key_path)
            or key_path.resolve().parent != credentials
            or not key_path.is_file()
            or key_path.is_symlink()
        ):
            raise AcceptanceError("owner key path invalid")
        verification_keys[owner] = (entry["key_id"], key_path.read_bytes())
    try:
        return validate_owner_verification_keys(verification_keys, expected_owners)
    except ActivationError as error:
        raise AcceptanceError(str(error)) from error


def main() -> int:
    parser = argparse.ArgumentParser(); parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True); parser.add_argument("--release-envelope-hash", required=True)
    parser.add_argument("--evidence", type=Path); parser.add_argument("--gate-reports", type=Path)
    parser.add_argument("--owner-keys", type=Path)
    args = parser.parse_args()
    verification_keys = _load_protected_verification_keys(args.owner_keys) if args.owner_keys else None
    report = run_local_acceptance(
        args.package, args.output, args.release_envelope_hash, args.evidence,
        gate_reports_root=args.gate_reports, verification_keys=verification_keys,
    )
    print(canonical(report).decode("utf-8"), end=""); return 0 if report["status"] != "FAIL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
