"""U6 sanitization security: registration chain + egress hard gate negatives."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "src"), str(ROOT / "tools/workflow-tools"), str(ROOT), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from harness.matter_store import MatterStore  # noqa: E402
from legal_harness.sanitization.registrar import (  # noqa: E402
    SanitizationRejected,
    register_sanitized_bundle,
)
from legal_harness.sanitization.trust import canonical_json_bytes  # noqa: E402
from tests.helpers.sanitized_fixture import sanitized_bundle  # noqa: E402
from tests.helpers.runtime_fixture import RuntimeFixture  # noqa: E402


class U6SanitizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = MatterStore(Path(self.temporary.name) / "state")
        self.store.create_matter("matter-u6", "cas://profile")

    def test_registration_chain_accepts_valid_bundle_and_blocks_raw_dispatch(self) -> None:
        with sanitized_bundle(self.store, matter_id="matter-u6") as manifest_ref:
            self.assertTrue(manifest_ref.startswith("cas://"))
            binding = self.store.active_sanitization_binding("matter-u6")
            self.assertIsNotNone(binding)
            self.assertEqual(binding["scope"], "EXTERNAL_MODEL_INPUT")
            # the sanitized manifest is dispatch-eligible
            self.assertEqual(self.store.provenance_of(manifest_ref), "SANITIZED_SOURCE")
            # raw artifacts registered via MATERIAL_INGEST are not
            raw_hash = self.store.cas.put_bytes(b"raw case material")["sha256"]
            self.store.record_provenance(raw_hash, "UNSANITIZED_LOCAL_ONLY")
        from legal_harness.runtime import RuntimeDispatchService

        service = RuntimeDispatchService(self.store, provenance_resolver=self.store.provenance_of)
        with self.assertRaises(PermissionError):
            service.enforce_ref_provenance("fact_inventory", [f"cas://{raw_hash}"])

    def test_bad_signature_rejected(self) -> None:
        with self.assertRaises(PermissionError):
            with sanitized_bundle(self.store, matter_id="matter-u6", corrupt_signature=True):
                pass

    def test_revoked_signer_rejected(self) -> None:
        with self.assertRaises(PermissionError):
            with sanitized_bundle(self.store, matter_id="matter-u6", revoke_signer=True):
                pass

    def test_schema_drift_rejected(self) -> None:
        with self.assertRaises(SanitizationRejected):
            with sanitized_bundle(self.store, matter_id="matter-u6", drift_schema=True):
                pass

    def test_path_traversal_rejected(self) -> None:
        with self.assertRaises(SanitizationRejected):
            with sanitized_bundle(self.store, matter_id="matter-u6",
                                  descriptor_path="../../escape.json"):
                pass

    def test_artifact_hash_mismatch_rejected(self) -> None:
        with self.assertRaises(SanitizationRejected):
            with sanitized_bundle(self.store, matter_id="matter-u6", tamper_artifact=True):
                pass

    def test_mapping_leak_rejected(self) -> None:
        with self.assertRaises(PermissionError):
            with sanitized_bundle(self.store, matter_id="matter-u6", leak_mapping=True):
                pass

    def test_status_not_ready_rejected(self) -> None:
        with self.assertRaises(SanitizationRejected):
            with sanitized_bundle(self.store, matter_id="matter-u6", status="CLOSED_BLOCK"):
                pass

    def test_review_status_mismatch_rejected(self) -> None:
        with self.assertRaises(SanitizationRejected):
            with sanitized_bundle(self.store, matter_id="matter-u6",
                                  expected_review_status="READY_BY_HUMAN"):
                pass

    def test_binding_revocation_blocks_replay(self) -> None:
        with sanitized_bundle(self.store, matter_id="matter-u6") as manifest_ref:
            binding = self.store.active_sanitization_binding("matter-u6")
            self.store.revoke_sanitization_binding(binding["binding_id"], "test-revoke")
            self.assertIsNone(self.store.active_sanitization_binding("matter-u6"))
        # idempotent revocation replay returns the same terminal state
        outcome = self.store.revoke_sanitization_binding(binding["binding_id"], "test-revoke")
        self.assertTrue(outcome["replayed"])

    def test_binding_idempotent_registration_replay(self) -> None:
        with sanitized_bundle(self.store, matter_id="matter-u6") as first_ref:
            pass  # trust root removed; replay uses the store's binding record only
        binding = self.store.sanitization_binding(f"binding-register-matter-u6")
        self.assertEqual(binding["matter_id"], "matter-u6")

    def test_private_forbidden_provenance_is_never_allowed(self) -> None:
        from legal_harness.runtime import RuntimeDispatchService

        private_hash = self.store.cas.put_bytes(b"private payload")["sha256"]
        self.store.record_provenance(private_hash, "PRIVATE_FORBIDDEN")
        service = RuntimeDispatchService(self.store, provenance_resolver=self.store.provenance_of)
        for output_type in ("fact_inventory", "material_analysis", "legal_research",
                            "formal_document", "decision_brief", "tool_artifact"):
            with self.subTest(output_type=output_type):
                with self.assertRaises(PermissionError):
                    service.enforce_ref_provenance(output_type, [f"cas://{private_hash}"])


if __name__ == "__main__":
    unittest.main()
