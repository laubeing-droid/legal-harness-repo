"""Atomic terminal output with a real final-file check.

SPLIT-LOCAL-3: no visual-receipt HMAC, no preparation HMAC, no promotion
intent, no external asset receipts and no template-completeness gate. The
delivered document is checked for real — body, tables, headers/footers, text
boxes, comments, revisions and hidden residue are scanned in the actual file
— before the run finalizes. Missing user templates fall back to an honest
default style; a default-styled document is never presented as the user's
own template.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import _resources
from .contracts.contract_validation import validate_contract_payload
from .integrations.lmm import lmm_main_chain
from .runtime.protocol import canonical_json as _canonical, parse_utc, sha256_file as _sha256
from .state.matter_store import MatterStore
from .qc import QCService
from .word_template import (
    WordTemplateError,
    apply_default_style,
    apply_external_template,
    final_document_check,
    load_template_map,
    template_root_from_env,
)


DOCUMENT_TYPES_PATH = _resources.rules_file("document-types.json")
EXPECTED_DOCUMENT_TYPES = frozenset({
    "complaint", "defense", "appeal", "retrial_application", "agency_statement",
    "legal_opinion", "lawyer_letter", "cross_examination_opinion", "evidence_index",
    "hearing_outline",
})
EXPECTED_EXPRESSION_GROUPS = frozenset({
    "litigation_document", "legal_analysis", "evidence_trial", "lawyer_letter",
})
PREPARATION_FIELDS = frozenset({
    "schema_version", "run_id", "document_type", "document_contract_ref",
    "document_contract_hash", "output_name", "template_id",
    "template_sha256", "output_sha256", "cas_ref", "filled_slots",
    "style_source", "qc_receipt_refs", "privacy_check_hash",
    "privacy_checked_value_count", "document_delivery_check", "created_at",
})


def _now() -> str:
    return datetime.now(UTC).isoformat()


class FinalizationError(RuntimeError):
    pass


# C13 citation label vocabulary (frozen four levels). A formal document whose
# citation paragraphs lack one of these labels has NO formal finalization.
C13_LABELS = ("unverified_draft", "candidate", "verified", "invalidated")
_CITATION_MARKER_RE = re.compile(r"引注|citation|依据", re.IGNORECASE)
_CITATION_LABEL_RE = re.compile(r"\[(" + "|".join(C13_LABELS) + r")\]")


def _require_citation_labels(path: Path) -> None:
    """C13.formal_missing_label_rejected (harness half): the delivered file is
    scanned — citation paragraphs without a frozen label refuse the commit.
    The lens is raw ``w:p`` itertext so text inside content controls
    (``w:sdt`` — the legacy-content-control template channel) is visible;
    python-docx's ``.paragraphs`` property does not surface it."""
    from docx import Document
    from docx.oxml.ns import qn

    document = Document(str(path))
    for paragraph in document.element.iter(qn("w:p")):
        text = "".join(paragraph.itertext())
        if "[" in text and "]" in text and _CITATION_LABEL_RE.search(text):
            continue
        if _CITATION_MARKER_RE.search(text) and not _CITATION_LABEL_RE.search(text):
            raise FinalizationError("citation_label_missing")


