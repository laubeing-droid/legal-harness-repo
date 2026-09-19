"""关闭字段合同、权威配置读取和运行索引生成。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .. import _resources
from typing import Any

from .generated_contracts import (
    AGENT_NAMES,
    ROLE_CONTRACT_HASHES,
)




@dataclass(frozen=True)
class AgentContract:
    name: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]

def load_agent_contracts(root: Path | None = None) -> dict[str, AgentContract]:
    contracts: dict[str, AgentContract] = {}
    for name in AGENT_NAMES:
        path = (root or _resources.base_root()) / f"rules/role-contracts/{name}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("role_id") != name:
            raise ValueError(f"agent_name_mismatch:{name}")
        contract = AgentContract(
            name=name,
            inputs=tuple(data.get("inputs", [])),
            outputs=tuple(data.get("outputs", [])),
        )
        raw_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        if raw_hash != ROLE_CONTRACT_HASHES.get(name):
            raise ValueError(f"agent_contract_hash_drift:{name}")
        if not contract.inputs or not contract.outputs:
            raise ValueError(f"agent_contract_incomplete:{name}")
        contracts[name] = contract
    return contracts
