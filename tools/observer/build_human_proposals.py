#!/usr/bin/env python3
"""Convert redacted Core observation exports into non-executing human suggestions."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.runtime.protocol import canonical_json as _canonical  # noqa: E402

SUGGESTIONS = {
    "NODE_RETRY": "该能力出现重复尝试。建议人工检查任务边界、输入完整性和停止条件，再决定是否立项修改。",
    "NO_PROGRESS_STOP": "运行因无进展停止。建议人工核对缺失材料、外部服务和问题拆分是否足以支持继续。",
    "HOST_REJECTION": "宿主真实性门禁拒绝了运行。建议人工核验宿主版本、事件证据与工具限制，再决定是否施工。",
    "PROVIDER_BLOCK": "外部提供方未满足合同。建议人工核验可用性、版本、地域和时间边界，不要用旧内容兜底。",
    "QC_DEFECT": "质控发现可定位缺陷。建议人工按缺陷类型复查事实、依据、论证或文档检查，再决定修订范围。",
    "USER_FEEDBACK_SIGNAL": "收到用户反馈信号。建议人工回看对应能力的可观察结果，确认问题后再决定是否形成工程任务。",
}


def build(input_path: Path, output_path: Path, repository_root: Path) -> dict[str, Any]:
    input_path = input_path.resolve()
    output_path = output_path.resolve()
    repository_root = repository_root.resolve()
    if repository_root == output_path or repository_root in output_path.parents:
        raise ValueError("observer_output_must_be_external_to_repository")
    rows = []
    for number, line in enumerate(input_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        record = json.loads(line)
        if set(record) != {"event", "event_hash"}:
            raise ValueError(f"observer_export_fields_not_closed:{number}")
        event = record["event"]
        if hashlib.sha256(_canonical(event)).hexdigest() != record["event_hash"]:
            raise ValueError(f"observer_export_hash_invalid:{number}")
        if event["event_code"] not in SUGGESTIONS:
            raise ValueError(f"observer_event_code_unknown:{number}")
        rows.append(record)
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(row["event"]["event_code"], []).append(row["event_hash"])
    proposals = []
    now = datetime.now(UTC).isoformat()
    for code, hashes in sorted(grouped.items()):
        identity = hashlib.sha256(_canonical({"code": code, "hashes": sorted(hashes)})).hexdigest()
        proposals.append({
            "schema_version": "1.0", "proposal_id": f"proposal-{identity[:24]}",
            "based_on_event_hashes": sorted(hashes), "suggestion": SUGGESTIONS[code],
            "status": "PENDING_USER_DECISION", "created_at": now,
        })
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(output_path.suffix + ".tmp")
    temporary.write_bytes(b"".join(_canonical(row) + b"\n" for row in proposals))
    os.replace(temporary, output_path)
    return {"status": "PASS", "observation_count": len(rows), "proposal_count": len(proposals), "output": str(output_path)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--repository-root", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.input, args.output, args.repository_root), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
