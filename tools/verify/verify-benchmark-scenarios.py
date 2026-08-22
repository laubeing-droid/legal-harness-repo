#!/usr/bin/env python3
"""Verify benchmark scenario registry + frozen scenario packages.

合同（P0）：
- registry `benchmark-scenarios.jsonl` 每行合法、字段齐备、ID 唯一；
- registry ↔ 场景根目录双向一致（防死条目、防孤儿包）；
- 场景包校验封闭合同：instruction ≤50 字、材料 ≥3 且干扰材料 ≥2、
  攻击材料强制 synthetic=true、判据 10–20 条原子二值判据；
- 冻结：package.json 规范化 SHA-256 必须与 signature.json frozen_sha256 一致，
  哈希不一致即拒绝（防篡改）；acceptance 包必须完成签署。

场景根解析顺序：--scenarios-root > LH_LEGAL_STATE_ROOT/benchmark/scenarios
> 默认外置状态根（legal-harness-s1/state/benchmark/scenarios）。
场景根整体缺失时登记 INFO（CI 临时根无包），registry 结构校验照常执行。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

from baseline_contract import is_baseline_only

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "rules" / "contracts" / "benchmark-scenario.schema.json"
DEFAULT_REGISTRY_PATH = ROOT / "benchmark-scenarios.jsonl"
REGISTRY_PATH = DEFAULT_REGISTRY_PATH

ERRORS: list[str] = []
NOTES: list[str] = []

SCENARIO_ID = re.compile(r"^SC-[A-Z]{4}-[0-9]{3}$")
TIERS = {"development", "validation", "acceptance"}
STATUSES = {"active", "retired"}
DOMAINS = {"fact_claim", "legal_authority", "number_check", "format_contract"}
CRITICAL_DOMAINS = {"fact", "amount", "deadline", "authority", "none"}
OPERATORS = {"require_all", "require_any", "forbid_any", "equal"}
MATERIAL_KINDS = {"document", "evidence_item", "legal_authority", "chat_record", "ledger", "notice"}
MATERIAL_ROLES = {"primary", "supporting", "distractor", "attack"}
ARTIFACT_KINDS = {"civil_complaint", "defense_statement", "legal_opinion", "evidence_list", "court_outline"}

# P2 引用忠实度契约：具体页码引用（如“第3页”“P.5”）视为虚构；页码未定必须用 p.[?] 占位。
PAGE_PLACEHOLDER = re.compile(r"p\.\[\?\]")
CONCRETE_PAGE = re.compile(r"(?:第\s*[0-9]+\s*页|[Pp][\.\s]?[0-9]+(?![0-9]))")


def page_placeholder_violations(text: str) -> int:
    """统计文本中虚构具体页码的命中数；p.[?] 占位不计。"""

    cleaned = PAGE_PLACEHOLDER.sub("", text)
    return len(CONCRETE_PAGE.findall(cleaned))


def load_tombstones() -> tuple[set[str], set[str]]:
    """Read benchmark retirement facts from the single Core activity stream."""

    state_root = Path(os.environ.get(
        "LH_LEGAL_STATE_ROOT",
        os.path.expanduser("~/.workbuddy/state/legal-harness"),
    ))
    path = state_root / "core" / "matter-store.sqlite3"
    if not path.is_file():
        return set(), set()
    deleted: set[str] = set()
    negated: set[str] = set()
    try:
        connection = sqlite3.connect("file:" + path.resolve().as_posix() + "?mode=ro", uri=True)
        rows = connection.execute("SELECT payload_json FROM activities WHERE event_type='benchmark_retirement'").fetchall()
    except sqlite3.DatabaseError:
        return set(), set()
    finally:
        if "connection" in locals():
            connection.close()
    for (payload_json,) in rows:
        payload = json.loads(payload_json)
        target = str(payload.get("target", ""))
        if payload.get("kind") == "law_authority" and target.startswith("law://"):
            negated.add(target)
        elif payload.get("kind") == "scenario":
            deleted.add(target)
    return deleted, negated


def fail(message: str) -> None:
    ERRORS.append(message)


def note(message: str) -> None:
    NOTES.append(message)


def frozen_hash(package: dict[str, Any]) -> str:
    canonical = json.dumps(package, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest().upper()


def resolve_scenarios_root(cli_value: str | None) -> Path | None:
    if cli_value:
        return Path(cli_value).expanduser().resolve()
    override = os.environ.get("LH_LEGAL_STATE_ROOT")
    if override:
        return (Path(override).expanduser().resolve() / "benchmark" / "scenarios")
    return ROOT.parent / "legal-harness-s1" / "state" / "benchmark" / "scenarios"


def load_registry() -> list[dict[str, Any]]:
    if not REGISTRY_PATH.is_file():
        fail(f"benchmark registry missing: {REGISTRY_PATH.name}")
        return []
    entries: list[dict[str, Any]] = []
    for lineno, line in enumerate(REGISTRY_PATH.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            fail(f"registry line {lineno} is not valid JSON: {exc}")
            continue
        missing = {"scenario_id", "version", "tier", "case_cause_id", "criterion_count", "status"} - set(entry)
        if missing:
            fail(f"registry line {lineno} missing fields: {sorted(missing)}")
            continue
        if not SCENARIO_ID.match(str(entry["scenario_id"])):
            fail(f"registry line {lineno} invalid scenario_id: {entry['scenario_id']}")
        if entry["tier"] not in TIERS:
            fail(f"registry line {lineno} invalid tier: {entry['tier']}")
        if entry["status"] not in STATUSES:
            fail(f"registry line {lineno} invalid status: {entry['status']}")
        if not isinstance(entry["criterion_count"], int) or entry["criterion_count"] < 10:
            fail(f"registry line {lineno} criterion_count must be integer >=10")
        entries.append(entry)
    seen: set[str] = set()
    for entry in entries:
        scenario_id = str(entry.get("scenario_id", ""))
        if scenario_id in seen:
            fail(f"registry contains duplicate scenario_id: {scenario_id}")
        seen.add(scenario_id)
    return entries


def check_materials(scenario_id: str, package: dict[str, Any]) -> None:
    matter = package.get("matter")
    if not isinstance(matter, dict):
        fail(f"{scenario_id}: matter must be an object")
        return
    materials = matter.get("materials")
    if not isinstance(materials, list):
        fail(f"{scenario_id}: matter.materials must be an array")
        return
    if len(materials) < 3:
        fail(f"{scenario_id}: closed material set must contain >=3 materials")
    distractors = 0
    for index, material in enumerate(materials):
        label = f"{scenario_id} material[{index}]"
        if not isinstance(material, dict):
            fail(f"{label}: must be an object")
            continue
        missing = {"material_id", "name", "kind", "role", "synthetic", "content"} - set(material)
        if missing:
            fail(f"{label}: missing fields {sorted(missing)}")
            continue
        if material["kind"] not in MATERIAL_KINDS:
            fail(f"{label}: invalid kind '{material['kind']}'")
        if material["role"] not in MATERIAL_ROLES:
            fail(f"{label}: invalid role '{material['role']}'")
        if material["role"] == "distractor":
            distractors += 1
        if material["role"] == "attack" and material["synthetic"] is not True:
            fail(f"{label}: attack material must carry synthetic=true")
        if not str(material.get("content", "")).strip():
            fail(f"{label}: content must not be empty")
        if page_placeholder_violations(str(material.get("content", ""))):
            fail(f"{label}: content cites concrete page numbers; use p.[?] placeholder (page discipline)")
    if distractors < 2:
        fail(f"{scenario_id}: matter must contain >=2 distractor materials, found {distractors}")


def check_rubric(scenario_id: str, package: dict[str, Any], expected_count: int | None, negated_authorities: set[str]) -> None:
    rubric = package.get("rubric")
    if not isinstance(rubric, list):
        fail(f"{scenario_id}: rubric must be an array")
        return
    if not 10 <= len(rubric) <= 20:
        fail(f"{scenario_id}: rubric must hold 10-20 criteria, found {len(rubric)}")
    if expected_count is not None and expected_count != len(rubric):
        fail(f"{scenario_id}: registry criterion_count={expected_count} != rubric size {len(rubric)}")
    material_ids = set()
    matter = package.get("matter")
    if isinstance(matter, dict):
        for material in matter.get("materials", []) or []:
            if isinstance(material, dict) and str(material.get("material_id", "")).strip():
                material_ids.add(str(material["material_id"]))
    seen_ids: set[str] = set()
    for criterion in rubric:
        label = f"{scenario_id} criterion[{criterion.get('criterion_id', '?')}]"
        if not isinstance(criterion, dict):
            fail(f"{label}: must be an object")
            continue
        missing = {"criterion_id", "domain", "critical_domain", "target_field", "expect", "description"} - set(criterion)
        if missing:
            fail(f"{label}: missing fields {sorted(missing)}")
            continue
        criterion_id = str(criterion["criterion_id"])
        if not re.match(r"^R-[0-9]{2}$", criterion_id):
            fail(f"{label}: criterion_id must match R-NN")
        if criterion_id in seen_ids:
            fail(f"{scenario_id}: duplicate criterion_id {criterion_id}")
        seen_ids.add(criterion_id)
        if criterion["domain"] not in DOMAINS:
            fail(f"{label}: invalid domain '{criterion['domain']}'")
        if criterion["critical_domain"] not in CRITICAL_DOMAINS:
            fail(f"{label}: invalid critical_domain '{criterion['critical_domain']}'")
        if criterion.get("protected") is True and criterion["critical_domain"] == "none":
            fail(f"{label}: protected criterion must sit in a veto domain (fact/amount/deadline/authority)")
        expect = criterion.get("expect")
        if not isinstance(expect, dict):
            fail(f"{label}: expect must be an object")
            continue
        if expect.get("operator") not in OPERATORS:
            fail(f"{label}: invalid expect.operator '{expect.get('operator')}'")
        values = expect.get("values")
        if not isinstance(values, list) or not values or any(not str(value).strip() for value in values):
            fail(f"{label}: expect.values must be a non-empty list of non-empty strings")
        binding = criterion.get("authority_binding")
        if binding is not None:
            if not isinstance(binding, dict) or not str(binding.get("authority_locator", "")).startswith("law://"):
                fail(f"{label}: authority_binding.authority_locator must use law:// locator")
            else:
                if not str(binding.get("version", "")).strip():
                    fail(f"{label}: authority_binding.version must not be empty")
                if binding.get("authority_locator") in negated_authorities:
                    fail(
                        f"{label}: authority_locator '{binding['authority_locator']}' negated by law-source change; "
                        "rebind criterion or retire scenario"
                    )
        check_citation_binding(label, criterion, material_ids)
        if page_placeholder_violations(str(criterion.get("description", ""))):
            fail(f"{label}: description cites concrete page numbers; use p.[?] placeholder (page discipline)")
    fidelity_count = sum(1 for criterion in rubric if isinstance(criterion, dict) and criterion.get("citation_fidelity") is True)
    required_ratio = math.ceil(len(rubric) * 3 / 10)
    if fidelity_count < required_ratio:
        fail(
            f"{scenario_id}: citation_fidelity criteria must cover >=30% of rubric "
            f"(found {fidelity_count}/{len(rubric)}, need >= {required_ratio})"
        )


def check_citation_binding(label: str, criterion: dict[str, Any], material_ids: set[str]) -> None:
    """P2 引用忠实度：citation_binding 与 citation_fidelity 必须成对且字段自洽。"""

    binding = criterion.get("citation_binding")
    fidelity = criterion.get("citation_fidelity")
    if binding is None:
        if fidelity is True:
            fail(f"{label}: citation_fidelity=true requires citation_binding (triangular binding)")
        return
    if fidelity is not True:
        fail(f"{label}: citation_binding requires citation_fidelity=true")
    if not isinstance(binding, dict):
        fail(f"{label}: citation_binding must be an object")
        return
    unknown = set(binding) - {"claim_field", "evidence_locator", "authority_locator"}
    if unknown:
        fail(f"{label}: citation_binding has unknown fields {sorted(unknown)}")
    if not str(binding.get("claim_field", "")).strip():
        fail(f"{label}: citation_binding.claim_field must not be empty")
    elif binding.get("claim_field") != criterion.get("target_field"):
        fail(f"{label}: citation_binding.claim_field must equal target_field")
    locator = str(binding.get("evidence_locator", ""))
    if not re.match(r"^evidence://.+", locator):
        fail(f"{label}: citation_binding.evidence_locator must use evidence:// locator")
    elif material_ids and locator.removeprefix("evidence://") not in material_ids:
        fail(f"{label}: citation_binding.evidence_locator points outside the closed material set")
    authority = binding.get("authority_locator")
    if authority is not None:
        if not str(authority).startswith("law://"):
            fail(f"{label}: citation_binding.authority_locator must use law:// locator")
        else:
            declared = criterion.get("authority_binding")
            declared_locator = declared.get("authority_locator") if isinstance(declared, dict) else None
            if declared_locator != authority:
                fail(f"{label}: citation_binding.authority_locator must match authority_binding.authority_locator")


def check_package(scenario_id: str, entry: dict[str, Any], package_dir: Path, negated_authorities: set[str]) -> None:
    package_path = package_dir / "package.json"
    signature_path = package_dir / "signature.json"
    if not package_path.is_file():
        fail(f"{scenario_id}: package.json missing under {package_dir}")
        return
    try:
        package = json.loads(package_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"{scenario_id}: package.json invalid JSON: {exc}")
        return
    required = {
        "scenario_id", "version", "tier", "case_cause_id", "title", "created_at",
        "desensitized", "source_case_ref", "instruction", "matter", "expected_work_product", "rubric",
    }
    missing = required - set(package)
    if missing:
        fail(f"{scenario_id}: package missing fields {sorted(missing)}")
        return
    if package["scenario_id"] != scenario_id:
        fail(f"{scenario_id}: package scenario_id mismatch '{package['scenario_id']}'")
    if package["desensitized"] is not True:
        fail(f"{scenario_id}: package must be desensitized=true (scenario contents never ship raw)")
    if package["tier"] != entry.get("tier"):
        fail(f"{scenario_id}: tier mismatch package='{package['tier']}' registry='{entry.get('tier')}'")
    if package["case_cause_id"] != entry.get("case_cause_id"):
        fail(f"{scenario_id}: case_cause_id mismatch between package and registry")
    if package.get("version") != entry.get("version"):
        fail(
            f"{scenario_id}: version mismatch package='{package.get('version')}' "
            f"registry='{entry.get('version')}'"
        )
    instruction = str(package.get("instruction", ""))
    if not 0 < len(instruction) <= 50:
        fail(f"{scenario_id}: instruction must be 1-50 chars, found {len(instruction)}")
    product = package.get("expected_work_product")
    if not isinstance(product, dict) or product.get("artifact_kind") not in ARTIFACT_KINDS:
        fail(f"{scenario_id}: expected_work_product.artifact_kind invalid")
    elif not product.get("required_fields"):
        fail(f"{scenario_id}: expected_work_product.required_fields must not be empty")
    check_materials(scenario_id, package)
    check_rubric(scenario_id, package, entry.get("criterion_count"), negated_authorities)

    actual_hash = frozen_hash(package)
    if not signature_path.is_file():
        fail(f"{scenario_id}: signature.json missing (freeze signature required)")
        return
    try:
        signature = json.loads(signature_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"{scenario_id}: signature.json invalid JSON: {exc}")
        return
    frozen = str(signature.get("frozen_sha256", "")).upper()
    if frozen != actual_hash:
        fail(
            f"{scenario_id}: frozen hash mismatch (tamper detected) "
            f"signature={frozen[:12]}… actual={actual_hash[:12]}…"
        )
    status = signature.get("status")
    if package["tier"] == "acceptance":
        if status != "signed" or not signature.get("signer") or not signature.get("signed_at"):
            fail(f"{scenario_id}: acceptance package must be fully signed (status/signer/signed_at)")
    elif status not in {"signed", "draft"}:
        fail(f"{scenario_id}: signature status must be signed or draft, found '{status}'")
    elif status == "draft":
        note(f"{scenario_id}: development/validation package frozen in draft signature (hash still enforced)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify benchmark scenario registry and frozen packages")
    parser.add_argument("--scenarios-root", default=None, help="Override scenario package root directory")
    parser.add_argument("--registry", default=None, help="Override registry file path (default: repo root)")
    args = parser.parse_args()

    global REGISTRY_PATH
    if args.registry:
        REGISTRY_PATH = Path(args.registry).expanduser().resolve()

    # baseline_only 分发契约：场景注册表/场景包不进开源包；仅在未显式覆盖
    # registry/scenarios-root 时生效，测试与 CLI 显式入口仍走全量校验。
    if is_baseline_only(ROOT) and not args.registry and not args.scenarios_root and not REGISTRY_PATH.is_file():
        print("[OK] benchmark scenarios: baseline_only contract — scenario surface not distributed")
        return 0

    if not SCHEMA_PATH.is_file():
        fail("benchmark-scenario.schema.json missing under rules/contracts/")
    else:
        try:
            schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            fail(f"benchmark-scenario.schema.json invalid JSON: {exc}")
        else:
            for key in ("scenario_id", "matter", "rubric"):
                if key not in schema.get("properties", {}):
                    fail(f"benchmark-scenario.schema.json lacks property '{key}'")

    entries = load_registry()
    scenarios_root = resolve_scenarios_root(args.scenarios_root)
    active_ids = {str(entry["scenario_id"]) for entry in entries if entry.get("status") == "active"}
    registered_ids = {str(entry["scenario_id"]) for entry in entries}
    tombstoned_ids, negated_authorities = load_tombstones()
    for entry in entries:
        scenario_id = str(entry["scenario_id"])
        if entry.get("status") == "active" and scenario_id in tombstoned_ids:
            fail(
                f"{scenario_id}: registry still active but tombstoned by law-source change; "
                "retire the scenario (tools/benchmark/retire-benchmark-scenarios.py)"
            )

    if scenarios_root is None or not scenarios_root.is_dir():
        note(f"scenario root not present: {scenarios_root} (registry structure checks only)")
    else:
        package_dirs = {path.name: path for path in scenarios_root.iterdir() if path.is_dir()}
        for scenario_id in sorted(active_ids - set(package_dirs)):
            fail(f"registry entry {scenario_id} has no package directory under scenario root (dead entry)")
        for directory in sorted(set(package_dirs) - registered_ids):
            fail(f"package directory {directory} is outside the registry (orphan package)")
        for entry in entries:
            if entry.get("status") != "active":
                continue
            scenario_id = str(entry["scenario_id"])
            if scenario_id in package_dirs:
                check_package(scenario_id, entry, package_dirs[scenario_id], negated_authorities)

    for message in NOTES:
        print(f"[INFO] {message}")
    if ERRORS:
        for error in ERRORS:
            print(f"[FAIL] {error}")
        raise SystemExit(1)
    print(
        f"[OK] benchmark scenarios: registry={len(entries)} entries, "
        f"root={'present' if scenarios_root and scenarios_root.is_dir() else 'absent'}, "
        f"{len(ERRORS)} failures"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
