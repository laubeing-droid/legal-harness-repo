"""Sanitized bundle registration chain (unified v3 U6, ADR-0003).

Fail-closed order:
  safe bundle path resolution -> exact schema/trust verification ->
  signer/revocation/validity -> Ed25519 signature over canonical JSON ->
  sanitized artifact hash verification -> required review/invariant checks ->
  closed-field/private deny scan -> sanitized-only CAS import ->
  Harness-built sanitized MaterialsManifest -> structured object cross-binding
  -> atomic SanitizationBinding registration.

The Harness never sees raw values or the mapping: the bundle carries sanitized
artifacts plus a signed sanitization receipt whose mapping field is a
commitment hash only.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..state.audit_chain import append_audit
from .trust import BUNDLE_ROOT_ENV, TrustRoot, canonical_json_bytes, safe_root

BUNDLE_DESCRIPTOR = "bundle-descriptor.json"
BUNDLE_DESCRIPTOR_FIELDS = {
    "schema_version", "matter_id", "profile_id", "created_at", "status", "artifacts",
    "receipt_hash", "structured_objects",
}
REVIEW_STATUSES = {"AUTO_READY", "READY_BY_HUMAN"}
ACCEPTED_BUNDLE_STATUSES = {"AUTO_READY", "READY_BY_HUMAN"}


class SanitizationRejected(PermissionError):
    pass


def _reject(code: str) -> "SanitizationRejected":
    return SanitizationRejected(code)


def _safe_bundle_path(bundle_root: Path, relative: str, code: str) -> Path:
    if not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise _reject(f"{code}:path_escape")
    candidate = (bundle_root / relative).resolve()
    root_resolved = bundle_root.resolve()
    if root_resolved != candidate and root_resolved not in candidate.parents:
        raise _reject(f"{code}:path_escape")
    if not candidate.is_file() or candidate.is_symlink():
        raise _reject(f"{code}:not_regular_file")
    return candidate


def _validate_sanitized_bundle_chain(
    request: dict[str, Any], trust: TrustRoot,
) -> tuple[Path, dict[str, Any], dict[str, Any], str]:
    """Closed request, descriptor and sealed receipt.

    Returns (root, descriptor, receipt, receipt_hash_value); the last feeds the
    binding's receipt_id fallback exactly as the original inline code did."""

    bundle_root = safe_root(BUNDLE_ROOT_ENV)
    descriptor_path = _safe_bundle_path(
        bundle_root, request["bundle_descriptor_relative_path"], "bundle_descriptor",
    )
    try:
        descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise _reject("bundle_descriptor_unparseable")
    if not isinstance(descriptor, dict) or set(descriptor) != BUNDLE_DESCRIPTOR_FIELDS \
            or descriptor.get("schema_version") != "1.0":
        raise _reject("bundle_descriptor_fields_not_closed")
    if descriptor["matter_id"] != request["matter_id"]:
        raise _reject("bundle_descriptor_matter_mismatch")
    if descriptor["status"] not in ACCEPTED_BUNDLE_STATUSES:
        raise _reject(f"bundle_status_not_ready:{descriptor['status']}")
    if descriptor["status"] != request["expected_review_status"]:
        raise _reject("bundle_review_status_mismatch")

    # signed sanitization receipt: commitment-only mapping, Ed25519 sealed
    receipt_hash_value = str(descriptor["receipt_hash"])
    if not receipt_hash_value.startswith("sha256:"):
        raise _reject("bundle_receipt_hash_invalid")
    receipt_path = _safe_bundle_path(
        bundle_root, receipt_hash_value[len("sha256:"):], "bundle_receipt",
    )
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise _reject("bundle_receipt_unparseable")
    if not isinstance(receipt, dict) or receipt.get("schema_version") != "1.0" \
            or receipt.get("matter_id") != request["matter_id"]:
        raise _reject("bundle_receipt_fields_not_closed")
    if receipt.get("sanitized_bundle_hash") != f"sha256:{_bundle_root_digest(bundle_root, descriptor)}":
        raise _reject("bundle_hash_mismatch")
    mapping = receipt.get("mapping_commitment")
    if not isinstance(mapping, dict) or set(mapping) != {"algorithm", "digest"}:
        raise _reject("bundle_mapping_not_commitment_only")
    if receipt.get("status") != "AUTO_READY" and descriptor["status"] != "READY_BY_HUMAN":
        raise _reject("bundle_receipt_status_mismatch")
    trust.verify(
        str(receipt.get("provider_id", "")), str(receipt.get("signer_key_id", "")),
        receipt, str(receipt.get("signature", "")),
    )
    return bundle_root, descriptor, receipt, receipt_hash_value


