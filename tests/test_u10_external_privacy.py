"""U10: EXTERNAL_SIGNED_PRIVACY_RECEIPT mode (S-5)."""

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

from harness.finalization import FinalizationError, FinalizationService  # noqa: E402
from harness.matter_store import MatterStore  # noqa: E402
from tests.helpers.sanitized_fixture import canonical_json_bytes  # noqa: E402


def _external_receipt(store: MatterStore, run_id: str, *, sign: bool = True,
                      residual: int = 0, drift_output: bool = False,
                      drift_preparation: bool = False) -> tuple[dict, Path]:
    """Build a signed external receipt bound to a real preparation manifest."""
    # seed a preparation manifest the receipt can bind to
    preparation_root = store.state_root / "finalization" / run_id
    preparation_root.mkdir(parents=True, exist_ok=True)
    preparation = {
        "schema_version": "1.0", "run_id": run_id, "document_type": "complaint",
        "document_contract_ref": "cas://" + "d" * 64,
        "document_contract_hash": "d" * 64, "output_name": "complaint.docx",
        "template_id": "complaint-v1", "template_sha256": "a" * 64,
        "output_sha256": "b" * 64, "cas_ref": "cas://" + "c" * 64,
        "filled_slots": [], "qc_receipt_refs": ["qc://x"],
        "privacy_check_hash": "e" * 64, "privacy_checked_value_count": 3,
        "readiness_evidence_hash": "f" * 64, "created_at": datetime.now(UTC).isoformat(),
        "preparation_hmac": "1" * 64,
    }
    (preparation_root / "preparation.json").write_text(
        json.dumps(preparation, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    temporary = tempfile.TemporaryDirectory()
    trust_root = Path(temporary.name) / "trust"
    (trust_root / "public-keys").mkdir(parents=True)
    test_signing_key = Ed25519PrivateKey.generate()
    public_bytes = test_signing_key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )
    key_id = public_bytes.hex()[:16]
    (trust_root / "public-keys" / f"{key_id}.json").write_text(json.dumps({
        "schema_version": "1.0", "key_id": key_id, "algorithm": "Ed25519",
        "public_key_hex": public_bytes.hex(), "status": "TRUSTED",
    }), encoding="utf-8")

    receipt = {
        "schema_version": "1.0", "receipt_id": "ext-privacy-1", "run_id": run_id,
        "matter_id": "matter-u10", "preparation_hmac": "2" * 64 if drift_preparation else preparation["preparation_hmac"],
        "output_sha256": ("9" * 64 if drift_output else preparation["output_sha256"]),
        "document_contract_hash": preparation["document_contract_hash"],
        "mapping_commitment": {"algorithm": "sha256", "digest": "8" * 64},
        "checked_value_count": 3, "critical_residual_count": residual,
        "signer_key_id": key_id, "checked_at": datetime.now(UTC).isoformat(),
        "signature": "",
    }
    unsigned = {k: v for k, v in receipt.items() if k != "signature"}
    if sign:
        receipt["signature"] = test_signing_key.sign(hashlib.sha256(canonical_json_bytes(unsigned)).digest()).hex()
    else:
        receipt["signature"] = "0" * 128
    return receipt, temporary


import hashlib  # noqa: E402
import contextlib  # noqa: E402


class U10ExternalPrivacyReceiptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = MatterStore(Path(self.temporary.name) / "state")
        self.service = FinalizationService(self.store)

    def _accept(self, run_id: str, receipt: dict) -> dict:
        with patch.dict("os.environ", {"LH_SANITIZATION_TRUST_ROOT": str(self._trust_root)}):
            return self.service.accept_external_privacy_receipt(run_id, receipt)

    def test_valid_signed_receipt_is_accepted_and_visual_still_required(self) -> None:
        run_id = "run-u10"
        receipt, temporary = _external_receipt(self.store, run_id)
        self._trust_root = Path(temporary.name) / "trust"
        try:
            outcome = self._accept(run_id, receipt)
            self.assertEqual(outcome["status"], "ACCEPTED")
            self.assertEqual(outcome["mode"], "EXTERNAL_SIGNED_PRIVACY_RECEIPT")
            self.assertTrue(outcome["visual_receipt_still_required"])
            accepted = json.loads((self.store.state_root / "finalization" / run_id
                                   / "external-privacy-receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(accepted["receipt_id"], "ext-privacy-1")
        finally:
            temporary.cleanup()

    def test_bad_signature_rejected(self) -> None:
        run_id = "run-u10"
        receipt, temporary = _external_receipt(self.store, run_id, sign=False)
        self._trust_root = Path(temporary.name) / "trust"
        try:
            with self.assertRaises(PermissionError):
                self._accept(run_id, receipt)
        finally:
            temporary.cleanup()

    def test_preparation_drift_rejected(self) -> None:
        run_id = "run-u10"
        receipt, temporary = _external_receipt(self.store, run_id, drift_preparation=True)
        self._trust_root = Path(temporary.name) / "trust"
        try:
            with self.assertRaises(FinalizationError):
                self._accept(run_id, receipt)
        finally:
            temporary.cleanup()

    def test_output_drift_invalidates_receipt(self) -> None:
        run_id = "run-u10"
        receipt, temporary = _external_receipt(self.store, run_id, drift_output=True)
        self._trust_root = Path(temporary.name) / "trust"
        try:
            with self.assertRaises(FinalizationError):
                self._accept(run_id, receipt)
        finally:
            temporary.cleanup()

    def test_nonzero_residual_rejected(self) -> None:
        run_id = "run-u10"
        receipt, temporary = _external_receipt(self.store, run_id, residual=2)
        self._trust_root = Path(temporary.name) / "trust"
        try:
            with self.assertRaises(FinalizationError):
                self._accept(run_id, receipt)
        finally:
            temporary.cleanup()

    def test_extra_field_fails_closed(self) -> None:
        run_id = "run-u10"
        receipt, temporary = _external_receipt(self.store, run_id)
        receipt["forbidden_values"] = ["真实主体值"]
        self._trust_root = Path(temporary.name) / "trust"
        try:
            with self.assertRaises(FinalizationError):
                self._accept(run_id, receipt)
        finally:
            temporary.cleanup()


if __name__ == "__main__":
    unittest.main()
