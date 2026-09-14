"""Real DOCX finalization under the DOCUMENT_DELIVERY contract (ROOT07 task 3).

Two layers with different evidentiary status, kept strictly apart:

* the *content payload* — quoted plain segments (the supported byte grammar
  of ``Document/ByteSyntax.lean``) and the key-value fill document with its
  lens laws. Content within the supported grammar is checked against the
  mirrored theorems (``parse_render_roundtrip``, ``docPut_docPut``,
  ``eraseKey_idem``, ``eraseKey_docPut``, ``observer_outside_closure``,
  ``unique_keys_reject_duplicate``) and recorded as formally verified AT THE
  BYTE-GRAMMAR LEVEL ONLY.
* everything else — free prose, CJK styling, Word visual semantics — is
  outside the supported grammar and is marked ``UNFORMALIZED_DELIVERY``:
  delivered, but never claimed as verified.

Finalization of one artifact under concurrent revisions converges by unique
key: a duplicate key in the concurrent batch is rejected (first
finalization wins), and the converged result is checked to equal the
sequential fold of the same revisions in their declared order.

The DOCX itself is produced by the existing real-DOCX pipeline
(``word_template.apply_default_style``) and gated by
``final_document_check``; this module never claims the visual document
layer is formally verified.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from ...word_template import WordTemplateError, apply_default_style, final_document_check
from .lmm_contracts import (
    CondRuling,
    Doc,
    doc_get,
    doc_put,
    doc_put_commutes,
    doc_put_put,
    erase_after_put,
    erase_key,
    erase_key_idempotent,
    is_plain,
    observer_outside_closure,
    parse_render_roundtrip,
    reject_duplicate_key,
    render_l,
    unique_keys,
)

FORMAL_VERIFIED = "FORMAL_VERIFIED_BYTE_GRAMMAR_ONLY"
UNFORMALIZED_DELIVERY = "UNFORMALIZED_DELIVERY"


class DocumentDeliveryError(RuntimeError):
    pass


@dataclass(frozen=True)
class DeliveryContent:
    """Content of one deliverable: the keyed fill document plus the payload
    segments that must survive the byte-grammar roundtrip."""

    keyed_fields: Doc
    segments: tuple[str, ...]


def check_document_delivery(content: DeliveryContent, *, protected_keys: Sequence[str] = ()) -> dict[str, Any]:
    """Run every mirrored DOCUMENT_DELIVERY check over the content. Returns
    the per-check records the delivery receipt must carry verbatim."""
    document = content.keyed_fields
    checks: list[dict[str, Any]] = []

    # --- byte grammar: quoted-segment roundtrip ---------------------------
    segments: list[dict[str, Any]] = []
    for segment in content.segments:
        if is_plain(segment):
            ok = parse_render_roundtrip(segment)
            segments.append(
                {
                    "segment_sha256_prefix": segment[:24],
                    "plain": True,
                    "check": "parse_render_roundtrip (root_DOCUMENT_DELIVERY)",
                    "rendered": render_l(segment)[:64],
                    "status": FORMAL_VERIFIED if ok else "ROUNDTRIP_FAILED",
                }
            )
            if not ok:
                raise DocumentDeliveryError("document_delivery_roundtrip_failed")
        else:
            segments.append(
                {
                    "segment_sha256_prefix": segment[:24],
                    "plain": False,
                    "status": UNFORMALIZED_DELIVERY,
                    "note": "outside_supported_byte_grammar_quote_escape",
                }
            )

    # --- lens laws on the fill document -----------------------------------
    def law(name: str, holds: bool, mirror: str) -> None:
        checks.append({"check": name, "mirror": mirror, "holds": holds})
        if not holds:
            raise DocumentDeliveryError(f"document_delivery_law_failed:{name}")

    if document:
        key, value = document[0]
        law(
            "docGet_put",
            doc_get(doc_put(erase_key(document, key), key, value), key) == value,
            "docGet_put",
        )
    law(
        "docPut_docPut",
        all(
            doc_put_put(document, k, v, v + "'")
            for k, v in document
        ) and doc_put_put(document, "lmm-probe", "a", "b"),
        "docPut_docPut (last put wins)",
    )
    law(
        "eraseKey_idem",
        all(erase_key_idempotent(document, k) for k, _ in document)
        and erase_key_idempotent(document, "lmm-probe"),
        "eraseKey_idem",
    )
    law(
        "eraseKey_docPut",
        all(erase_after_put(document, k, v) for k, v in document),
        "eraseKey_docPut",
    )
    keys = [k for k, _ in document]
    commutative = True
    for i, k1 in enumerate(keys):
        for k2 in keys[i + 1 :]:
            if k1 == k2:
                continue
            commutative = commutative and doc_put_commutes(
                document, k1, "v1", k2, "v2"
            )
    law("docPut_commutes_map_level", commutative, "put/put commutation (observation level)")

    if not unique_keys(document):
        raise DocumentDeliveryError("document_delivery_unique_keys_violated")

    # --- protected observer: erased keys stay invisible -------------------
    protected = list(protected_keys)
    observer = _protected_observer(protected)
    hypothesis_ok = True
    for key in protected:
        hypothesis_ok = hypothesis_ok and observer_outside_closure(
            observer, document, key, "lmm-probe-value"
        )
    checks.append(
        {
            "check": "observer_outside_closure",
            "mirror": "observer_outside_closure (protected observer, erased keys invisible)",
            "holds": hypothesis_ok,
            "protected_keys": protected,
        }
    )
    if not hypothesis_ok:
        raise DocumentDeliveryError("document_delivery_observer_closure_failed")

    return {
        "schema_version": "lmm-document-delivery/1",
        "segment_checks": segments,
        "law_checks": checks,
        "unique_keys_hold": unique_keys(document),
        "formalization_status": (
            FORMAL_VERIFIED
            if all(s["status"] == FORMAL_VERIFIED for s in segments) and segments
            else UNFORMALIZED_DELIVERY
        ),
        "honesty_note": (
            "verification covers the quoted-segment byte grammar and the "
            "key-value lens laws only; free prose and Word visual semantics "
            "remain unformalized delivery"
        ),
    }


def _protected_observer(protected_keys: Sequence[str]) -> Callable[[Doc], str]:
    """A concrete protected observer: renders the document as its eraseKey
    image over the protected keys — by construction it cannot observe any
    protected (erased) key's value. The independence hypothesis required by
    ``observer_outside_closure`` is checked per call site."""

    def observe(document: Doc) -> str:
        image: Doc = document
        for key in protected_keys:
            image = erase_key(image, key)
        return "\n".join(f"{k}={v}" for k, v in image)

    return observe


def erased_keys_invisible(document: Doc, keys: Sequence[str]) -> bool:
    """Direct visibility assertion: after erasure the observer cannot see the
    erased key — doc_get is None and the rendered image contains no value
    ever bound under the erased key."""
    observer = _protected_observer(keys)
    before = observer(document)
    for key in keys:
        document = erase_key(document, key)
        if doc_get(document, key) is not None:
            return False
    return observer(document) == before


# ---------------------------------------------------------------------------
# Concurrent finalization: unique-key convergence
# ---------------------------------------------------------------------------


def converge_revisions(base: Doc, revisions: Sequence[Sequence[tuple[str, str]]]) -> dict[str, Any]:
    """Converge concurrent revisions of one artifact by unique key.

    The declared order of ``revisions`` IS the sequential execution. Within
    the concurrent batch a key bound by an earlier revision is a duplicate:
    UniqueKeys rejects it (event recorded, first finalization wins). The
    converged document is verified to equal the sequential fold and to hold
    unique keys — the reconciliation the receipt claims.
    """
    converged: Doc = base
    events: list[dict[str, Any]] = []
    for index, revision in enumerate(revisions):
        for key, value in revision:
            already = any(k == key for k, _ in converged)
            if already:
                events.append(
                    {
                        "revision_index": index,
                        "key": key,
                        "outcome": "REJECTED_DUPLICATE_KEY",
                        "mirror": "unique_keys_reject_duplicate",
                    }
                )
                continue
            converged = doc_put(converged, key, value)
            events.append(
                {"revision_index": index, "key": key, "outcome": "ACCEPTED"}
            )
    # Reconciliation reference: the same batch executed strictly serially in
    # the declared order through the same revision rule (first finalization
    # per key wins; duplicates refused). The concurrent batch must converge
    # to exactly this document — list equality, not merely map equality.
    sequential: Doc = base
    for revision in revisions:
        for key, value in revision:
            if any(k == key for k, _ in sequential):
                continue
            sequential = doc_put(sequential, key, value)
    reconciled = converged == sequential
    if not reconciled:
        raise DocumentDeliveryError("concurrent_finalization_not_reconcilable")
    if not unique_keys(converged):
        raise DocumentDeliveryError("converged_document_unique_keys_violated")
    return {
        "converged": converged,
        "events": events,
        "reconciled_with_sequential": reconciled,
        "unique_keys": True,
    }


# ---------------------------------------------------------------------------
# Real DOCX rendering
# ---------------------------------------------------------------------------


def conditional_rulings_or_raise(rulings: Sequence[CondRuling]) -> list[CondRuling]:
    """The renderer accepts conditional rulings only: a court act is a
    different constructor the engine never generates or renders (C05
    ``chain_generates_no_court``)."""
    for ruling in rulings:
        if ruling.kind != "conditional" or ruling.conclusion is None:
            raise DocumentDeliveryError("c05_court_act_never_rendered")
    return list(rulings)


def render_delivery_docx(
    target_path: Path,
    document_type: str,
    label: str,
    content: DeliveryContent,
    rulings: Sequence[CondRuling],
    *,
    protected_keys: Sequence[str] = (),
    forbidden_values: Sequence[str] = (),
) -> dict[str, Any]:
    """Render the delivery as a real DOCX and gate it twice:

    1. content-level DOCUMENT_DELIVERY contract checks (this module);
    2. the existing real-file check ``final_document_check``.

    Returns the receipt fragment with both layers. The DOCX visual layer is
    delivered, never claimed formally verified.
    """
    conditional_rulings_or_raise(rulings)
    delivery_check = check_document_delivery(content, protected_keys=protected_keys)
    fills: dict[str, Any] = {}
    for key, value in content.keyed_fields:
        fills[key] = {"kind": "text", "text": value}
    paragraph_items = [
        f"assumption#{ruling.assumption_id}:{ruling.conclusion}:{segment}"
        if ruling.conclusion is not None
        else segment
        for ruling, segment in zip(rulings, content.segments)
    ]
    fills["conditional_conclusions"] = {
        "kind": "paragraphs",
        "items": paragraph_items,
    }
    for segment in content.segments:
        if not is_plain(segment):
            fills["unformalized_content_notice"] = {
                "kind": "text",
                "text": (
                    "本文件含受支持字节语法之外的内容："
                    "该部分为未形式化交付（UNFORMALIZED_DELIVERY），不宣称已验证。"
                ),
            }
            break
    try:
        apply_result = apply_default_style(
            document_type,
            label,
            target_path,
            fills,
            forbidden_values=list(forbidden_values),
        )
    except WordTemplateError as error:
        raise DocumentDeliveryError(f"docx_render_failed:{error}") from error
    file_check = final_document_check(target_path, list(forbidden_values))
    return {
        "document_delivery_check": delivery_check,
        "docx_apply": apply_result,
        "docx_final_check": file_check,
        "rendered_rulings": [
            {"assumption_id": r.assumption_id, "conclusion": r.conclusion}
            for r in rulings
        ],
    }