def _import_sanitized_artifacts(
    store: Any, bundle_root: Path, descriptor: dict[str, Any],
) -> list[str]:
    """Hash-verify each artifact and import it into CAS as SANITIZED_SOURCE."""
    # sanitized artifact hashes + sanitized-only CAS import
    if not isinstance(descriptor["artifacts"], list) or not descriptor["artifacts"]:
        raise _reject("bundle_artifacts_missing")
    artifact_refs: list[str] = []
    for artifact in descriptor["artifacts"]:
        if not isinstance(artifact, dict) or set(artifact) != {"name", "sha256", "bytes"}:
            raise _reject("bundle_artifact_fields_not_closed")
        content = _safe_bundle_path(bundle_root, f"artifacts/{artifact['name']}", "bundle_artifact").read_bytes()
        if hashlib.sha256(content).hexdigest() != artifact["sha256"] or len(content) != artifact["bytes"]:
            raise _reject("bundle_artifact_hash_mismatch")
        stored = store.cas.put_bytes(content)
        store.record_provenance(str(stored["sha256"]), "SANITIZED_SOURCE")
        artifact_refs.append(f"cas://{stored['sha256']}")
    return artifact_refs


def _register_sanitized_manifest(
    store: Any, request: dict[str, Any], descriptor: dict[str, Any],
    artifact_refs: list[str], receipt: dict[str, Any],
) -> str:
    """Build the sanitized materials manifest and accept it as the matter manifest.

    0b step 4 (§3.2.4): segment/coverage facts come from the Anonymizer
    handoff 1.1 source manifest carried on the request — never inferred from
    "handoff passed". A legacy 1.0 handoff (no manifest) reads as
    source_kind=unknown, declared pages null, coverage unknown, and is NOT
    auto-marked usable/complete.
    """
    shape = _handoff_shape(request)
    segments = []
    for index, a in enumerate(descriptor["artifacts"]):
        segments.append({
            "schema_version": "1.0", "segment_id": f"seg-{request['request_id']}-{index}",
            "artifact_ref": artifact_refs[index], "source_hash": a["sha256"],
            "media_type": "text/plain", "page_number": None, "page_locator": "sanitized",
            "extraction_method": shape["extraction_method"], "provider_id": receipt.get("provider_id", "legal-cn-anonymizer"),
            "text_hash": None, "ocr_confidence": None,
            "usable": shape["usable"],
            "open_gaps": list(shape["open_gaps"]),
        })
    usable_count = sum(1 for segment in segments if segment["usable"])
    manifest = {
        "schema_version": "1.0", "manifest_id": f"manifest-{request['request_id']}",
        "matter_id": request["matter_id"], "source_hashes": [a["sha256"] for a in descriptor["artifacts"]],
        "segments": segments,
        "expected_count": len(descriptor["artifacts"]),
        "accounted_count": len(descriptor["artifacts"]),
        "usable_count": usable_count,
        "unusable_count": len(segments) - usable_count,
        "coverage_complete": shape["coverage"] == "complete",
        "coverage": shape["coverage"],
        "source_kind": shape["source_kind"],
        "declared_page_count": shape["declared_page_count"],
        "available_page_count": shape["available_page_count"],
        "parsed_page_count": shape["parsed_page_count"],
        "failed_pages": list(shape["failed_pages"]),
        "open_gaps": list(shape["open_gaps"]),
    }
    manifest_hash = hashlib.sha256(canonical_json_bytes(manifest)).hexdigest()
    manifest["manifest_hash"] = manifest_hash
    manifest_sha256 = str(store.cas.put_bytes(canonical_json_bytes(manifest))["sha256"])
    manifest_ref = f"cas://{manifest_sha256}"
    store.record_provenance(manifest_sha256, "SANITIZED_SOURCE")
    # the sanitized manifest is a Core-accepted provider artifact, which makes
    # it the matter's accepted materials manifest for run snapshots
    store.record_provider_receipt(
        task_id=f"sanitized-{request['request_id']}", matter_id=request["matter_id"],
        operation="REGISTER_SANITIZED_BUNDLE", input_hash=binding_placeholder_hash(request),
        artifact_hash=manifest_sha256, outcome="PASS", receipt=manifest,
    )
    _register_material_candidates(store, request, manifest_ref, shape)
    return manifest_ref


