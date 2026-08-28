#!/usr/bin/env python3
"""Verify the S0 dynamic disposition, host snapshot and traceability closure."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
INVENTORY_PATH = ROOT / "docs" / "upgrades" / "20260822-s0-current-disposition.jsonl"
TRACE_PATH = ROOT / "docs" / "upgrades" / "20260822-s0-current-traceability.jsonl"
HOST_PATH = ROOT / "docs" / "upgrades" / "20260822-s0-current-host-probe.json"
SUMMARY_PATH = ROOT / "docs" / "upgrades" / "20260822-s0-current-summary.json"
BUILDER_PATH = ROOT / "tools" / "inventory" / "build_s0_fact_freeze.py"
ALLOWED_CATEGORIES = {"tracked", "untracked", "ignored", "generated", "symlink", "junction", "reparse"}
ALLOWED_ACTIONS = {"keep", "rewrite", "migrate", "archive", "delete", "investigate"}
ALLOWED_TRACE_STATUS = {"governing", "completed", "closed_block", "completed_local", "closed_block_external"}
SELF_OUTPUT_PREFIX = "docs/upgrades/20260822-s0-current-"


def load_builder():
    spec = importlib.util.spec_from_file_location("s0_builder", BUILDER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load S0 builder")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name}:{line_number}: {exc}") from exc
        if not isinstance(value, dict):
            raise ValueError(f"{path.name}:{line_number}: object required")
        rows.append(value)
    return rows


def validate_inventory(rows: list[dict[str, Any]]) -> list[str]:
    failures: list[str] = []
    seen: set[str] = set()
    required = {"path", "categories", "generated", "git_mode", "bytes", "sha256", "disposition"}
    disposition_required = {"action", "owner", "consumer", "validation", "reason"}
    for index, row in enumerate(rows, 1):
        path = row.get("path")
        if set(row) != required:
            failures.append(f"inventory row {index} fields are not closed")
            continue
        if not isinstance(path, str) or not path or path in seen:
            failures.append(f"inventory row {index} path missing or duplicated: {path!r}")
            continue
        seen.add(path)
        categories = row.get("categories")
        if not isinstance(categories, list) or not categories or len(categories) != len(set(categories)):
            failures.append(f"{path}: categories must be non-empty and unique")
        elif not set(categories) <= ALLOWED_CATEGORIES or not set(categories) & {"tracked", "untracked", "ignored"}:
            failures.append(f"{path}: invalid or missing source category")
        generated = row.get("generated")
        if not isinstance(generated, bool) or generated != ("generated" in (categories or [])):
            failures.append(f"{path}: generated flag/category mismatch")
        if row.get("git_mode") is not None and (
            not isinstance(row["git_mode"], str) or len(row["git_mode"]) != 6 or not row["git_mode"].isdigit()
        ):
            failures.append(f"{path}: invalid git_mode")
        if not isinstance(row.get("bytes"), int) or row["bytes"] < 0:
            failures.append(f"{path}: invalid byte count")
        digest = row.get("sha256")
        if digest is not None and (
            not isinstance(digest, str) or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest)
        ):
            failures.append(f"{path}: invalid sha256")
        disposition = row.get("disposition")
        if not isinstance(disposition, dict) or set(disposition) != disposition_required:
            failures.append(f"{path}: disposition fields are not closed")
            continue
        if disposition.get("action") not in ALLOWED_ACTIONS:
            failures.append(f"{path}: invalid disposition action")
        for field in disposition_required - {"action"}:
            if not isinstance(disposition.get(field), str) or not disposition[field].strip():
                failures.append(f"{path}: empty disposition {field}")
    if rows != sorted(rows, key=lambda row: row["path"].encode("utf-8")):
        failures.append("inventory is not UTF-8 byte ordered")
    return failures


def compare_tracked(builder, rows: list[dict[str, Any]]) -> list[str]:
    failures: list[str] = []
    manifest_tracked = {row["path"]: row for row in rows if "tracked" in row["categories"]}
    index = builder.git_index(ROOT)
    current_tracked = set(index)
    if set(manifest_tracked) != current_tracked:
        missing = sorted(current_tracked - set(manifest_tracked))[:10]
        extra = sorted(set(manifest_tracked) - current_tracked)[:10]
        failures.append(f"tracked denominator drift: missing={missing} extra={extra}")
        return failures
    blob_digests = builder.git_blob_digests(ROOT, (object_id for _, object_id in index.values()))
    for path, row in manifest_tracked.items():
        mode, object_id = index[path]
        if row["git_mode"] != mode:
            failures.append(f"{path}: git mode drift")
        if path.startswith(SELF_OUTPUT_PREFIX):
            if row["bytes"] != 0 or row["sha256"] is not None:
                failures.append(f"{path}: self-describing output must use bytes=0 sha256=null")
            continue
        size, digest = blob_digests[object_id]
        if row["bytes"] != size or row["sha256"] != digest:
            failures.append(f"{path}: tracked bytes/hash drift")
    return failures


def compare_live(builder, rows: list[dict[str, Any]]) -> list[str]:
    current = builder.build_inventory(ROOT)
    if rows == current:
        return []
    current_by_path = {row["path"]: row for row in current}
    saved_by_path = {row["path"]: row for row in rows}
    missing = sorted(set(current_by_path) - set(saved_by_path))[:10]
    extra = sorted(set(saved_by_path) - set(current_by_path))[:10]
    changed = sorted(
        path for path in set(current_by_path) & set(saved_by_path) if current_by_path[path] != saved_by_path[path]
    )[:10]
    return [f"live denominator drift: missing={missing} extra={extra} changed={changed}"]


def validate_traceability(builder, rows: list[dict[str, Any]]) -> list[str]:
    failures: list[str] = []
    required = {"requirement_id", "requirement", "stage", "files", "schemas", "implementation", "tests", "gate", "receipt", "status"}
    ids: set[str] = set()
    for index, row in enumerate(rows, 1):
        if set(row) != required:
            failures.append(f"trace row {index} fields are not closed")
            continue
        requirement_id = row.get("requirement_id")
        if not isinstance(requirement_id, str) or not requirement_id or requirement_id in ids:
            failures.append(f"trace row {index} duplicate/missing requirement_id")
            continue
        ids.add(requirement_id)
        if row.get("status") not in ALLOWED_TRACE_STATUS:
            failures.append(f"{requirement_id}: invalid status")
        if row.get("stage") not in {f"S{i}" for i in range(11)}:
            failures.append(f"{requirement_id}: invalid stage")
        if not isinstance(row.get("requirement"), str) or not row["requirement"].strip():
            failures.append(f"{requirement_id}: empty requirement")
        for field in ("files", "schemas", "implementation", "tests", "gate", "receipt"):
            values = row.get(field)
            if not isinstance(values, list) or not values or len(values) != len(set(values)) or not all(isinstance(value, str) and value for value in values):
                failures.append(f"{requirement_id}: invalid {field}")
    plan = (ROOT / "docs" / "upgrades" / "20260819-production-one-shot-cutover-plan.md").read_text(encoding="utf-8")
    plan_ids = {requirement_id for requirement_id, _ in builder.parse_plan_requirements(plan)}
    missing_plan = sorted(plan_ids - ids)
    if missing_plan:
        failures.append(f"traceability omits plan requirements: {missing_plan}")
    required_s0 = {f"S0-{index:02d}" for index in range(1, 8)}
    required_waves = {f"S{index}-WAVE" for index in range(1, 11)}
    if not required_s0 <= ids or not required_waves <= ids:
        failures.append("traceability omits S0 requirements or S1-S10 wave rows")
    remediation = [row for row in rows if row["requirement_id"].startswith(("P0-", "P1-", "P2-"))]
    if any(row["status"] not in {"completed_local", "closed_block_external"} for row in remediation):
        failures.append("P0/P1/P2 traceability contains an unclosed status")
    if any(any(value.startswith("planned:") or value.startswith("pending:") for value in row[field]) for row in remediation for field in ("files", "schemas", "implementation", "tests", "gate", "receipt")):
        failures.append("P0/P1/P2 traceability still contains planned/pending placeholders")
    return failures


def validate_host(host: dict[str, Any], live: bool) -> list[str]:
    failures: list[str] = []
    required = {
        "schema_version", "observed_at", "source_head", "overall_status", "releaseable", "repo_inventory",
        "workbuddy", "repo_plugin_declaration", "official_registry", "legacy_install_copy", "hooks", "state",
        "block_reasons", "next_unblock_evidence",
    }
    if set(host) != required:
        failures.append("host probe fields are not closed")
        return failures
    if host.get("overall_status") != "CLOSED_BLOCK" or host.get("releaseable") is not False:
        failures.append("unqualified host must remain CLOSED_BLOCK/releaseable=false")
    if host["workbuddy"].get("file_version") != "5.3.14" or host["workbuddy"].get("qualified_for_production") is not False:
        failures.append("current WorkBuddy 5.3.14 block is not frozen")
    if host["official_registry"].get("legal_harness_keys") or host["official_registry"].get("enabled_legal_harness_keys"):
        failures.append("S0 snapshot unexpectedly claims an official legal-harness install")
    legacy = host["legacy_install_copy"]
    if legacy.get("exists"):
        if not legacy.get("root_skill_present") or legacy.get("matches_repo_plugin") is not False:
            failures.append("stale user-level install copy is not honestly recorded")
    elif legacy.get("root_skill_present") or legacy.get("matches_repo_plugin") is not False or legacy.get("plugin_sha256") is not None or legacy.get("files") not in (0, None) or legacy.get("directories") not in (0, None):
        failures.append("absent user-level install copy is not honestly recorded")
    hooks = host["hooks"]
    if hooks.get("probe_status") != "NOT_RUN_UNQUALIFIED_BUILD" or not hooks.get("missing_events"):
        failures.append("host event gaps are not closed as an external block")
    if hooks.get("raw_event_samples"):
        failures.append("S0 must not fabricate host event samples")
    if not host.get("block_reasons") or not host.get("next_unblock_evidence"):
        failures.append("host block lacks reasons or unblock evidence")
    if live:
        builder = load_builder()
        current = builder.build_host_probe(ROOT, builder.build_inventory(ROOT))
        comparisons = [
            ("workbuddy", "file_version"), ("workbuddy", "sha256"),
            ("official_registry", "legal_harness_keys"), ("official_registry", "enabled_legal_harness_keys"),
            ("legacy_install_copy", "exists"), ("legacy_install_copy", "files"),
            ("legacy_install_copy", "root_skill_present"), ("legacy_install_copy", "plugin_sha256"),
            ("hooks", "configured_events"), ("hooks", "missing_events"),
        ]
        for section, field in comparisons:
            if host[section].get(field) != current[section].get(field):
                failures.append(f"live host drift: {section}.{field}")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="also require ignored/reparse and host surface to match this machine")
    args = parser.parse_args()
    failures: list[str] = []
    for path in (INVENTORY_PATH, TRACE_PATH, HOST_PATH, SUMMARY_PATH, BUILDER_PATH):
        if not path.is_file():
            failures.append(f"missing required S0 asset: {path.relative_to(ROOT)}")
    if failures:
        for failure in failures:
            print(f"[FAIL] {failure}")
        return 1
    builder = load_builder()
    inventory = read_jsonl(INVENTORY_PATH)
    traceability = read_jsonl(TRACE_PATH)
    host = json.loads(HOST_PATH.read_text(encoding="utf-8"))
    summary = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
    failures.extend(validate_inventory(inventory))
    failures.extend(compare_tracked(builder, inventory))
    if args.live:
        failures.extend(compare_live(builder, inventory))
    failures.extend(validate_traceability(builder, traceability))
    failures.extend(validate_host(host, args.live))
    if summary.get("asset_entries") != len(inventory) or summary.get("traceability_rows") != len(traceability):
        failures.append("S0 summary counts drift")
    if summary.get("unclassified") != 0 or summary.get("host_status") != "CLOSED_BLOCK" or summary.get("releaseable") is not False:
        failures.append("S0 summary must state zero unclassified and closed host block")
    if failures:
        for failure in failures:
            print(f"[FAIL] {failure}")
        print(f"Summary: {len(failures)} S0 fact-freeze error(s)")
        return 1
    print(
        f"[OK] S0 fact freeze: assets={len(inventory)} trace_rows={len(traceability)} "
        f"unclassified=0 host=CLOSED_BLOCK live={args.live}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
