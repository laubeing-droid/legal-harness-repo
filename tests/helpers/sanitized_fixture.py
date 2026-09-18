"""Test-only sanitized bundle fixture (unified v3 U6).

Builds a self-contained sanitized bundle (test-owned Ed25519 key pair, trust
root, signed sanitization receipt) and registers it through the production
registrar chain. Private keys exist only inside the test temporary directory
and are never committed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from legal_harness.sanitization.registrar import register_sanitized_bundle
from legal_harness.sanitization.trust import canonical_json_bytes


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def complete_digital_manifest(document_id: str = "doc-1") -> dict[str, Any]:
    """Frozen handoff 1.1 manifest for a fully parsed digital-text document."""
    return {
        "manifestVersion": "1.1", "documentId": document_id,
        "sourceKind": "digital_text", "sourceFormat": "txt", "sourceVersion": "v1",
        "declaredPageCount": 1, "availablePageCount": 1, "parsedPages": [1],
        "failedPages": [], "ocrEngineVersion": None, "parserProfileVersion": "prof-1",
        "redactionVersion": None, "reviewRequired": False, "reviewReceiptRef": None,
        "blocksManifestRef": None, "tablesManifestRef": None, "coverage": "complete",
        "legacyV1MigrationNoteRef": None,
    }


@contextlib.contextmanager
def sanitized_bundle(store: Any, *, matter_id: str, artifacts: dict[str, bytes] | None = None,
                     corrupt_signature: bool = False, revoke_signer: bool = False,
                     drift_schema: bool = False, descriptor_path: str = "bundle-descriptor.json",
                     tamper_artifact: bool = False, leak_mapping: bool = False,
                     status: str = "AUTO_READY",
                     expected_review_status: str = "AUTO_READY",
                     manifest: dict[str, Any] | None = None):
    """Register one sanitized bundle through the production chain.

    Yields the accepted materials manifest ref. Env overrides are scoped to
    the context; the temp trust root and bundle root are removed on exit.
    """
    temporary = tempfile.TemporaryDirectory()
    try:
        root = Path(temporary.name)
        trust_root = root / "trust"
        bundle_root = root / "bundle"
        (trust_root / "public-keys").mkdir(parents=True)
        (bundle_root / "artifacts").mkdir(parents=True)

        signing_key = Ed25519PrivateKey.generate()  # test-only key pair
        public_bytes = signing_key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        key_id = public_bytes.hex()[:16]
        (trust_root / "public-keys" / f"{key_id}.json").write_text(json.dumps({
            "schema_version": "1.0", "key_id": key_id, "algorithm": "Ed25519",
            "public_key_hex": public_bytes.hex(), "status": "TRUSTED",
        }), encoding="utf-8")

        artifacts = artifacts or {"segment-1.txt": b"sanitized case facts (synthetic)"}
        descriptor_artifacts = []
        for name, content in sorted(artifacts.items()):
            (bundle_root / "artifacts" / name).write_bytes(content)
            descriptor_artifacts.append({"name": name, "sha256": _sha256(content), "bytes": len(content)})

        bundle_hash = hashlib.sha256("".join(
            a["name"] + a["sha256"] for a in descriptor_artifacts
        ).encode("utf-8")).hexdigest()

        receipt = {
            "schema_version": "1.0", "receipt_id": f"receipt-{matter_id}",
            "matter_id": matter_id, "profile_id": "sanitized-default",
            "provider_id": "legal-cn-anonymizer", "provider_version": "test-1",
            "provider_build_digest": "test-build", "signer_key_id": key_id,
            "status": "AUTO_READY",
            "sanitized_bundle_hash": f"sha256:{bundle_hash}",
            "artifact_hashes": [a["sha256"] for a in descriptor_artifacts],
            "mapping_commitment": {"algorithm": "sha256", "digest": "b" * 64},
            "source_set_commitment": {"algorithm": "sha256", "digest": "c" * 64},
            "invariants": {"no_residual_privates": True},
            "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        signature = signing_key.sign(
            hashlib.sha256(canonical_json_bytes(receipt)).digest(),
        ).hex()
        receipt["signature"] = "f" * 128 if corrupt_signature else signature
        if drift_schema:
            receipt["schema_version"] = "2.0"
        receipt_name = _sha256(canonical_json_bytes(receipt))
        (bundle_root / receipt_name).write_bytes(canonical_json_bytes(receipt))
        if revoke_signer:
            (trust_root / "revocations.json").write_text(json.dumps(
                {"schema_version": "1.0", "revoked_key_ids": [key_id]}), encoding="utf-8")

        descriptor = {
            "schema_version": "1.0", "matter_id": matter_id,
            "profile_id": "sanitized-default",
            "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": status, "artifacts": descriptor_artifacts,
            "receipt_hash": f"sha256:{receipt_name}", "structured_objects": [],
        }
        (bundle_root / "bundle-descriptor.json").write_bytes(canonical_json_bytes(descriptor))

        request = {
            "schema_version": "1.0", "request_id": f"register-{matter_id}",
            "matter_id": matter_id, "bundle_relative_root": ".",
            "bundle_descriptor_relative_path": descriptor_path,
            "expected_review_status": expected_review_status,
        }
        if manifest is not None:
            request["manifest"] = manifest
        if leak_mapping:
            receipt["mapping_commitment"] = {"algorithm": "plaintext", "digest": "照:张三->假名A"}
            receipt_name = _sha256(canonical_json_bytes(receipt))
            receipt["signature"] = signing_key.sign(
                hashlib.sha256(canonical_json_bytes(receipt)).digest(),
            ).hex()
            (bundle_root / receipt_name).write_bytes(canonical_json_bytes(receipt))
            descriptor["receipt_hash"] = f"sha256:{receipt_name}"
            (bundle_root / "bundle-descriptor.json").write_bytes(canonical_json_bytes(descriptor))
        if tamper_artifact:
            (bundle_root / "artifacts" / sorted(artifacts)[0]).write_bytes(b"tampered")
        with patch.dict("os.environ", {
            "LH_SANITIZATION_TRUST_ROOT": str(trust_root),
            "LH_SANITIZED_BUNDLE_ROOT": str(bundle_root),
        }):
            outcome = register_sanitized_bundle(store, request)
        yield str(outcome["materials_manifest_ref"])
    finally:
        temporary.cleanup()
