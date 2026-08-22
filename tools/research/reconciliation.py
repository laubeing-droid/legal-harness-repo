"""Deterministic critical amount/date reconciliation without legal parameters."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any


CRITICAL_TYPES = frozenset({"calculation", "deadline"})
DATE_PATTERNS = (
    re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)"),
    re.compile(r"(?<!\d)(\d{4})\u5e74(\d{1,2})\u6708(\d{1,2})\u65e5"),
)
NUMBER_PATTERN = re.compile(r"(?<![\d.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\d.])")


def reconcile_critical_values(
    claims: list[dict[str, Any]], document: str,
) -> dict[str, list[Any]]:
    """Compare sourced critical claim values with the final document."""

    document_dates = _dates(document)
    document_numbers = _numbers(_remove_dates(document))
    failures: list[str] = []
    open_gaps: list[dict[str, Any]] = []
    for claim in claims:
        if claim.get("claim_type") not in CRITICAL_TYPES:
            continue
        claim_id = str(claim.get("claim_id") or "unknown")
        proposition = str(claim.get("proposition") or "")
        if not claim.get("source_locator"):
            open_gaps.append({
                "gap_id": f"critical-value-source-{claim_id}",
                "category": "evidence",
                "severity": "medium",
                "affected_claim_ids": [claim_id],
                "prohibited_assertions": [],
                "allowed_wording": ["critical amount or date lacks a source locator"],
                "resolution_state": "open",
                "owner": "review-synthesis-agent",
                "message": f"critical_value_source_missing:{claim_id}",
            })
            continue
        claim_dates = _dates(proposition)
        for value in sorted(claim_dates - document_dates):
            failures.append(f"critical_value_drift:{claim_id}:date:{value}")
        claim_numbers = _numbers(_remove_dates(proposition))
        for value in sorted(claim_numbers - document_numbers, key=Decimal):
            failures.append(f"critical_value_drift:{claim_id}:number:{value}")
    return {"failures": sorted(set(failures)), "open_gaps": open_gaps}


def _dates(text: str) -> set[str]:
    values: set[str] = set()
    for pattern in DATE_PATTERNS:
        for year, month, day in pattern.findall(text):
            values.add(f"{int(year):04d}-{int(month):02d}-{int(day):02d}")
    return values


def _remove_dates(text: str) -> str:
    result = text
    for pattern in DATE_PATTERNS:
        result = pattern.sub(" ", result)
    return result


def _numbers(text: str) -> set[str]:
    values: set[str] = set()
    for raw in NUMBER_PATTERN.findall(text):
        try:
            value = Decimal(raw.replace(",", ""))
        except InvalidOperation:
            continue
        values.add(format(value.normalize(), "f"))
    return values
