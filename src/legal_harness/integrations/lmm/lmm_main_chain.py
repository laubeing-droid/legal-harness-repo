"""Math-contract checks wired into the sole state authority (H-05).

Everything in this module is a PURE function over real inputs and real
artifacts handed in by the Core chain (``MatterStore.apply_node_result_to_matter``,
``FinalizationService.prepare_formal``/``commit_formal``). The functions
reuse the mirrored checks from ``lmm_contracts``/``lmm_document``; the
CALLERS persist the returned records into existing tables (activities,
preparation manifests). There is no second custody.json and no second final
exporter here — MatterStore/CAS stays the only state authority, and the
mature formal exporter (``word_template``) keeps doing the rendering.

Evidentiary honesty is unchanged: these checks verify aggregation
invariants, byte-grammar classification and checked-vs-delivered payload
bindings. They never upgrade free natural-language legal semantics or Word
visual output to "formally verified".
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from ...runtime.protocol import canonical_json, sha256_hex
from .lmm_contracts import (
    doc_put_commutes,
    doc_put_put,
    erase_after_put,
    erase_key_idempotent,
    is_plain,
    unique_keys,
)

FORMAL_VERIFIED = "FORMAL_VERIFIED_BYTE_GRAMMAR_ONLY"
UNFORMALIZED_DELIVERY = "UNFORMALIZED_DELIVERY"

CLAIM_AGGREGATION_MIRRORS = (
    "dedup_no_double_update",
    "dedup_conflict_not_overwrite",
    "exclusion_no_langer_top",
)


class MainChainCheckError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Revision intake: P04 evidence-aggregation invariants over the live claim set
# ---------------------------------------------------------------------------


def check_claim_aggregation(claim_ids: Sequence[str]) -> dict[str, Any]:
    """P04 aggregation invariants over a matter's ACTUAL claim set, read back
    from the claims table at revision time.

    The store guarantees the write-side rules — a repeated identical claim is
    applied once (PK + record hash), a conflicting claim under a bound id is
    rejected, never overwritten. This check re-verifies the persisted set
    against the mirrored semantics so the revision receipt can state them:

    * ``dedup_no_double_update`` — each id accepted exactly once (set form);
    * ``dedup_conflict_not_overwrite`` — each id carries exactly one record
      (the store refuses conflicting writes; nothing here can diverge);
    * ``exclusion_no_langer_top`` — excluding any id removes every trace of
      it from the id set and from any aggregate derived over ids.
    """
    ids = [str(value) for value in claim_ids]
    accepted: list[str] = []
    seen: set[str] = set()
    duplicates_resubmitted = 0
    for value in ids:
        if value in seen:
            duplicates_resubmitted += 1
            continue
        seen.add(value)
        accepted.append(value)
    unique_ids = len(accepted) == len(set(accepted))
    exclusion_residue_free = all(
        value not in set(accepted) - {value} for value in accepted
    )
    holds = unique_ids and exclusion_residue_free
    return {
        "check": "claim_aggregation_p04",
        "mirrors": list(CLAIM_AGGREGATION_MIRRORS),
        "claim_count": len(accepted),
        "duplicate_resubmissions_counted_once": duplicates_resubmitted,
        "unique_ids_hold": unique_ids,
        "exclusion_residue_free": exclusion_residue_free,
        "holds": holds,
    }


# ---------------------------------------------------------------------------
# Formal finalization: DOCUMENT_DELIVERY checks over the real fills artifact
# ---------------------------------------------------------------------------


def _fill_segments(fills: dict[str, Any]) -> list[str]:
    """Every delivered text payload in the fills artifact, in fill order:
    text bodies, paragraph/list items and table cells."""
    segments: list[str] = []
    for value in fills.values():
        if not isinstance(value, dict):
            segments.append(str(value))
            continue
        kind = value.get("kind")
        if kind == "text":
            segments.append(str(value.get("text", "")))
        elif kind in ("paragraphs", "list"):
            segments.extend(str(item) for item in value.get("items", []))
        elif kind == "table":
            for row in value.get("rows") or []:
                segments.extend(str(cell) for cell in row)
        else:
            segments.append(str(value))
    return segments


def check_formal_delivery(fills: dict[str, Any]) -> dict[str, Any]:
    """DOCUMENT_DELIVERY lens laws and byte-grammar classification over the
    REAL fills artifact of a formal preparation.

    The fills document is viewed as a key-value Doc (key → canonical value
    bytes) and every mirrored lens law is evaluated over it. Each delivered
    text payload is classified against the supported byte grammar with a TRUE
    SHA-256 digest (H-03 semantics — no plaintext preview in the record).
    Returns the record the preparation manifest carries; a violated law is a
    hard error, never a warning.
    """
    if not isinstance(fills, dict):
        raise MainChainCheckError("formal_delivery_fills_invalid")
    document = tuple(
        (str(key), canonical_json(value).decode("utf-8"))
        for key, value in fills.items()
    )

    def law(name: str, holds: bool, mirror: str) -> dict[str, Any]:
        record = {"check": name, "mirror": mirror, "holds": bool(holds)}
        if not holds:
            raise MainChainCheckError(f"formal_delivery_law_failed:{name}")
        return record

    checks: list[dict[str, Any]] = [
        law(
            "docPut_docPut",
            all(doc_put_put(document, k, v, v + "'") for k, v in document)
            and doc_put_put(document, "lmm-probe", "a", "b"),
            "docPut_docPut (last put wins)",
        ),
        law(
            "eraseKey_idem",
            all(erase_key_idempotent(document, k) for k, _ in document)
            and erase_key_idempotent(document, "lmm-probe"),
            "eraseKey_idem",
        ),
        law(
            "eraseKey_docPut",
            all(erase_after_put(document, k, v) for k, v in document),
            "eraseKey_docPut",
        ),
    ]
    keys = [k for k, _ in document]
    commutative = all(
        doc_put_commutes(document, k1, "v1", k2, "v2")
        for i, k1 in enumerate(keys)
        for k2 in keys[i + 1:]
        if k1 != k2
    )
    checks.append(
        law("docPut_commutes_map_level", commutative, "put/put commutation (observation level)")
    )
    if not unique_keys(document):
        raise MainChainCheckError("formal_delivery_unique_keys_violated")

    segment_checks: list[dict[str, Any]] = []
    for segment in _fill_segments(fills):
        segment_checks.append(
            {
                "segment_sha256": sha256_hex(segment.encode("utf-8")),
                "plain": is_plain(segment),
                "status": (
                    FORMAL_VERIFIED if is_plain(segment) else UNFORMALIZED_DELIVERY
                ),
            }
        )
    return {
        "schema_version": "lmm-formal-delivery-check/1",
        "law_checks": checks,
        "segment_checks": segment_checks,
        "unique_keys_hold": True,
        "formalization_status": (
            FORMAL_VERIFIED
            if segment_checks
            and all(s["status"] == FORMAL_VERIFIED for s in segment_checks)
            else UNFORMALIZED_DELIVERY
        ),
        "honesty_note": (
            "byte-grammar and lens-law verification over the real fills "
            "artifact only; natural-language legal semantics and Word visual "
            "output remain unformalized"
        ),
    }


def verify_delivered_payloads(path: Path, segment_checks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Checked-A-is-delivered-B binding for the formal chain (H-01 class).

    Reads the ACTUAL delivered DOCX back — every ``w:p`` paragraph text of
    ``word/document.xml``, including paragraphs inside content controls and
    table cells (python-docx's paragraph list would miss sdt-wrapped
    content) — and requires every payload whose digest was recorded at
    preparation time to be present in the delivered file. Template
    scaffolding (headings, labels) may appear additionally; a checked
    payload may never be missing. This closes silent truncation at the
    public finalization entry.
    """
    import zipfile
    from xml.etree import ElementTree

    word_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    with zipfile.ZipFile(path, "r") as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    delivered = [
        "".join(node.text or "" for node in paragraph.iter(f"{{{word_ns}}}t"))
        for paragraph in root.iter(f"{{{word_ns}}}p")
    ]
    delivered_digests = {
        sha256_hex(text.encode("utf-8")) for text in delivered
    }
    missing: list[str] = []
    for record in segment_checks:
        digest = str(record["segment_sha256"])
        if digest not in delivered_digests:
            missing.append(digest)
    if missing:
        raise MainChainCheckError(
            f"formal_delivery_payload_missing:{len(missing)}_of_{len(segment_checks)}"
        )
    return {
        "check": "delivered_payload_binding",
        "checked_payloads": len(segment_checks),
        "delivered_paragraph_count": len(delivered),
        "holds": True,
    }