class FinalizationService:
    def __init__(self, store: MatterStore) -> None:
        self.store = store
        self.qc = QCService(store)

    def readiness(self) -> dict[str, Any]:
        """Informational readiness. Templates are optional: a missing type
        falls back to a default style and only affects that document's look,
        never the ability to finalize (SPLIT-LOCAL-3 §13)."""
        document_types = sorted(EXPECTED_DOCUMENT_TYPES)
        try:
            policy = json.loads(DOCUMENT_TYPES_PATH.read_bytes().decode("utf-8", errors="strict"))
            self._validate_document_taxonomy(policy)
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError, FinalizationError) as error:
            return {"status": "CLOSED_BLOCK", "reason": f"document_type_taxonomy_invalid:{error}", "document_types": document_types}
        template_root: str | None = None
        template_map: dict[str, bool] = {name: False for name in document_types}
        try:
            root = template_root_from_env()
        except WordTemplateError:
            root = None
        if root is not None:
            template_root = str(root)
            try:
                mapping = load_template_map(root)
            except (OSError, ValueError, json.JSONDecodeError, WordTemplateError):
                mapping = {}
            for document_type in document_types:
                spec = mapping.get(document_type)
                if spec is not None and (root / str(spec["template_file"])).is_file():
                    template_map[document_type] = True
        return {
            "status": "PASS", "document_types": document_types,
            "template_root": template_root, "template_available": template_map,
            "default_style_fallback": True,
            "note": "missing user templates fall back to default styles; default styles are not the user's own templates",
        }

    @staticmethod
    def _validate_document_taxonomy(policy: dict[str, Any]) -> None:
        if not isinstance(policy, dict) or set(policy) != {
            "schema_version", "document_types", "expression_groups",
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
        "schema_version", "receipt_id", "run_id", "matter_id",
        "output_sha256", "document_contract_hash", "mapping_commitment",
        "checked_value_count", "critical_residual_count", "signer_key_id",
        "checked_at", "signature",
    })

    def accept_external_privacy_receipt(self, run_id: str, receipt: dict[str, Any],
                                        *, trust: Any = None) -> dict[str, Any]:
        """EXTERNAL_SIGNED_PRIVACY_RECEIPT binding (unified v3 U10).

        The Harness never receives real forbidden values from the external
        anonymizer — only counts, commitments and hashes. The signed receipt
        is bound to the preparation by output hash and document contract
        hash; the final commit performs the real file check.
        """
        if not isinstance(receipt, dict) or set(receipt) != self.EXTERNAL_RECEIPT_FIELDS or receipt.get("schema_version") != "1.0" or receipt.get("run_id") != run_id:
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
        if (
            receipt["output_sha256"] != preparation["output_sha256"]
            or receipt["document_contract_hash"] != preparation["document_contract_hash"]
        ):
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
            "final_file_check_still_required": True,
        }

    def _validate_formal_prepare_inputs(
        self,
        run_id: str,
        document_type: str,
        fills_ref: str,
        *,
        qc_receipt_refs: list[str],
        forbidden_values: list[str] | None,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Phase, contract, QC linkage, fills and privacy prelude."""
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
        return run, document_contract, fills

    def _document_label(self, document_type: str) -> str:
        try:
            policy = json.loads(DOCUMENT_TYPES_PATH.read_bytes().decode("utf-8"))
            return str(policy["document_types"][document_type]["label"])
        except (OSError, KeyError, ValueError):
            return document_type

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
        """Create the staging document. User templates are used when they
        cover the type; otherwise an honest default style is applied."""
        run, document_contract, fills = self._validate_formal_prepare_inputs(
            run_id, document_type, fills_ref,
            qc_receipt_refs=qc_receipt_refs, forbidden_values=forbidden_values,
        )
        # H-05: DOCUMENT_DELIVERY pure checks over the REAL fills artifact.
        # The record (lens laws + per-payload true digests) travels with the
        # preparation and is re-bound against the delivered file at commit.
        delivery_check = lmm_main_chain.check_formal_delivery(fills)
        staging, manifest_path, target = self._preparation_paths(run_id, output_name)
        if any(self._path_present(path) for path in (staging, manifest_path, target)):
            raise FinalizationError("formal_preparation_exists_refused")
        template_id: str | None = None
        template_sha256: str | None = None
        style_source = "default_style"
        root = template_root_from_env()
        applied: dict[str, Any]
        staging.parent.mkdir(parents=True, exist_ok=True)
        try:
            mapping: dict[str, dict[str, Any]] = {}
            if root is not None:
                try:
                    mapping = load_template_map(root)
                except WordTemplateError:
                    mapping = {}
            spec = mapping.get(document_type)
            if spec is not None and str(run.get("document_contract_ref", "")) and spec["template_id"] == document_contract.get("template_id"):
                applied = apply_external_template(
                    root, document_type, staging, fills, forbidden_values=forbidden_values,
                )
                template_id = applied["template_id"]
                template_sha256 = applied["template_sha256"]
                style_source = "user_template"
            else:
                applied = apply_default_style(
                    document_type, self._document_label(document_type), staging, fills,
                    forbidden_values=forbidden_values,
                )
            cas_record = self.store.cas.put_bytes(staging.read_bytes())
            preparation: dict[str, Any] = {
                "schema_version": "1.0", "run_id": run_id,
                "document_type": document_type,
                "document_contract_ref": run["document_contract_ref"],
                "document_contract_hash": str(run["document_contract_ref"])[6:],
                "output_name": output_name,
                "template_id": template_id, "template_sha256": template_sha256,
                "output_sha256": applied["output_sha256"], "cas_ref": f"cas://{cas_record['sha256']}",
                "filled_slots": applied["filled_slots"],
                "style_source": style_source,
                "qc_receipt_refs": list(dict.fromkeys(qc_receipt_refs)),
                "document_delivery_check": delivery_check,
                "privacy_check_hash": hashlib.sha256(
                    _canonical(sorted(forbidden_values)),
                ).hexdigest(),
                "privacy_checked_value_count": len(forbidden_values),
                "created_at": _now(),
            }
            temporary = manifest_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(preparation, ensure_ascii=False, sort_keys=True), encoding="utf-8",
            )
            os.replace(temporary, manifest_path)
            return {
                "status": "NEEDS_FINAL_CHECK", "run_id": run_id,
                "staging_path": str(staging), "output_sha256": applied["output_sha256"],
                "style_source": style_source,
                "privacy_check_hash": preparation["privacy_check_hash"],
                "document_contract_hash": preparation["document_contract_hash"],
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
        if not isinstance(preparation, dict) or set(preparation) not in (
            PREPARATION_FIELDS,
            PREPARATION_FIELDS - {"document_delivery_check"},
        ):
            raise FinalizationError("formal_preparation_fields_invalid")
        if preparation.get("schema_version") != "1.0" or preparation.get("run_id") != run_id:
            raise FinalizationError("formal_preparation_binding_invalid")
        try:
            created_at = parse_utc(preparation["created_at"])
        except ValueError as error:
            raise FinalizationError("formal_preparation_time_invalid") from error
        if created_at.tzinfo is None or created_at > datetime.now(UTC) + timedelta(minutes=1):
            raise FinalizationError("formal_preparation_time_invalid")
        staging, expected_manifest, target = self._preparation_paths(run_id, preparation["output_name"])
        if expected_manifest != manifest_path:
            raise FinalizationError("formal_preparation_file_invalid")
        if preparation["cas_ref"] != f"cas://{preparation['output_sha256']}":
            raise FinalizationError("formal_preparation_cas_binding_invalid")
        recovery_candidate = False
        staging_verified = False
        if staging.is_file() and not staging.is_symlink():
            try:
                if _sha256(staging) != preparation["output_sha256"]:
                    raise FinalizationError("formal_preparation_hash_changed")
                staging_verified = True
            except FileNotFoundError:
                # H-06 race window: a concurrent finalizer promoted the
                # staging file between the existence check and this read.
                # Fall through and evaluate the delivered target instead.
                staging_verified = False
        if staging_verified:
            pass
        elif not self._path_present(staging) and target.is_file() and not target.is_symlink():
            if _sha256(target) != preparation["output_sha256"]:
                raise FinalizationError("formal_promotion_recovery_hash_changed")
            recovery_candidate = True
        else:
            raise FinalizationError("formal_preparation_file_invalid")
        self.store.cas.verify(str(preparation["cas_ref"])[6:])
        return preparation, staging, manifest_path, target, recovery_candidate

    def _final_check_typed(self, path: Path, values: list[str]) -> dict[str, Any]:
        """``final_document_check`` with the H-06 vanish window typed: a file
        that existed at the caller's check but was promoted/deleted by a
        concurrent finalizer before this open refuses with a FinalizationError
        (retryable through the recovery path), not an untyped crash."""
        try:
            return final_document_check(path, values)
        except FileNotFoundError as error:
            raise FinalizationError(
                f"formal_check_target_vanished:{path}"
            ) from error

    def commit_formal(self, run_id: str, *, forbidden_values: list[str] | None = None) -> dict[str, Any]:
        """Run the real final-file check and atomically finalize the run.

        The exact file that will be handed over is the file that gets checked;
        forbidden values supplied here must match the preparation's privacy
        commitment hash. Comments/revisions are legitimate only when the
        caller explicitly asks for a redline deliverable.
        """
        run = self._require_finalization_phase(run_id)
        if run["output_type"] != "formal_document":
            raise FinalizationError("formal_finalization_output_mismatch")
        preparation, staging, manifest_path, target, recovery_candidate = self._load_preparation(run_id)
        values = forbidden_values or []
        privacy_hash = hashlib.sha256(_canonical(sorted(values))).hexdigest() if values else None
        if values and privacy_hash != preparation["privacy_check_hash"]:
            raise FinalizationError("formal_commit_privacy_values_mismatch")
        check_target = target if recovery_candidate else staging
        final_check = self._final_check_typed(check_target, values)
        _require_citation_labels(check_target)
        if final_check["output_sha256"] != preparation["output_sha256"]:
            raise FinalizationError("final_output_hash_changed")
        target.parent.mkdir(parents=True, exist_ok=True)
        if not recovery_candidate:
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
            "render_sha256": final_check["output_sha256"], "slot_names": preparation["filled_slots"],
            "qc_receipt_refs": preparation["qc_receipt_refs"], "privacy_passed": True,
            "privacy_check_hash": preparation["privacy_check_hash"],
            "privacy_checked_value_count": preparation["privacy_checked_value_count"],
            "placeholder_zero": True, "receipt_sha256": "", "created_at": _now(),
        }
        receipt["receipt_sha256"] = hashlib.sha256(
            _canonical(receipt),
        ).hexdigest()
        promoted_by_us = False
        try:
            if not recovery_candidate:
                try:
                    os.rename(staging, target)
                except FileExistsError as error:
                    raise FinalizationError(f"output_exists_refused:{target}") from error
                except FileNotFoundError as error:
                    # H-06 race window: a concurrent finalizer already moved
                    # this staging file between our load and rename. The
                    # terminal outcome is decided by the store transaction,
                    # not by this rename — refuse with a typed, explainable
                    # error instead of crashing with a raw FileNotFoundError.
                    if target.is_file():
                        raise FinalizationError(f"output_promoted_by_peer:{target}") from error
                    raise
                except PermissionError as error:
                    # H-06 race window (Windows): a concurrent finalizer
                    # holds the staging file open mid-promotion. The staging
                    # data is untouched — refuse with a typed, retryable
                    # error rather than an untyped crash.
                    raise FinalizationError(
                        f"output_promotion_in_progress:{target}"
                    ) from error
                promoted_by_us = True
            # Re-check the file actually delivered, not a pre-rename copy.
            delivered_check = self._final_check_typed(target, values)
            if delivered_check["output_sha256"] != preparation["output_sha256"]:
                raise FinalizationError("final_output_hash_changed")
            # H-05: bind the preparation's checked payload digests to the
            # delivered file — a payload that was checked but silently
            # dropped by the exporter cannot finalize.
            delivery_record = preparation.get("document_delivery_check")
            if delivery_record is not None:
                try:
                    payload_binding = lmm_main_chain.verify_delivered_payloads(
                        target, delivery_record["segment_checks"],
                    )
                except lmm_main_chain.MainChainCheckError as error:
                    raise FinalizationError(str(error)) from error
            else:
                payload_binding = {
                    "check": "delivered_payload_binding",
                    "checked_payloads": 0,
                    "skipped_reason": "legacy_preparation_without_delivery_check",
                    "holds": None,
                }
            open_gaps = self.store.authoritative_run_open_gaps(run_id)
            terminal = {
                "schema_version": "1.0", "run_id": run_id,
                "release_status": "DRAFT_READY_WITH_RESERVATIONS" if open_gaps else "DRAFT_READY",
                "output_artifact_refs": [preparation["cas_ref"]], "open_gaps": open_gaps,
                "terminal_at": _now(),
            }
            try:
                committed = self.store.finalize_run_atomic(terminal, document_receipt=receipt)
            except ValueError as error:
                # H-06 race window: a concurrent finalizer committed the
                # terminal state between our pre-checks and this transaction
                # (e.g. ``terminal_run_not_in_finalization``). Refuse with a
                # typed, explainable error; never a second terminal.
                raise FinalizationError(
                    f"formal_commit_terminalization_refused:{error}"
                ) from error
        except BaseException:
            # Roll back ONLY a promotion this process performed AND only
            # while no terminal state references the delivered file. A
            # recovery candidate or a race loser (H-06) must never move a
            # file another finalizer delivered; if a peer's transaction
            # already finalized this run, the target IS the terminal output.
            if promoted_by_us and target.exists() and not staging.exists():
                if self.store.run(run_id)["status"] != "TERMINAL":
                    os.replace(target, staging)
            raise
        cleanup_pending = False
        try:
            manifest_path.unlink()
        except OSError:
            cleanup_pending = True
        return {"status": "PASS"} | committed | {
            "document_receipt": receipt, "final_check": delivered_check,
            "payload_binding": payload_binding,
            "style_source": preparation["style_source"],
            "delivery_path": str(target), "preparation_cleanup_pending": cleanup_pending,
        }