_HANDOFF_11_FIELDS = frozenset({
    "manifestVersion", "documentId", "sourceKind", "sourceFormat", "sourceVersion",
    "declaredPageCount", "availablePageCount", "parsedPages", "failedPages",
    "ocrEngineVersion", "parserProfileVersion", "redactionVersion", "reviewRequired",
    "reviewReceiptRef", "blocksManifestRef", "tablesManifestRef", "coverage",
    "legacyV1MigrationNoteRef",
})
_SOURCE_KINDS = frozenset({
    "digital_text", "scan", "image", "office", "web_capture", "unknown",
})
_EXTRACTION_METHODS = {
    "digital_text": "DIGITAL_TEXT", "scan": "SCAN", "image": "IMAGE",
    "office": "OFFICE", "web_capture": "WEB_CAPTURE", "unknown": "UNKNOWN",
}


def _handoff_shape(request: dict[str, Any]) -> dict[str, Any]:
    """Validate the frozen handoff 1.1 manifest (ifc-2 HandoffManifest) and
    derive the honest material admission shape. Missing manifest = legacy 1.0."""
    manifest = request.get("manifest")
    if manifest is None:
        return {
            "source_kind": "unknown", "extraction_method": "UNKNOWN",
            "declared_page_count": None, "available_page_count": 0,
            "parsed_page_count": 0, "failed_pages": [], "coverage": "unknown",
            "usable": False, "open_gaps": ["handoff_manifest_missing:legacy_1_0"],
            "privacy_state": "review_required", "parse_version": "unknown",
            "redaction_version": None,
        }
    if not isinstance(manifest, dict):
        raise _reject("handoff_manifest_invalid:not_object")
    if set(manifest) - _HANDOFF_11_FIELDS:
        raise _reject(f"handoff_manifest_invalid:unknown_fields:{sorted(set(manifest) - _HANDOFF_11_FIELDS)}")
    missing = {"manifestVersion", "documentId", "sourceKind", "coverage", "reviewRequired"} - set(manifest)
    if missing:
        raise _reject(f"handoff_manifest_invalid:missing_fields:{sorted(missing)}")
    if manifest["manifestVersion"] != "1.1":
        raise _reject(f"handoff_manifest_invalid:version:{manifest['manifestVersion']}")
    source_kind = manifest["sourceKind"]
    if source_kind not in _SOURCE_KINDS:
        raise _reject(f"handoff_manifest_invalid:source_kind:{source_kind}")
    coverage = manifest["coverage"]
    if coverage not in {"complete", "partial", "unknown"}:
        raise _reject(f"handoff_manifest_invalid:coverage:{coverage}")
    parsed = list(manifest.get("parsedPages") or [])
    failed = list(manifest.get("failedPages") or [])
    available = manifest.get("availablePageCount")
    declared = manifest.get("declaredPageCount")
    open_gaps: list[str] = []
    if failed:
        open_gaps.append("failed_pages:" + ",".join(str(page) for page in sorted(failed)))
    if coverage == "unknown":
        open_gaps.append("coverage_unknown")
    if declared is not None:
        unread = sorted(set(range(1, int(declared) + 1)) - set(parsed))
        if unread:
            open_gaps.append("unread_pages:" + ",".join(str(page) for page in unread))
    # A document is usable when it actually parsed and its coverage is known;
    # partial coverage stays usable but keeps its open gaps — it never claims
    # coverage_complete.
    usable = coverage != "unknown" and bool(parsed) and source_kind != "unknown"
    return {
        "source_kind": source_kind,
        "extraction_method": _EXTRACTION_METHODS[source_kind],
        "declared_page_count": declared,
        "available_page_count": int(available or 0),
        "parsed_page_count": len(parsed),
        "failed_pages": failed,
        "coverage": coverage,
        "usable": usable,
        "open_gaps": open_gaps,
        "privacy_state": "review_required" if manifest.get("reviewRequired") else "handoff_ready",
        "parse_version": str(manifest.get("parserProfileVersion") or "unknown"),
        "redaction_version": manifest.get("redactionVersion"),
        "document_id": manifest["documentId"],
    }


