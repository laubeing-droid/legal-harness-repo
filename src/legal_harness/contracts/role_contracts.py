"""Core contract helpers: role-contract hashes read from the closed rules sources."""

from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ROLE_ROOT = ROOT / "rules/role-contracts"


def _compute() -> dict[str, str]:
    hashes: dict[str, str] = {}
    for path in sorted(ROLE_ROOT.glob("*.json")):
        hashes[path.stem] = hashlib.sha256(path.read_bytes()).hexdigest()
    if set(hashes) != {
        "case-conductor", "intake-evidence-agent", "legal-research-agent",
        "drafting-agent", "adversarial-review-agent",
    }:
        raise RuntimeError("role_contract_surface_not_closed")
    return hashes


ROLE_CONTRACT_HASHES = _compute()
