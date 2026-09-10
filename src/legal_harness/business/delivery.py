"""Real two-file business delivery: render, stage, verify-only, atomic finish.

Harness owns the renderer (route-1 plan §7.1): the closed
``conditional_principal.txt`` and ``calculation.json`` are rendered from the
stored JC structure result — never recomputed, never drafted by JC. The flow
enforces the bridge's file contract:

1. render into an immutable staging directory and put the exact bytes in CAS;
2. read the actual bytes back from disk (not memory objects) and hand them to
   JC ``verify_business_delivery`` — zero evaluations (BC25);
3. finish atomically only when the selection revision, the staged bytes and
   the JC run link all still match (BC27/BC28); a mismatched old verification
   goes STALE instead of landing on new input or new bytes.

The txt/JSON guarantee never extends to DOCX or free text (BC26): separate
user-readable documents keep their own word_template/final_document_check
pipeline.
"""

from __future__ import annotations

import json
import os
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..integrations.jc_adapter import BUSINESS_ARTIFACT_NAMES, JCAdapter
from ..runtime.protocol import canonical_json
from .inputs import input_digest
from ..state.matter_store import MatterConflictError, MatterStore


PRINCIPAL_FILE = "conditional_principal.txt"
CALCULATION_FILE = "calculation.json"


class BusinessDeliveryError(RuntimeError):
    pass


def _r(value: Any) -> str:
    """Format a rational-string value without ever coercing through float."""
    return str(value)


def _world_balance(world: dict[str, Any]) -> tuple[Fraction, Fraction]:
    C = Fraction(str(world.get("C", "0")))
    U = Fraction(str(world.get("U", "0")))
    return C, U