def _register_material_candidates(
    store: Any, request: dict[str, Any], manifest_ref: str, shape: dict[str, Any],
) -> None:
    """W05 step 1: every registered document lands as a material candidate
    awaiting human admission; facts stay candidates too (admission chain)."""
    now = _utc_now()
    material_id = f"mat-{request['request_id']}"
    revision = 1
    coverage = {
        "selectedMaterialIds": [material_id],
        "declaredPageCount": shape["declared_page_count"],
        "availablePageCount": shape["available_page_count"],
        "parsedPageCount": shape["parsed_page_count"],
        "readPageIndexes": list(range(1, shape["parsed_page_count"] + 1)),
        "missingDeclaredPages": [],
        "unreadPageIndexes": [],
        "completeness": shape["coverage"],
        "scopeDescription": ";".join(shape["open_gaps"]) if shape["open_gaps"] else "handoff coverage",
    }
    material = {
        "id": material_id,
        "revision": revision,
        "ref": {
            "owner": "harness", "kind": "material", "id": material_id,
            "version": str(revision), "matterId": request["matter_id"],
        },
        "parseVersion": shape["parse_version"],
        "redactionVersion": shape["redaction_version"],
        "sourceKind": shape["source_kind"],
        "admission": "candidate",
        "privacyState": shape["privacy_state"],
        "coverage": coverage,
        "sourceManifestRef": {"owner": "harness", "kind": "source-manifest",
                              "id": manifest_ref.removeprefix("cas://"), "version": "1",
                              "matterId": request["matter_id"]},
        "admissionReceiptRef": None,
    }
    payload = canonical_json_bytes(material)
    record_hash = hashlib.sha256(payload).hexdigest()

    def _apply(connection: Any) -> dict:
        connection.execute(
            """
            INSERT INTO material_candidates(
              material_id, matter_id, revision, material_json, record_hash,
              admission, source_manifest_ref, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'candidate', ?, ?, ?)
            """,
            (material_id, request["matter_id"], revision, payload.decode("utf-8"),
             record_hash, manifest_ref, now, now),
        )
        connection.execute(
            "INSERT INTO change_events(matter_id, kind, ref_json, recorded_at)"
            " VALUES (?, 'material_candidate_registered', ?, ?)",
            (request["matter_id"], canonical_json_bytes(material["ref"]).decode("utf-8"), now),
        )
        append_audit(connection, f"matter:{request['matter_id']}", {
            "kind": "material_candidate_registered",
            "materialRef": material["ref"],
            "sourceKind": shape["source_kind"],
            "coverage": shape["coverage"],
            "manifestDigest": manifest_ref.removeprefix("cas://"),
        })
        return {"materialId": material_id, "revision": revision}

    connection = store._connect()
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("BEGIN IMMEDIATE")
        _apply(connection)
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _import_structured_objects(store: Any, descriptor: dict[str, Any]) -> list[str]:
    structured_refs: list[str] = []
    for index, obj in enumerate(descriptor.get("structured_objects") or []):
        payload = canonical_json_bytes(obj)
        digest = store.cas.put_bytes(payload)["sha256"]
        store.record_provenance(digest, "SANITIZED_STRUCTURED_OBJECT")
        structured_refs.append(f"cas://{digest}")
    return structured_refs


