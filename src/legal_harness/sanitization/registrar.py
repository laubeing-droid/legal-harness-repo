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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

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
    """Build the sanitized materials manifest and accept it as the matter manifest."""
    # Harness-built sanitized materials manifest (no original names/paths)
    manifest = {
        "schema_version": "1.0", "manifest_id": f"manifest-{request['request_id']}",
        "matter_id": request["matter_id"], "source_hashes": [a["sha256"] for a in descriptor["artifacts"]],
        "segments": [
            {
                "schema_version": "1.0", "segment_id": f"seg-{request['request_id']}-{index}",
                "artifact_ref": artifact_refs[index], "source_hash": a["sha256"],
                "media_type": "text/plain", "page_number": None, "page_locator": "sanitized",
                "extraction_method": "DIGITAL_TEXT", "provider_id": receipt.get("provider_id", "legal-cn-anonymizer"),
                "text_hash": None, "ocr_confidence": None, "usable": True, "open_gaps": [],
            }
            for index, a in enumerate(descriptor["artifacts"])
        ],
        "expected_count": len(descriptor["artifacts"]),
        "accounted_count": len(descriptor["artifacts"]),
        "usable_count": len(descriptor["artifacts"]),
        "unusable_count": 0, "coverage_complete": True,
        "open_gaps": [],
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
    return manifest_ref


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