class BusinessDeliveryService:
    def __init__(self, store: MatterStore, jc_adapter: JCAdapter) -> None:
        self.store = store
        self.jc = jc_adapter

    # ------------------------------------------------------------------
    # Rendering (H09): Harness-owned renderer over the stored JC result
    # ------------------------------------------------------------------

    def render_bytes(
        self, matter_id: str, business_task_id: str, *, run_id: str | None = None,
    ) -> dict[str, bytes]:
        selection = self.store.current_business_selection(matter_id, business_task_id)
        if selection is None:
            raise BusinessDeliveryError("business_selection_required_for_render")
        run_id = run_id or selection["run_id"] or self._latest_run_for(matter_id, business_task_id)
        link = self.store.business_run_link(run_id, business_task_id, matter_id=matter_id) if run_id else None
        if link is None or link["result_sha256"] is None:
            raise BusinessDeliveryError("business_run_result_required_for_render")
        result = self.store.business_run_result(link["link_id"], matter_id=matter_id)
        row = self._task_result(result, business_task_id)
        return {
            PRINCIPAL_FILE: self._render_principal(matter_id, business_task_id, selection, link, row),
            CALCULATION_FILE: self._render_calculation(row),
        }

    def _latest_run_for(self, matter_id: str, business_task_id: str) -> str | None:
        links = [
            link for link in (
                self.store.business_run_link(run["run_id"], business_task_id, matter_id=matter_id)
                for run in self._matter_runs(matter_id)
            )
            if link is not None and link["result_sha256"] is not None
        ]
        if not links:
            return None
        return max(links, key=lambda link: link["created_at"])["run_id"]

    def _matter_runs(self, matter_id: str) -> list[dict[str, Any]]:
        with self.store.transaction() as connection:
            rows = connection.execute(
                "SELECT run_id FROM runs WHERE matter_id=? ORDER BY created_at",
                (matter_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _task_result(run_result: dict[str, Any], business_task_id: str) -> dict[str, Any]:
        rows = run_result.get("business_results")
        if not isinstance(rows, list):
            raise BusinessDeliveryError("business_results_missing")
        for row in rows:
            if isinstance(row, dict) and row.get("task_id") == business_task_id:
                return row
        raise BusinessDeliveryError(f"business_result_task_missing:{business_task_id}")

    def _render_principal(
        self,
        matter_id: str,
        business_task_id: str,
        selection: dict[str, Any],
        link: dict[str, Any],
        row: dict[str, Any],
    ) -> bytes:
        model = self._selection_model(selection)
        lines = [
            "条件本金认定文本（受保护交付，依据已密封JC运行渲染）",
            f"案件：{matter_id}",
            f"业务任务：{business_task_id}（选择revision {selection['revision']}）",
            f"JC运行引用：{link['jc_run_ref']}",
            f"checker：{link['checker_profile']}",
            f"输入快照：{selection['snapshot_ref']}",
            "",
        ]
        if model:
            lines.append(f"主张本金P={_r(model.get('principal', model.get('P', '未提供')))}")
            if "per_period" in model:
                lines.append(f"单期费用q={_r(model['per_period'])}")
            if "prob_recognized" in model:
                lines.append(f"事实成立概率p={_r(model['prob_recognized'])}（模型设定，非法院认定）")
            lines.append("")
        balances = row.get("balances")
        if isinstance(balances, dict):
            lines.append(f"余额R（原始带符号）＝{balances.get('R')}")
            lines.append(f"可主张金额C（非负）＝{balances.get('C')}")
            lines.append(f"超付金额U（非负）＝{balances.get('U')}")
        worlds = row.get("worlds")
        if isinstance(worlds, list):
            for world in worlds:
                C, U = _world_balance(world if isinstance(world, dict) else {})
                lines.append(
                    f"世界{world.get('world_key')}：可主张C＝{_r(C)}；超付U＝{_r(U)}"
                )
        completion = row.get("completion")
        if completion and completion != "EXACT":
            lines.append(f"完成程度：{completion}（本文件不声称全范围保证）")
        obligations = row.get("open_obligations") or []
        for obligation in obligations:
            lines.append(f"保留条件：{obligation}")
        empirical = row.get("empirical_status")
        if empirical and empirical != "calibrated":
            lines.append("概率口径：合成/未校准模型推演，不作为真实胜率")
        return ("\n".join(lines) + "\n").encode("utf-8")

    def _selection_model(self, selection: dict[str, Any]) -> dict[str, Any]:
        snapshot = self.store.business_snapshot(selection["snapshot_ref"])
        model = snapshot["payload"].get("model")
        return model if isinstance(model, dict) else {}

    def _render_calculation(self, row: dict[str, Any]) -> bytes:
        payload: dict[str, Any] = {
            "schema_version": "1.0",
            "task_id": row.get("task_id"),
            "completion": row.get("completion"),
        }
        for name in ("issue_id", "requirement_id", "profile", "worlds", "analytics", "balances"):
            if row.get(name) is not None:
                payload[name] = row[name]
        return canonical_json(payload)

    # ------------------------------------------------------------------
    # Staging + verify-only (H10)
    # ------------------------------------------------------------------

    def staging_dir(self, run_id: str, business_task_id: str) -> Path:
        return (
            self.store.state_root / "business-deliveries" / run_id / business_task_id / "staging"
        )

    def stage_and_verify(
        self, matter_id: str, run_id: str, business_task_id: str,
    ) -> dict[str, Any]:
        """Render, write staging files, read actual bytes, call verify-only."""
        rendered = self.render_bytes(matter_id, business_task_id)
        if set(rendered) != BUSINESS_ARTIFACT_NAMES:
            raise BusinessDeliveryError("business_artifact_set_invalid")
        link = self.store.business_run_link(run_id, business_task_id, matter_id=matter_id)
        if link is None or link["jc_run_ref"] is None:
            raise BusinessDeliveryError("business_run_not_evaluated")
        selection = self.store.current_business_selection(matter_id, business_task_id)
        if selection is None or selection["snapshot_ref"] != link["selection_ref"]:
            raise MatterConflictError("business_delivery_selection_changed")
        staging = self.staging_dir(run_id, business_task_id)
        staging.mkdir(parents=True, exist_ok=True)
        bindings: dict[str, dict[str, Any]] = {}
        actual: dict[str, bytes] = {}
        for name, payload in rendered.items():
            target = staging / name
            temporary = staging / f".{name}.tmp"
            temporary.write_bytes(payload)
            os.replace(temporary, target)
            # Read the ACTUAL bytes back from disk — this is what JC sees.
            data = target.read_bytes()
            digest = self.store.cas.digest(data)
            cas_record = self.store.cas.put_bytes(data)
            if cas_record["sha256"] != digest:
                raise BusinessDeliveryError("business_stage_cas_mismatch")
            bindings[name] = {"sha256": digest, "length": len(data)}
            actual[name] = data
        check = self.store.record_business_delivery_check(
            matter_id, run_id, business_task_id,
            jc_run_ref=str(link["jc_run_ref"]), artifact_bindings=bindings,
        )
        try:
            receipt = self.jc.verify_business_delivery(
                run_identity_ref=str(link["jc_run_ref"]),
                business_task_id=business_task_id,
                selected_input_ref=selection["snapshot_ref"],
                artifacts=actual,
            )
        except Exception as error:
            updated = self.store.update_business_delivery_check(
                check["check_id"], status="REJECTED", reasons=[str(error)],
            )
            return {"status": "REJECTED", "check": updated, "reason": str(error)}
        accepted = str(receipt.get("status")) in {"ACCEPTED", "PASS", "VERIFIED"}
        updated = self.store.update_business_delivery_check(
            check["check_id"],
            status="VERIFIED" if accepted else "REJECTED",
            verification_ref=str(receipt.get("verification_record_ref") or receipt.get("status")),
            reasons=[] if accepted else [str(receipt.get("status"))],
        )
        return {"status": updated["status"], "check": updated, "verify_receipt": receipt}

    # ------------------------------------------------------------------
    # Atomic finish (H11/BC27/BC28)
    # ------------------------------------------------------------------

    def finalize_delivery(
        self, matter_id: str, run_id: str, business_task_id: str, check_id: str,
    ) -> dict[str, Any]:
        """Promote staging to final only if every binding still matches.

        The rename stays inside one directory and the delivered bytes are
        re-hashed after the move; a changed selection revision or changed
        bytes marks the check STALE instead of completing.
        """
        selection = self.store.current_business_selection(matter_id, business_task_id)
        if selection is None:
            raise BusinessDeliveryError("business_selection_required_for_finalize")
        staging = self.staging_dir(run_id, business_task_id)
        bindings: dict[str, dict[str, Any]] = {}
        for name in sorted(BUSINESS_ARTIFACT_NAMES):
            target = staging / name
            if not target.is_file():
                raise BusinessDeliveryError(f"business_staging_file_missing:{name}")
            data = target.read_bytes()
            digest = self.store.cas.digest(data)
            # Same CAS bytes as at verification time (BC28: identical content).
            self.store.cas.put_bytes(data)
            bindings[name] = {"sha256": digest, "length": len(data)}
        check = self.store.business_delivery_check(check_id, matter_id=matter_id)
        if check["run_id"] != run_id or check["business_task_id"] != business_task_id:
            raise MatterConflictError("business_delivery_check_identity_mismatch")
        try:
            committed = self.store.finalize_business_delivery(
                check_id,
                expected_selection_revision=selection["revision"],
                artifact_bindings=bindings,
            )
        except MatterConflictError:
            raise
        final_dir = staging.parent / "final"
        final_dir.mkdir(parents=True, exist_ok=True)
        delivered: dict[str, dict[str, Any]] = {}
        for name, binding in bindings.items():
            source = staging / name
            target = final_dir / name
            if target.exists():
                os.replace(target, staging / f".superseded.{name}")
            os.replace(source, target)
            data = target.read_bytes()
            if self.store.cas.digest(data) != binding["sha256"]:
                raise BusinessDeliveryError("business_final_bytes_drift")
            delivered[name] = {"path": str(target), **binding}
        return {
            "status": "COMPLETED", "check": committed,
            "delivered": delivered,
            "selection_revision": selection["revision"],
        }