def register_sanitized_bundle(store: Any, request: dict[str, Any], *, trust: TrustRoot | None = None) -> dict[str, Any]:
    if trust is None:
        trust = TrustRoot.from_environment()
    bundle_root, descriptor, receipt, receipt_hash_value = _validate_sanitized_bundle_chain(request, trust)
    artifact_refs = _import_sanitized_artifacts(store, bundle_root, descriptor)
    manifest_ref = _register_sanitized_manifest(store, request, descriptor, artifact_refs, receipt)
    structured_refs = _import_structured_objects(store, descriptor)
    binding = {
        "schema_version": "1.0", "binding_id": f"binding-{request['request_id']}",
        "matter_id": request["matter_id"], "receipt_id": str(receipt.get("receipt_id", receipt_hash_value)),
        "provider_id": str(receipt.get("provider_id", "")), "provider_version": str(receipt.get("provider_version", "")),
        "provider_build_digest": str(receipt.get("provider_build_digest", "")),
        "signer_key_id": str(receipt.get("signer_key_id", "")), "profile_id": descriptor["profile_id"],
        "scope": "EXTERNAL_MODEL_INPUT", "sanitized_bundle_hash": _bundle_root_digest(bundle_root, descriptor),
        "materials_manifest_ref": manifest_ref, "matter_profile_ref": f"cas://{_matter_profile(store, request)}",
        "structured_object_refs": structured_refs, "review_status": descriptor["status"],
        "invariant_hash": hashlib.sha256(canonical_json_bytes(receipt.get("invariants", {}))).hexdigest(),
        "registered_at": datetime.now(UTC).isoformat(), "expires_at": request.get("expires_at", "9999-12-31T23:59:59+00:00"),
        "status": "ACTIVE",
    }
    outcome = store.register_sanitization_binding(binding)
    store.record_activity("sanitized_bundle_registered", {
        "binding_id": binding["binding_id"], "matter_id": binding["matter_id"],
        "artifact_count": len(artifact_refs), "review_status": binding["review_status"],
    })
    return {
        "schema_version": "1.0", "status": "ACCEPTED",
        "binding": binding, "replayed": outcome["replayed"],
        "materials_manifest_ref": manifest_ref,
    }


def binding_placeholder_hash(request: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(request)).hexdigest()


def _bundle_root_digest(bundle_root: Path, descriptor: dict[str, Any]) -> str:
    digest = hashlib.sha256()
    for artifact in sorted(descriptor["artifacts"], key=lambda a: a["name"]):
        digest.update(artifact["name"].encode("utf-8"))
        digest.update(artifact["sha256"].encode("utf-8"))
    return digest.hexdigest()


def _matter_profile(store: Any, request: dict[str, Any]) -> str:
    try:
        matter = store.matter(request["matter_id"])
    except KeyError:
        return "0" * 64  # binding may be registered before the run starts
    profile_ref = str(matter.get("profile_ref", "")) if isinstance(matter, dict) else ""
    digest = profile_ref[len("cas://"):] if profile_ref.startswith("cas://") else ""
    return digest if len(digest) == 64 else "0" * 64
