"""Atomic terminal output and external Word/WPS visual-check boundary."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .contracts.contract_validation import validate_contract_payload
from .runtime.protocol import canonical_json as _canonical
from .state.matter_store import MatterStore
from .qc import QCService
from .word_template import WordTemplateError, apply_external_template, load_template_map, template_root_from_env


ROOT = Path(__file__).resolve().parents[2]
DOCUMENT_TYPES_PATH = ROOT / "rules" / "document-types.json"
VISUAL_RECEIPT_KEY_PATH = Path("credentials/visual-receipt-verification.key")
FINALIZATION_ASSET_KEY_PATH = Path("credentials/finalization-assets-verification.key")
FINALIZATION_ASSET_RECEIPT_NAME = "finalization-assets-receipt.json"
EXPECTED_DOCUMENT_TYPES = frozenset({
    "complaint", "defense", "appeal", "retrial_application", "agency_statement",
    "legal_opinion", "lawyer_letter", "cross_examination_opinion", "evidence_index",
    "hearing_outline",
})
EXPECTED_EXPRESSION_GROUPS = frozenset({
    "litigation_document", "legal_analysis", "evidence_trial", "lawyer_letter",
})
REQUIRED_EXTERNAL_EVIDENCE = frozenset({
    "template_map_hash", "expression_corpora", "manual_index_receipt", "user_authorization",
})
FINALIZATION_ASSET_RECEIPT_FIELDS = frozenset({
    "schema_version", "receipt_id", "template_map_sha256", "expression_corpora",
    "manual_index_receipt", "user_message_hash", "authorized_at", "receipt_hmac",
})
PREPARATION_FIELDS = frozenset({
    "schema_version", "run_id", "document_type", "document_contract_ref",
    "document_contract_hash", "output_name", "template_id",
    "template_sha256", "output_sha256", "cas_ref", "filled_slots",
    "qc_receipt_refs", "privacy_check_hash", "privacy_checked_value_count",
    "readiness_evidence_hash", "created_at", "preparation_hmac",
})
PROMOTION_INTENT_NAME = "promotion-intent.json"
PROMOTION_INTENT_FIELDS = frozenset({
    "schema_version", "run_id", "preparation_hmac", "visual_receipt_hash",
    "manifest_path", "staging_path", "target_path", "output_sha256",
    "created_at", "intent_hmac",
})
PREPARATION_MAX_AGE = timedelta(hours=24)
VisualInspector = Callable[[Path], dict[str, Any]]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FinalizationError(RuntimeError):
    pass


class FinalizationService:
    def __init__(self, store: MatterStore) -> None:
        self.store = store
        self.qc = QCService(store)

    def readiness(self) -> dict[str, Any]:
        document_types = sorted(EXPECTED_DOCUMENT_TYPES)
        try:
            taxonomy_bytes = DOCUMENT_TYPES_PATH.read_bytes()
            policy = json.loads(taxonomy_bytes.decode("utf-8", errors="strict"))
            self._validate_document_taxonomy(policy)
        except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError, FinalizationError) as error:
            return {"status": "CLOSED_BLOCK", "reason": f"document_type_taxonomy_invalid:{error}", "document_types": document_types}
        try:
            root = template_root_from_env()
        except WordTemplateError as error:
            return {"status": "CLOSED_BLOCK", "reason": str(error), "document_types": document_types}
        if root is None:
            return {"status": "CLOSED_BLOCK", "reason": "ten_user_word_templates_missing", "document_types": document_types}
        try:
            mapping = load_template_map(root)
            if set(mapping) != EXPECTED_DOCUMENT_TYPES:
                raise FinalizationError("ten_user_word_templates_incomplete")
            template_hashes = self._verify_all_template_hashes(root, mapping)
            assets = self._verify_finalization_assets(root)
            self._visual_receipt_key()
        except (OSError, ValueError, json.JSONDecodeError, WordTemplateError, FinalizationError) as error:
            return {"status": "CLOSED_BLOCK", "reason": str(error), "document_types": document_types}
        readiness_evidence = {
            "document_taxonomy_sha256": hashlib.sha256(taxonomy_bytes).hexdigest(),
            "template_root": str(root.resolve()),
            "template_map_sha256": assets["template_map_sha256"],
            "template_hashes": template_hashes,
            "expression_corpus_hashes": assets["expression_corpus_hashes"],
            "manual_index_receipt_sha256": assets["manual_index_receipt_sha256"],
            "manual_index_hash": assets["manual_index_hash"],
            "manual_routing_hash": assets["manual_routing_hash"],
            "manual_document_hashes": assets["manual_document_hashes"],
            "authorization_receipt_id": assets["receipt_id"],
            "authorization_user_message_hash": assets["user_message_hash"],
            "authorization_timestamp": assets["authorized_at"],
            "finalization_assets_receipt_sha256": assets["assets_receipt_sha256"],
        }
        return {
            "status": "PASS", "document_types": document_types, "template_root": str(root),
            "template_map_sha256": assets["template_map_sha256"],
            "template_hashes": template_hashes,
            "expression_corpus_hashes": assets["expression_corpus_hashes"],
            "manual_index_hash": assets["manual_index_hash"],
            "authorization_receipt_id": assets["receipt_id"],
            "readiness_evidence": readiness_evidence,
            "readiness_evidence_hash": hashlib.sha256(_canonical(readiness_evidence)).hexdigest(),
        }

    @staticmethod
    def _validate_document_taxonomy(policy: dict[str, Any]) -> None:
        if not isinstance(policy, dict) or set(policy) != {
            "schema_version", "document_types", "expression_groups", "required_external_evidence",
        }:
            raise FinalizationError("fields_not_closed")
        if policy.get("schema_version") != "1.0":
            raise FinalizationError("schema_version_invalid")
        document_types = policy.get("document_types")
        expression_groups = policy.get("expression_groups")
        if not isinstance(document_types, dict) or set(document_types) != EXPECTED_DOCUMENT_TYPES:
            raise FinalizationError("document_types_not_exact")
        if not isinstance(expression_groups, dict) or set(expression_groups) != EXPECTED_EXPRESSION_GROUPS:
            raise FinalizationError("expression_groups_not_exact")
        for document_type, spec in document_types.items():
            if (
                not isinstance(spec, dict) or set(spec) != {"label", "expression_group"}
                or not isinstance(spec["label"], str) or not spec["label"].strip()
                or not isinstance(spec["expression_group"], str)
                or spec["expression_group"] not in EXPECTED_EXPRESSION_GROUPS
            ):
                raise FinalizationError(f"document_type_invalid:{document_type}")
        for group, spec in expression_groups.items():
            if not isinstance(spec, dict) or set(spec) != {"label"} or not isinstance(spec["label"], str) or not spec["label"].strip():
                raise FinalizationError(f"expression_group_invalid:{group}")
        required = policy.get("required_external_evidence")
        if not isinstance(required, list) or len(required) != len(set(required)) or set(required) != REQUIRED_EXTERNAL_EVIDENCE:
            raise FinalizationError("required_external_evidence_not_exact")

    @staticmethod
    def _external_asset(root: Path, relative: Any, *, purpose: str) -> Path:
        if not isinstance(relative, str) or not relative.strip():
            raise FinalizationError(f"{purpose}_path_invalid")
        candidate = Path(relative)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise FinalizationError(f"{purpose}_path_invalid")
        current = root
        for part in candidate.parts:
            current = current / part
            if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
                raise FinalizationError(f"{purpose}_path_not_regular")
        resolved = (root / candidate).resolve()
        try:
            resolved.relative_to(root)
        except ValueError as error:
            raise FinalizationError(f"{purpose}_path_escape") from error
        if not resolved.is_file():
            raise FinalizationError(f"{purpose}_missing")
        return resolved

    @staticmethod
    def _verify_all_template_hashes(root: Path, mapping: dict[str, dict[str, Any]]) -> dict[str, str]:
        verified: dict[str, str] = {}
        for document_type in sorted(EXPECTED_DOCUMENT_TYPES):
            spec = mapping[document_type]
            template = FinalizationService._external_asset(
                root, spec["template_file"], purpose=f"template_{document_type}",
            )
            actual = _sha256(template)
            if actual != spec["template_sha256"]:
                raise FinalizationError(f"template_hash_drift:{document_type}")
            verified[document_type] = actual
        return verified

    def _finalization_asset_key(self) -> bytes:
        try:
            key = (self.store.state_root / FINALIZATION_ASSET_KEY_PATH).read_bytes()
        except OSError as error:
            raise FinalizationError("finalization_assets_verification_key_unavailable") from error
        if len(key) < 32:
            raise FinalizationError("finalization_assets_verification_key_invalid")
        return key

    def _verify_finalization_assets(self, root: Path) -> dict[str, Any]:
        receipt_path = self._external_asset(
            root, FINALIZATION_ASSET_RECEIPT_NAME, purpose="finalization_assets_receipt",
        )
        try:
            receipt_bytes = receipt_path.read_bytes()
            receipt = json.loads(receipt_bytes.decode("utf-8", errors="strict"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise FinalizationError("finalization_assets_receipt_invalid") from error
        if not isinstance(receipt, dict) or set(receipt) != FINALIZATION_ASSET_RECEIPT_FIELDS:
            raise FinalizationError("finalization_assets_receipt_fields_not_closed")
        if receipt.get("schema_version") != "1.0":
            raise FinalizationError("finalization_assets_receipt_version_invalid")
        if not isinstance(receipt.get("receipt_id"), str) or not receipt["receipt_id"].strip():
            raise FinalizationError("finalization_assets_receipt_id_invalid")
        for name in ("template_map_sha256", "user_message_hash", "receipt_hmac"):
            if not isinstance(receipt.get(name), str) or re.fullmatch(r"[0-9a-f]{64}", receipt[name]) is None:
                raise FinalizationError(f"finalization_assets_{name}_invalid")
        try:
            authorized_at = datetime.fromisoformat(str(receipt["authorized_at"]).replace("Z", "+00:00"))
        except ValueError as error:
            raise FinalizationError("finalization_assets_authorized_at_invalid") from error
        if authorized_at.tzinfo is None or authorized_at > datetime.now(UTC) + timedelta(minutes=1):
            raise FinalizationError("finalization_assets_authorized_at_invalid")
        unsigned = {name: value for name, value in receipt.items() if name != "receipt_hmac"}
        expected_hmac = hmac.new(self._finalization_asset_key(), _canonical(unsigned), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_hmac, receipt["receipt_hmac"]):
            raise FinalizationError("finalization_assets_receipt_hmac_invalid")
        map_path = self._external_asset(root, "template-map.yaml", purpose="template_map")
        if _sha256(map_path) != receipt["template_map_sha256"]:
            raise FinalizationError("template_map_hash_drift")
        corpora = receipt.get("expression_corpora")
        if not isinstance(corpora, dict) or set(corpora) != EXPECTED_EXPRESSION_GROUPS:
            raise FinalizationError("expression_corpora_not_exact")
        corpus_hashes: dict[str, str] = {}
        for group in sorted(EXPECTED_EXPRESSION_GROUPS):
            spec = corpora[group]
            if not isinstance(spec, dict) or set(spec) != {"file", "sha256"} or re.fullmatch(
                r"[0-9a-f]{64}", str(spec.get("sha256", "")),
            ) is None:
                raise FinalizationError(f"expression_corpus_receipt_invalid:{group}")
            path = self._external_asset(root, spec["file"], purpose=f"expression_corpus_{group}")
            if path.stat().st_size < 1 or _sha256(path) != spec["sha256"]:
                raise FinalizationError(f"expression_corpus_hash_drift:{group}")
            corpus_hashes[group] = spec["sha256"]
        manual_spec = receipt.get("manual_index_receipt")
        if not isinstance(manual_spec, dict) or set(manual_spec) != {"file", "sha256"} or re.fullmatch(
            r"[0-9a-f]{64}", str(manual_spec.get("sha256", "")),
        ) is None:
            raise FinalizationError("manual_index_evidence_invalid")
        manual_path = self._external_asset(root, manual_spec["file"], purpose="manual_index_receipt")
        if _sha256(manual_path) != manual_spec["sha256"]:
            raise FinalizationError("manual_index_receipt_hash_drift")
        try:
            manual_receipt = json.loads(manual_path.read_text(encoding="utf-8"))
            validate_contract_payload("manual-index-receipt.schema.json", manual_receipt)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            raise FinalizationError("manual_index_receipt_invalid") from error
        if (
            manual_receipt.get("status") != "PASS"
            or not isinstance(manual_receipt.get("document_count"), int)
            or isinstance(manual_receipt.get("document_count"), bool)
            or manual_receipt["document_count"] < 1
            or len(manual_receipt.get("document_hashes", [])) != manual_receipt["document_count"]
        ):
            raise FinalizationError("manual_index_receipt_not_ready")
        return {
            "receipt_id": receipt["receipt_id"],
            "user_message_hash": receipt["user_message_hash"],
            "authorized_at": receipt["authorized_at"],
            "assets_receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
            "template_map_sha256": receipt["template_map_sha256"],
            "expression_corpus_hashes": corpus_hashes,
            "manual_index_receipt_sha256": manual_spec["sha256"],
            "manual_index_hash": manual_receipt["index_hash"],
            "manual_routing_hash": manual_receipt["routing_hash"],
            "manual_document_hashes": manual_receipt["document_hashes"],
        }

    def _visual_receipt_key(self) -> bytes:
        try:
            key = (self.store.state_root / VISUAL_RECEIPT_KEY_PATH).read_bytes()
        except OSError as error:
            raise FinalizationError("visual_receipt_verification_key_unavailable") from error
        if len(key) < 32:
            raise FinalizationError("visual_receipt_verification_key_invalid")
        return key

    @staticmethod
    def _validate_visual_receipt(
        receipt: dict[str, Any], preparation: dict[str, Any], key: bytes, *, not_before: datetime,
    ) -> None:
        fields = {
            "schema_version", "receipt_id", "run_id", "preparation_hmac",
            "privacy_check_hash", "document_contract_hash", "status", "application", "application_version",
            "output_sha256", "render_sha256", "page_count", "repair_prompt", "receipt_hmac", "checked_at",
        }
        if set(receipt) != fields or receipt.get("schema_version") != "1.0":
            raise FinalizationError("visual_receipt_fields_invalid")
        signed = receipt | {"receipt_hmac": ""}
        expected_hmac = hmac.new(key, _canonical(signed), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_hmac, receipt["receipt_hmac"]):
            raise FinalizationError("visual_receipt_hmac_invalid")
        if receipt["status"] != "PASS" or receipt["repair_prompt"] is not False:
            raise FinalizationError("visual_check_not_passed")
        if receipt["application"] not in {"Microsoft Word", "WPS Writer"} or not receipt["application_version"]:
            raise FinalizationError("visual_application_invalid")
        if (
            receipt["run_id"] != preparation["run_id"]
            or receipt["preparation_hmac"] != preparation["preparation_hmac"]
            or receipt["privacy_check_hash"] != preparation["privacy_check_hash"]
            or receipt["document_contract_hash"] != preparation["document_contract_hash"]
            or receipt["output_sha256"] != preparation["output_sha256"]
            or not isinstance(receipt["render_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", receipt["render_sha256"]) is None
            or not isinstance(receipt["page_count"], int) or isinstance(receipt["page_count"], bool)
            or receipt["page_count"] < 1
        ):
            raise FinalizationError("visual_output_binding_invalid")
        try:
            checked_at = datetime.fromisoformat(str(receipt["checked_at"]).replace("Z", "+00:00"))
        except ValueError as error:
            raise FinalizationError("visual_receipt_time_invalid") from error
        now = datetime.now(UTC)
        if checked_at.tzinfo is None or checked_at < not_before or checked_at > now + timedelta(minutes=1):
            raise FinalizationError("visual_receipt_time_invalid")

    def finalize_nonformal(self, run_id: str, artifact_ref: str, *, open_gaps: list[str] | None = None) -> dict[str, Any]:
        run = self._require_finalization_phase(run_id)
        if run["output_type"] == "formal_document":
            raise FinalizationError("formal_document_requires_word_finalization")
        output_node_types = {
            "fact_inventory": {"material_coverage", "target_evidence"},
            "material_analysis": {"material_coverage", "target_evidence"},
            "legal_research": {"unresolved_law", "target_law", "recover_law"},
            "decision_brief": set(),
        }[run["output_type"]]
        projection_ref = self.store.delivery_projection_ref(run_id)
        accepted_outputs = {projection_ref} if run["output_type"] == "decision_brief" and projection_ref else set()
        for node_type in output_node_types:
            accepted_outputs.update(self.store.artifact_refs_for_node_output(
                run_id, node_type, run["output_type"],
            ))
        if artifact_ref not in accepted_outputs:
            raise FinalizationError("nonformal_output_not_linked_to_delivery_node")
        if open_gaps is not None and (
            not isinstance(open_gaps, list)
            or any(not isinstance(gap, str) or not gap.strip() for gap in open_gaps)
        ):
            raise FinalizationError("nonformal_open_gaps_invalid")
        authoritative_gaps = self.store.authoritative_run_open_gaps(run_id)
        effective_gaps = list(dict.fromkeys([*authoritative_gaps, *(open_gaps or [])]))
        terminal = {
            "schema_version": "1.0", "run_id": run_id,
            "release_status": "DRAFT_READY_WITH_RESERVATIONS" if effective_gaps else "DRAFT_READY",
            "output_artifact_refs": [artifact_ref], "open_gaps": effective_gaps, "terminal_at": _now(),
        }
        return {"status": "PASS"} | self.store.finalize_run_atomic(terminal)

    @staticmethod
    def _output_name(value: str) -> str:
        reserved = {
            "CON", "PRN", "AUX", "NUL",
            *(f"COM{number}" for number in range(1, 10)),
            *(f"LPT{number}" for number in range(1, 10)),
        }
        if (
            not isinstance(value, str) or not value or value != value.strip()
            or value != unicodedata.normalize("NFKC", value)
            or value != Path(value).name or value.startswith(".")
            or not value.endswith(".docx") or len(value) > 255
            or value.endswith((".", " "))
            or any(character in '<>:"/\\|?*' or ord(character) < 32 for character in value)
            or value.split(".", 1)[0].upper() in reserved
        ):
            raise FinalizationError("formal_output_name_invalid")
        return value

    def _preparation_paths(self, run_id: str, output_name: str) -> tuple[Path, Path, Path]:
        safe_name = self._output_name(output_name)
        preparation_root = self.store.state_root / "finalization" / run_id
        delivery_root = self.store.state_root / "deliveries" / run_id
        for root in (preparation_root, delivery_root):
            if root.is_dir() and any(
                child.name.casefold() == safe_name.casefold() and child.name != safe_name
                for child in root.iterdir()
            ):
                raise FinalizationError("formal_output_name_case_collision")
        return (
            preparation_root / safe_name,
            preparation_root / "preparation.json",
            delivery_root / safe_name,
        )

    @staticmethod
    def _path_present(path: Path) -> bool:
        return path.exists() or path.is_symlink()

    def _load_promotion_intent(
        self,
        preparation: dict[str, Any],
        visual_receipt: dict[str, Any],
        staging: Path,
        manifest_path: Path,
        target: Path,
    ) -> dict[str, Any]:
        intent_path = manifest_path.with_name(PROMOTION_INTENT_NAME)
        if not intent_path.is_file() or intent_path.is_symlink():
            raise FinalizationError("formal_promotion_intent_missing")
        try:
            intent = json.loads(intent_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise FinalizationError("formal_promotion_intent_invalid") from error
        if not isinstance(intent, dict) or set(intent) != PROMOTION_INTENT_FIELDS:
            raise FinalizationError("formal_promotion_intent_invalid")
        expected_hmac = hmac.new(
            self._visual_receipt_key(),
            _canonical(intent | {"intent_hmac": ""}),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected_hmac, str(intent["intent_hmac"])):
            raise FinalizationError("formal_promotion_intent_hmac_invalid")
        try:
            created_at = datetime.fromisoformat(str(intent["created_at"]).replace("Z", "+00:00"))
            prepared_at = datetime.fromisoformat(str(preparation["created_at"]).replace("Z", "+00:00"))
        except ValueError as error:
            raise FinalizationError("formal_promotion_intent_time_invalid") from error
        if (
            created_at.tzinfo is None or prepared_at.tzinfo is None
            or created_at < prepared_at or created_at > datetime.now(UTC) + timedelta(minutes=1)
            or intent["schema_version"] != "1.0"
            or intent["run_id"] != preparation["run_id"]
            or intent["preparation_hmac"] != preparation["preparation_hmac"]
            or intent["visual_receipt_hash"] != hashlib.sha256(_canonical(visual_receipt)).hexdigest()
            or intent["manifest_path"] != str(manifest_path.resolve())
            or intent["staging_path"] != str(staging.resolve())
            or intent["target_path"] != str(target.resolve())
            or intent["output_sha256"] != preparation["output_sha256"]
        ):
            raise FinalizationError("formal_promotion_intent_binding_invalid")
        return intent

    def _write_promotion_intent(
        self,
        preparation: dict[str, Any],
        visual_receipt: dict[str, Any],
        staging: Path,
        manifest_path: Path,
        target: Path,
    ) -> dict[str, Any]:
        intent_path = manifest_path.with_name(PROMOTION_INTENT_NAME)
        if self._path_present(intent_path):
            return self._load_promotion_intent(
                preparation, visual_receipt, staging, manifest_path, target,
            )
        if self._path_present(target):
            raise FinalizationError(f"output_exists_refused:{target}")
        intent: dict[str, Any] = {
            "schema_version": "1.0", "run_id": preparation["run_id"],
            "preparation_hmac": preparation["preparation_hmac"],
            "visual_receipt_hash": hashlib.sha256(_canonical(visual_receipt)).hexdigest(),
            "manifest_path": str(manifest_path.resolve()),
            "staging_path": str(staging.resolve()), "target_path": str(target.resolve()),
            "output_sha256": preparation["output_sha256"], "created_at": _now(),
            "intent_hmac": "",
        }
        intent["intent_hmac"] = hmac.new(
            self._visual_receipt_key(), _canonical(intent), hashlib.sha256,
        ).hexdigest()
        temporary = intent_path.with_name(
            f".{intent_path.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp"
        )
        try:
            with temporary.open("xb") as handle:
                handle.write(_canonical(intent))
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, intent_path)
            except FileExistsError:
                return self._load_promotion_intent(
                    preparation, visual_receipt, staging, manifest_path, target,
                )
        finally:
            temporary.unlink(missing_ok=True)
        return self._load_promotion_intent(
            preparation, visual_receipt, staging, manifest_path, target,
        )

    def _require_finalization_phase(self, run_id: str) -> dict[str, Any]:
        run = self.store.run(run_id)
        if run["phase"] != "FINALIZATION" or run["status"] != "RUNNING":
            raise FinalizationError("run_not_ready_for_finalization")
        nodes = self.store.nodes(run_id)
        if not nodes or any(node["state"] not in {"RESULT_ACCEPTED", "CANCELLED"} for node in nodes):
            raise FinalizationError("terminal_nodes_incomplete")
        try:
            self.store.require_formal_legal_research(run_id)
            self.store.authoritative_run_open_gaps(run_id)
        except ValueError as error:
            raise FinalizationError(str(error)) from error
        return run

    EXTERNAL_RECEIPT_FIELDS = frozenset({
        "schema_version", "receipt_id", "run_id", "matter_id", "preparation_hmac",
        "output_sha256", "document_contract_hash", "mapping_commitment",
        "checked_value_count", "critical_residual_count", "signer_key_id",
        "checked_at", "signature",
    })

    def accept_external_privacy_receipt(self, run_id: str, receipt: dict[str, Any],
                                        *, trust: Any = None) -> dict[str, Any]:
        """EXTERNAL_SIGNED_PRIVACY_RECEIPT binding (unified v3 U10).

        The Harness never receives real forbidden values — only counts,
        commitments and hashes. The signed receipt is verified against the
        sealed preparation (preparation HMAC, output hash, document contract
        hash); the Word/WPS visual receipt remains mandatory for commit.
        """
        if not isinstance(receipt, dict) or set(receipt) != self.EXTERNAL_RECEIPT_FIELDS                 or receipt.get("schema_version") != "1.0" or receipt.get("run_id") != run_id:
            raise FinalizationError("external_privacy_receipt_fields_not_closed")
        if receipt["critical_residual_count"] != 0:
            raise FinalizationError("external_privacy_residual_not_zero")
        mapping = receipt["mapping_commitment"]
        if not isinstance(mapping, dict) or set(mapping) != {"algorithm", "digest"}:
            raise FinalizationError("external_privacy_mapping_not_commitment_only")
        preparation_path = self.store.state_root / "finalization" / run_id / "preparation.json"
        try:
            preparation = json.loads(preparation_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise FinalizationError("external_privacy_preparation_missing") from error
        if receipt["preparation_hmac"] != preparation["preparation_hmac"]                 or receipt["output_sha256"] != preparation["output_sha256"]                 or receipt["document_contract_hash"] != preparation["document_contract_hash"]:
            raise FinalizationError("external_privacy_receipt_binding_invalid")
        if trust is None:
            from .sanitization.trust import TrustRoot

            trust = TrustRoot.from_environment()
        trust.verify("legal-cn-anonymizer", str(receipt["signer_key_id"]),
                     receipt, str(receipt["signature"]))
        accepted_path = preparation_path.parent / "external-privacy-receipt.json"
        temporary = accepted_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(receipt, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(temporary, accepted_path)
        return {
            "schema_version": "1.0", "status": "ACCEPTED", "run_id": run_id,
            "receipt_id": receipt["receipt_id"], "mode": "EXTERNAL_SIGNED_PRIVACY_RECEIPT",
            "visual_receipt_still_required": True,
        }

    def prepare_formal(
        self,
        run_id: str,
        document_type: str,
        output_name: str,
        fills_ref: str,
        *,
        qc_receipt_refs: list[str],
        forbidden_values: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create a sealed staging document for external Word/WPS inspection."""

        ready = self.readiness()
        if ready["status"] != "PASS":
            raise FinalizationError(ready["reason"])
        run = self._require_finalization_phase(run_id)
        if run["output_type"] != "formal_document":
            raise FinalizationError("formal_finalization_output_mismatch")
        try:
            document_contract = self.store.load_contract_ref(
                str(run["document_contract_ref"]), "document-contract.schema.json",
            )
        except (ValueError, OSError) as error:
            raise FinalizationError("formal_document_contract_invalid") from error
        if document_type != document_contract["document_type"]:
            raise FinalizationError("formal_document_type_contract_mismatch")
        if not document_contract["template_id"]:
            raise FinalizationError("formal_template_contract_missing")
        if (
            not isinstance(qc_receipt_refs, list) or not qc_receipt_refs
            or any(not isinstance(reference, str) or not reference.startswith("qc://") for reference in qc_receipt_refs)
        ):
            raise FinalizationError("formal_qc_receipt_refs_invalid")
        if (
            not isinstance(fills_ref, str) or not fills_ref.startswith("cas://")
            or fills_ref not in self.store.artifact_refs_for_node_output(
                run_id, "document_check_and_delivery", "template_fills",
            )
        ):
            raise FinalizationError("formal_fills_artifact_not_linked_to_run")
        supplied_qc_refs = set(qc_receipt_refs)
        document_checks = [
            receipt for receipt in self.store.qc_receipts(run_id)
            if f"qc://{receipt['receipt_id']}" in supplied_qc_refs
            and receipt["plane"] == "document_check" and receipt["status"] == "PASS"
            and receipt["graph_hash"] == run["graph_hash"]
        ]
        if not document_checks or fills_ref not in document_checks[-1]["artifact_refs"]:
            raise FinalizationError("formal_fills_not_document_check_passed")
        try:
            fills = json.loads(self.store.cas.read_bytes(fills_ref[6:]))
        except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError) as error:
            raise FinalizationError("formal_fills_artifact_invalid") from error
        if not isinstance(fills, dict):
            raise FinalizationError("formal_fills_artifact_invalid")
        if (
            not isinstance(forbidden_values, list) or not forbidden_values
            or len(forbidden_values) != len(set(forbidden_values))
            or any(not isinstance(value, str) or not value.strip() for value in forbidden_values)
        ):
            raise FinalizationError("privacy_forbidden_values_required")
        staging, manifest_path, target = self._preparation_paths(run_id, output_name)
        intent_path = manifest_path.with_name(PROMOTION_INTENT_NAME)
        if any(self._path_present(path) for path in (staging, manifest_path, intent_path, target)):
            raise FinalizationError("formal_preparation_exists_refused")
        root = template_root_from_env()
        if root is None:
            raise FinalizationError("ten_user_word_templates_missing")
        mapping = load_template_map(root)
        if (
            document_type not in mapping
            or mapping[document_type]["template_id"] != document_contract["template_id"]
        ):
            raise FinalizationError("formal_template_contract_mismatch")
        staging.parent.mkdir(parents=True, exist_ok=True)
        try:
            applied = apply_external_template(
                root, document_type, staging, fills, forbidden_values=forbidden_values,
            )
            cas_record = self.store.cas.put_bytes(staging.read_bytes())
            preparation: dict[str, Any] = {
                "schema_version": "1.0", "run_id": run_id,
                "document_type": document_type,
                "document_contract_ref": run["document_contract_ref"],
                "document_contract_hash": str(run["document_contract_ref"])[6:],
                "output_name": output_name,
                "template_id": applied["template_id"], "template_sha256": applied["template_sha256"],
                "output_sha256": applied["output_sha256"], "cas_ref": f"cas://{cas_record['sha256']}",
                "filled_slots": applied["filled_slots"],
                "qc_receipt_refs": list(dict.fromkeys(qc_receipt_refs)),
                "privacy_check_hash": hashlib.sha256(
                    _canonical(sorted(forbidden_values)),
                ).hexdigest(),
                "privacy_checked_value_count": len(forbidden_values),
                "readiness_evidence_hash": ready["readiness_evidence_hash"],
                "created_at": _now(), "preparation_hmac": "",
            }
            preparation["preparation_hmac"] = hmac.new(
                self._visual_receipt_key(), _canonical(preparation), hashlib.sha256,
            ).hexdigest()
            temporary = manifest_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(preparation, ensure_ascii=False, sort_keys=True), encoding="utf-8",
            )
            os.replace(temporary, manifest_path)
            return {
                "status": "NEEDS_VISUAL_INSPECTION", "run_id": run_id,
                "staging_path": str(staging), "output_sha256": applied["output_sha256"],
                "preparation_hmac": preparation["preparation_hmac"],
                "privacy_check_hash": preparation["privacy_check_hash"],
                "document_contract_hash": preparation["document_contract_hash"],
                "required_application": ["Microsoft Word", "WPS Writer"],
            }
        except BaseException:
            staging.unlink(missing_ok=True)
            manifest_path.with_suffix(".tmp").unlink(missing_ok=True)
            manifest_path.unlink(missing_ok=True)
            raise

    def _load_preparation(
        self, run_id: str,
    ) -> tuple[dict[str, Any], Path, Path, Path, bool]:
        preparation_root = self.store.state_root / "finalization" / run_id
        manifest_path = preparation_root / "preparation.json"
        try:
            preparation = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise FinalizationError("formal_preparation_unavailable") from error
        if not isinstance(preparation, dict) or set(preparation) != PREPARATION_FIELDS:
            raise FinalizationError("formal_preparation_fields_invalid")
        if preparation.get("schema_version") != "1.0" or preparation.get("run_id") != run_id:
            raise FinalizationError("formal_preparation_binding_invalid")
        supplied_hmac = preparation.get("preparation_hmac")
        unsigned = preparation | {"preparation_hmac": ""}
        expected_hmac = hmac.new(self._visual_receipt_key(), _canonical(unsigned), hashlib.sha256).hexdigest()
        if not isinstance(supplied_hmac, str) or not hmac.compare_digest(expected_hmac, supplied_hmac):
            raise FinalizationError("formal_preparation_hmac_invalid")
        try:
            created_at = datetime.fromisoformat(str(preparation["created_at"]).replace("Z", "+00:00"))
        except ValueError as error:
            raise FinalizationError("formal_preparation_time_invalid") from error
        if (
            created_at.tzinfo is None or created_at > datetime.now(UTC) + timedelta(minutes=1)
            or datetime.now(UTC) - created_at > PREPARATION_MAX_AGE
        ):
            raise FinalizationError("formal_preparation_time_invalid")
        staging, expected_manifest, target = self._preparation_paths(run_id, preparation["output_name"])
        if expected_manifest != manifest_path:
            raise FinalizationError("formal_preparation_file_invalid")
        if preparation["cas_ref"] != f"cas://{preparation['output_sha256']}":
            raise FinalizationError("formal_preparation_cas_binding_invalid")
        recovery_candidate = False
        if staging.is_file() and not staging.is_symlink():
            if _sha256(staging) != preparation["output_sha256"]:
                raise FinalizationError("formal_preparation_hash_changed")
        elif not self._path_present(staging) and target.is_file() and not target.is_symlink():
            if _sha256(target) != preparation["output_sha256"]:
                raise FinalizationError("formal_promotion_recovery_hash_changed")
            recovery_candidate = True
        else:
            raise FinalizationError("formal_preparation_file_invalid")
        self.store.cas.verify(str(preparation["cas_ref"])[6:])
        return preparation, staging, manifest_path, target, recovery_candidate

    def commit_formal(self, run_id: str, visual_receipt: dict[str, Any]) -> dict[str, Any]:
        """Consume an externally signed visual receipt and atomically finalize the run."""

        run = self._require_finalization_phase(run_id)
        if run["output_type"] != "formal_document":
            raise FinalizationError("formal_finalization_output_mismatch")
        preparation, staging, manifest_path, target, recovery_candidate = self._load_preparation(run_id)
        current_readiness = self.readiness()
        if current_readiness["status"] != "PASS":
            raise FinalizationError(current_readiness["reason"])
        if current_readiness["readiness_evidence_hash"] != preparation["readiness_evidence_hash"]:
            raise FinalizationError("formal_readiness_evidence_changed")
        self._validate_visual_receipt(
            visual_receipt, preparation, self._visual_receipt_key(),
            not_before=datetime.fromisoformat(str(preparation["created_at"]).replace("Z", "+00:00")),
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        if recovery_candidate:
            self._load_promotion_intent(
                preparation, visual_receipt, staging, manifest_path, target,
            )
        else:
            if self._path_present(target):
                raise FinalizationError(f"output_exists_refused:{target}")
            self._write_promotion_intent(
                preparation, visual_receipt, staging, manifest_path, target,
            )
            if self._path_present(target):
                raise FinalizationError(f"output_exists_refused:{target}")
        receipt: dict[str, Any] = {
            "schema_version": "1.0", "receipt_id": f"document-{run_id}", "run_id": run_id,
            "document_type": preparation["document_type"],
            "document_contract_ref": preparation["document_contract_ref"],
            "document_contract_hash": preparation["document_contract_hash"],
            "template_id": preparation["template_id"],
            "template_sha256": preparation["template_sha256"],
            "output_sha256": preparation["output_sha256"],
            "render_sha256": visual_receipt["render_sha256"], "slot_names": preparation["filled_slots"],
            "qc_receipt_refs": preparation["qc_receipt_refs"], "privacy_passed": True,
            "privacy_check_hash": preparation["privacy_check_hash"],
            "privacy_checked_value_count": preparation["privacy_checked_value_count"],
            "placeholder_zero": True, "receipt_hmac": "", "created_at": _now(),
        }
        receipt["receipt_hmac"] = hmac.new(
            self._visual_receipt_key(), _canonical(receipt), hashlib.sha256,
        ).hexdigest()
        promoted = False
        try:
            if not recovery_candidate:
                try:
                    os.rename(staging, target)
                except FileExistsError as error:
                    raise FinalizationError(f"output_exists_refused:{target}") from error
            promoted = True
            if _sha256(target) != preparation["output_sha256"]:
                raise FinalizationError("final_output_hash_changed")
            open_gaps = self.store.authoritative_run_open_gaps(run_id)
            terminal = {
                "schema_version": "1.0", "run_id": run_id,
                "release_status": "DRAFT_READY_WITH_RESERVATIONS" if open_gaps else "DRAFT_READY",
                "output_artifact_refs": [preparation["cas_ref"]], "open_gaps": open_gaps,
                "terminal_at": _now(),
            }
            committed = self.store.finalize_run_atomic(terminal, document_receipt=receipt)
        except BaseException:
            if promoted and target.exists() and not staging.exists():
                os.replace(target, staging)
            raise
        cleanup_pending = False
        for cleanup_path in (manifest_path, manifest_path.with_name(PROMOTION_INTENT_NAME)):
            try:
                cleanup_path.unlink()
            except OSError:
                cleanup_pending = True
        return {"status": "PASS"} | committed | {
            "document_receipt": receipt, "visual_receipt": visual_receipt,
            "delivery_path": str(target), "preparation_cleanup_pending": cleanup_pending,
        }

    def finalize_formal(
        self, run_id: str, document_type: str, target_path: Path, fills_ref: str,
        *, visual_inspector: VisualInspector | None,
        qc_receipt_refs: list[str], forbidden_values: list[str] | None = None,
    ) -> dict[str, Any]:
        if visual_inspector is None:
            raise FinalizationError("word_wps_visual_inspector_missing")
        target = target_path.resolve()
        expected_target = self.store.state_root / "deliveries" / run_id / self._output_name(target.name)
        if target != expected_target.resolve():
            raise FinalizationError("formal_delivery_path_outside_state_root")
        prepared = self.prepare_formal(
            run_id, document_type, target.name, fills_ref,
            qc_receipt_refs=qc_receipt_refs, forbidden_values=forbidden_values,
        )
        visual = visual_inspector(Path(prepared["staging_path"]))
        return self.commit_formal(run_id, visual)
