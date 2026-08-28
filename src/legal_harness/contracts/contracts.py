"""关闭字段合同、权威配置读取和运行索引生成。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .generated_contracts import (
    AGENT_NAMES,
    ROLE_CONTRACT_HASHES,
)
from ..workbuddy_yaml import safe_load


ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class AgentContract:
    name: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    connectors: tuple[str, ...]
    owner: str
    execution_mode: str


def read_frontmatter(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        raise ValueError(f"frontmatter_missing:{path.as_posix()}")
    value = safe_load(text[4:].split("\n---\n", 1)[0])
    if not isinstance(value, dict):
        raise ValueError(f"frontmatter_invalid:{path.as_posix()}")
    return value


def load_agent_contracts(root: Path = ROOT) -> dict[str, AgentContract]:
    contracts: dict[str, AgentContract] = {}
    for name in AGENT_NAMES:
        path = root / f"rules/role-contracts/{name}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("role_id") != name:
            raise ValueError(f"agent_name_mismatch:{name}")
        contract = AgentContract(
            name=name,
            inputs=tuple(data.get("inputs", [])),
            outputs=tuple(data.get("outputs", [])),
            connectors=tuple(),
            owner=name,
            execution_mode="workbuddy_native_agent",
        )
        raw_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        if raw_hash != ROLE_CONTRACT_HASHES.get(name):
            raise ValueError(f"agent_contract_hash_drift:{name}")
        if not contract.inputs or not contract.outputs:
            raise ValueError(f"agent_contract_incomplete:{name}")
        contracts[name] = contract
    return contracts
