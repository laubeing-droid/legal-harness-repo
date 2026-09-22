"""W-unit business object commands (0b steps 1+8, construction §3.2.1/§3.2.7).

One real persistence action per frozen bridge method (provider=harness): every
command goes through command_tx (authorize BEFORE idempotent replay), writes
its business rows, its change_seq event and the audit chain entry in the SAME
transaction, and returns the frozen output shape. Test data only in tests.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any, Callable, Iterator

from ..providers import load_cas_json
from ..runtime.protocol import canonical_json as _canonical
from ..state.audit_chain import append_audit, export_mirror, verify_rows
from ..state.command_tx import execute_command

MONEY_RE = re.compile(r"^-?\d+$")


class UnitsError(ValueError):
    """Bridge-visible typed error; str(...) is the error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(payload)).hexdigest()


def _ref_text(ref: Any) -> str:
    if not isinstance(ref, dict):
        raise UnitsError("ref_invalid")
    owner = ref.get("owner")
    if owner not in {"harness", "jc", "codices", "anonymizer", "manuals", "persona", "host"}:
        raise UnitsError("ref_owner_unknown")
    if not isinstance(ref.get("id"), str) or not ref["id"]:
        raise UnitsError("ref_invalid")
    version = ref.get("version")
    return f"{owner}:{ref.get('kind', 'object')}:{ref['id']}:{version}"


def _require_fields(payload: dict[str, Any], required: set[str], allowed: set[str]) -> None:
    if not isinstance(payload, dict):
        raise UnitsError("fields_not_closed")
    missing = required - set(payload)
    extra = set(payload) - allowed
    if missing:
        raise UnitsError(f"fields_missing:{sorted(missing)}")
    if extra:
        raise UnitsError(f"fields_not_closed:{sorted(extra)}")


def _matter_scope(scope: dict[str, Any]) -> tuple[str, str | None]:
    _require_fields(scope, {"kind"}, {"kind", "matterId", "runId"})
    if scope["kind"] == "matter":
        if not isinstance(scope.get("matterId"), str) or not scope["matterId"]:
            raise UnitsError("scope_mismatch")
        return scope["matterId"], scope.get("runId")
    raise UnitsError("scope_mismatch")


def _command_key(key: dict[str, Any]) -> tuple[str, str | None, int | None]:
    _require_fields(
        key, {"requestId", "targetId", "expectedRevision", "inputRefs"},
        {"requestId", "targetId", "expectedRevision", "inputRefs"},
    )
    return key["requestId"], key.get("targetId"), key.get("expectedRevision")


# ----------------------------------------------------------------------
# B05 law-check snapshots (02 card §02-4; field vocabulary is the frozen
# plan-v4.2 runtime-contract draft — this repo may not redefine it).
# ----------------------------------------------------------------------

LAW_CHECK_SNAPSHOT_KIND = "law-check-snapshot"
LAW_CHECK_SCHEMA_VERSION = "1.0.0-draft"
# Machine snapshots stay candidate-labelled; lawyer review only ever arrives
# through the existing human-decision authority, never through this ledger.
LAW_CHECK_OUTPUT_LABEL = "候选/待律师核验"
_REF_FIELDS = frozenset({"owner", "kind", "id", "version", "matterId", "digest"})
_REF_OWNERS = frozenset({"harness", "jc", "manuals", "codices", "anonymizer", "host"})
_SNAPSHOT_FIELDS = frozenset({
    "schemaVersion", "matterId", "factRefs", "ruleVersionRefs", "procedureEventRefs",
    "assessments", "overallStatus", "outputLabel", "reviewDecisionRef",
    "supersedesSnapshotRef",
})
_ASSESSMENT_FIELDS = frozenset({
    "ruleId", "conceptId", "ruleVersionRef", "decision", "conditions", "legalBasis",
    "reasonCode", "reasoningSteps", "reviewStatus", "presentation", "citationUse",
})
_CONDITION_FIELDS = frozenset({"conditionId", "state", "factRefs", "explanation"})
_LEGAL_BASIS_FIELDS = frozenset({
    "ruleId", "sourceRef", "article", "officialUrl", "locator", "supportStatus",
})
_OVERALL_STATUSES = frozenset({"candidate", "pending_legal_review"})
_DECISIONS = frozenset({"applicable", "inapplicable", "undetermined"})
_PRESENTATIONS = frozenset({"normal_with_status", "demoted_with_status", "pending"})
_CITATION_USES = frozenset({
    "candidate_support", "historical_or_opposing_only", "pending_review",
})
_CONDITION_STATES = frozenset({"established", "negated", "unknown"})
_SUPPORT_STATUSES = frozenset({
    "verified_locator_only", "supported_after_review", "disputed", "unverified",
})

# Ledger objects whose revision this case owns outright. Freshness reads these
# matter-scoped tables and never the globally keyed object_revisions id: two
# matters may name the same object, and one case's write would otherwise make
# another case's moved-on source look current again.
_CASE_VERSIONED_SOURCES = {
    "fact": ("case_facts", "fact_id"),
    "issue": ("case_issues", "issue_id"),
    "procedure_event": ("procedure_events", "procedure_event_id"),
}
_REF_VERSION_RE = re.compile(r"^[1-9][0-9]*$")
# SQLite INTEGER bounds: a longer digit run is contract-legal but cannot be
# bound as a revision, so it is refused as a bad version, not as an overflow.
_REF_VERSION_MAX_DIGITS = 18


def _require_text(value: Any, code: str) -> str:
    if not isinstance(value, str) or not value:
        raise UnitsError(code)
    return value


def _require_enum(value: Any, allowed: frozenset[str], code: str) -> str:
    _require_text(value, code)
    if value not in allowed:
        raise UnitsError(code)
    return value


def _require_ref_list(refs: Any, path: str, matter_id: str, *, required: bool) -> None:
    if not isinstance(refs, list) or (required and not refs):
        raise UnitsError(f"law_check_{path}_invalid")
    for ref in refs:
        _require_ref(ref, path, matter_id)


def _require_ref(ref: Any, path: str, matter_id: str) -> None:
    if not isinstance(ref, dict) or set(ref) != _REF_FIELDS:
        raise UnitsError(f"law_check_ref_fields_not_closed:{path}")
    _require_enum(ref["owner"], _REF_OWNERS, f"ref_owner_unknown:{path}")
    _require_text(ref["kind"], f"law_check_ref_fields_not_closed:{path}")
    _require_text(ref["id"], f"law_check_ref_fields_not_closed:{path}")
    if (not isinstance(ref["version"], str)
            or not _REF_VERSION_RE.match(ref["version"])
            or len(ref["version"]) > _REF_VERSION_MAX_DIGITS):
        raise UnitsError(f"law_check_ref_version_invalid:{path}")
    if ref["digest"] is not None and not isinstance(ref["digest"], str):
        raise UnitsError(f"law_check_ref_fields_not_closed:{path}")
    # Iron rule: a case-owned reference may never point outside the request scope.
    if ref["matterId"] is not None and ref["matterId"] != matter_id:
        raise UnitsError("scope_mismatch")
    if ref["owner"] == "harness" and ref["matterId"] is None:
        raise UnitsError(f"law_check_ref_scope_missing:{path}")


def _snapshot_refs(snapshot: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every source reference the snapshot's outcome depends on."""
    yield from snapshot["factRefs"]
    yield from snapshot["ruleVersionRefs"]
    yield from snapshot["procedureEventRefs"]
    for assessment in snapshot["assessments"]:
        yield assessment["ruleVersionRef"]
        for condition in assessment["conditions"]:
            yield from condition["factRefs"]
        for basis in assessment["legalBasis"]:
            yield basis["sourceRef"]


def _validate_law_check_snapshot(snapshot: Any, matter_id: str) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        raise UnitsError("law_check_snapshot_invalid")
    _require_fields(snapshot, set(_SNAPSHOT_FIELDS), set(_SNAPSHOT_FIELDS))
    if snapshot["schemaVersion"] != LAW_CHECK_SCHEMA_VERSION:
        raise UnitsError("law_check_schema_version_invalid")
    if snapshot["matterId"] != matter_id:
        raise UnitsError("scope_mismatch")
    _require_ref_list(snapshot["factRefs"], "fact_refs", matter_id, required=False)
    _require_ref_list(snapshot["ruleVersionRefs"], "rule_version_refs", matter_id, required=True)
    _require_ref_list(snapshot["procedureEventRefs"], "procedure_event_refs", matter_id,
                      required=False)
    _require_enum(snapshot["overallStatus"], _OVERALL_STATUSES,
                  "law_check_overall_status_invalid")
    if snapshot["outputLabel"] != LAW_CHECK_OUTPUT_LABEL:
        raise UnitsError("law_check_output_label_invalid")
    if snapshot["reviewDecisionRef"] is not None:
        raise UnitsError("law_check_review_decision_machine_snapshot")
    supersedes = snapshot["supersedesSnapshotRef"]
    if supersedes is not None:
        _require_ref(supersedes, "supersedesSnapshotRef", matter_id)
        if (supersedes["owner"] != "harness"
                or supersedes["kind"] != LAW_CHECK_SNAPSHOT_KIND):
            raise UnitsError("law_check_supersedes_kind_invalid")
    if not isinstance(snapshot["assessments"], list) or not snapshot["assessments"]:
        raise UnitsError("law_check_assessments_invalid")
    for assessment in snapshot["assessments"]:
        _validate_assessment(assessment, matter_id)
    return snapshot


def _validate_assessment(assessment: Any, matter_id: str) -> None:
    if not isinstance(assessment, dict):
        raise UnitsError("law_check_assessment_invalid")
    _require_fields(assessment, set(_ASSESSMENT_FIELDS), set(_ASSESSMENT_FIELDS))
    _require_text(assessment["ruleId"], "law_check_assessment_invalid")
    _require_text(assessment["conceptId"], "law_check_assessment_invalid")
    _require_text(assessment["reasonCode"], "law_check_assessment_invalid")
    _require_ref(assessment["ruleVersionRef"], "ruleVersionRef", matter_id)
    _require_enum(assessment["decision"], _DECISIONS, "law_check_decision_invalid")
    if assessment["reviewStatus"] != "pending_lawyer_review":
        raise UnitsError("law_check_review_status_invalid")
    _require_enum(assessment["presentation"], _PRESENTATIONS, "law_check_presentation_invalid")
    _require_enum(assessment["citationUse"], _CITATION_USES, "law_check_citation_use_invalid")
    if not isinstance(assessment["conditions"], list) or not assessment["conditions"]:
        raise UnitsError("law_check_conditions_invalid")
    for condition in assessment["conditions"]:
        _validate_condition(condition, matter_id)
    if not isinstance(assessment["legalBasis"], list):
        raise UnitsError("law_check_legal_basis_invalid")
    for basis in assessment["legalBasis"]:
        _validate_legal_basis(basis, matter_id)
    if not isinstance(assessment["reasoningSteps"], list) or not assessment["reasoningSteps"]:
        raise UnitsError("law_check_reasoning_steps_invalid")
    for step in assessment["reasoningSteps"]:
        _require_text(step, "law_check_reasoning_steps_invalid")


def _validate_condition(condition: Any, matter_id: str) -> None:
    if not isinstance(condition, dict):
        raise UnitsError("law_check_condition_invalid")
    _require_fields(condition, set(_CONDITION_FIELDS), set(_CONDITION_FIELDS))
    _require_text(condition["conditionId"], "law_check_condition_invalid")
    _require_text(condition["explanation"], "law_check_condition_invalid")
    _require_enum(condition["state"], _CONDITION_STATES, "law_check_condition_state_invalid")
    _require_ref_list(condition["factRefs"], "condition_fact_refs", matter_id, required=False)


def _validate_legal_basis(basis: Any, matter_id: str) -> None:
    if not isinstance(basis, dict):
        raise UnitsError("law_check_legal_basis_invalid")
    _require_fields(basis, set(_LEGAL_BASIS_FIELDS), set(_LEGAL_BASIS_FIELDS))
    _require_text(basis["ruleId"], "law_check_legal_basis_invalid")
    _require_text(basis["article"], "law_check_legal_basis_invalid")
    _require_text(basis["locator"], "law_check_legal_basis_invalid")
    if not isinstance(basis["officialUrl"], str) or not basis["officialUrl"].startswith("https://"):
        raise UnitsError("law_check_basis_url_invalid")
    _require_enum(basis["supportStatus"], _SUPPORT_STATUSES, "law_check_basis_support_invalid")
    _require_ref(basis["sourceRef"], "legalBasis.sourceRef", matter_id)


class HarnessUnits:
    """Provider implementation for the harness W methods (no getattr dispatch:
    provider_registry binds these names explicitly)."""

    KNOWN_MODEL_VERSIONS = frozenset({"issue-human-residual/1"})

    def __init__(self, store: Any) -> None:
        self.store = store
        # M2 F-C: composition-root-injected resolver for foreign-owner refs
        # (same pattern as event_importer_factory). The bridge routes e.g.
        # owner="anonymizer" bundle/manifest refs to the 05 public surface;
        # harness never reads another repo's internals directly.
        self._external_ref_resolver: Callable[[dict[str, Any]], dict[str, Any]] | None = None

    def set_external_ref_resolver(
        self, resolver: Callable[[dict[str, Any]], dict[str, Any]] | None,
    ) -> None:
        """Compose the cross-owner ref resolution port (M2 F-C).

        resolver(ref_dict) must return {"materials": [Material DTO, ...]} for
        the referenced external bundle/manifest, or raise. Absent resolver +
        foreign ref = ref_store_unavailable (retryable, honest)."""
        self._external_ref_resolver = resolver

    # ------------------------------------------------------------------
    # command executor
    # ------------------------------------------------------------------

    def _run(
        self, *, actor_id: str, scope: dict[str, Any], key: dict[str, Any],
        command: dict[str, Any], apply: Callable[[sqlite3.Connection], dict],
        stream: str | None = None, event_kind: str = "unit_command",
        audit: dict[str, Any] | None = None, matter_required: bool = True,
    ) -> dict[str, Any]:
        matter_id, _run_id = _matter_scope(scope)
        request_id, target_id, expected_revision = _command_key(key)
        if not isinstance(actor_id, str) or not actor_id:
            raise UnitsError("actor_invalid")

        def _authorize() -> None:
            if matter_required:
                with self.store.transaction() as connection:
                    row = connection.execute(
                        "SELECT 1 FROM matters WHERE matter_id=?", (matter_id,),
                    ).fetchone()
                if row is None:
                    raise UnitsError("scope_mismatch")

        def _apply_tx(connection: sqlite3.Connection) -> dict[str, Any]:
            result = apply(connection)
            connection.execute(
                "INSERT INTO change_events(matter_id, kind, ref_json, recorded_at)"
                " VALUES (?, ?, ?, ?)",
                (matter_id, event_kind,
                 _canonical({"actor": actor_id, **(audit or {})}).decode("utf-8"), _now()),
            )
            append_audit(connection, stream or f"matter:{matter_id}", {
                "kind": event_kind, "actor": actor_id, **(audit or {}),
            })
            return result

        connection = self.store._connect()
        connection.row_factory = sqlite3.Row
        try:
            return execute_command(
                connection, actor_id=actor_id, scope_key=f"matter:{matter_id}",
                request_id=request_id, command=command, target_id=target_id,
                expected_revision=expected_revision, authorize=_authorize, apply=_apply_tx,
            )
        finally:
            connection.close()

    def _saved(self, ref: dict[str, Any], revision: int, receipt: dict[str, Any]) -> dict[str, Any]:
        return {"ref": ref, "revision": revision, "changeSeq": receipt["changeSeq"], "receipt": receipt["receipt"]}

    @staticmethod
    def _receipt(connection: sqlite3.Connection, scope: dict[str, Any],
                 input_refs: list, output_refs: list) -> dict[str, Any]:
        last = connection.execute(
            "SELECT seq FROM change_events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        change_seq = int(last["seq"]) if last is not None else 0
        receipt_ref = {"owner": "harness", "kind": "receipt",
                       "id": f"rcpt-{change_seq}", "version": "1",
                       "matterId": scope.get("matterId")}
        return {
            "ref": receipt_ref, "scope": scope,
            "inputRefs": input_refs, "outputRefs": output_refs, "issuedAt": _now(),
            "changeSeq": change_seq,
        }

    # ------------------------------------------------------------------
    # W05 materials
    # ------------------------------------------------------------------

    def decide_materials(self, actor_id: str, scope: dict, key: dict,
                         material_refs: list, decision: dict) -> dict:
        _matter_scope(scope)
        _require_fields(decision, {"action", "reasonRef", "receiptRef"},
                        {"action", "reasonRef", "receiptRef"})
        if decision["action"] not in {"accept", "reject", "withdraw", "needs_review"}:
            raise UnitsError(f"decision_action_invalid:{decision['action']}")
        admission = {"accept": "accepted", "reject": "rejected",
                     "withdraw": "withdrawn", "needs_review": "candidate"}[decision["action"]]
        command = {"op": "decide_materials", "materialRefs": material_refs,
                   "decision": decision}
        input_refs = [_ref_text(ref) for ref in material_refs]

        def _apply(connection: sqlite3.Connection) -> dict:
            accepted: list[dict] = []
            now = _now()
            for ref in material_refs:
                row = connection.execute(
                    """
                    SELECT * FROM material_candidates
                    WHERE matter_id=? AND material_id=? AND revision=(
                      SELECT MAX(revision) FROM material_candidates
                      WHERE matter_id=? AND material_id=?)
                    """,
                    (scope["matterId"], ref["id"], scope["matterId"], ref["id"]),
                ).fetchone()
                if row is None:
                    raise UnitsError(f"ref_not_found:{ref['id']}")
                connection.execute(
                    "UPDATE material_candidates SET admission=?, updated_at=?"
                    " WHERE matter_id=? AND material_id=? AND revision=?",
                    (admission, now, scope["matterId"], ref["id"], row["revision"]),
                )
                connection.execute(
                    "INSERT INTO material_decisions(decision_id, matter_id, material_id,"
                    " material_revision, decision, decision_ref, recorded_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (f"matdec-{key['requestId']}-{ref['id']}", scope["matterId"],
                     ref["id"], row["revision"], decision["action"],
                     _ref_text(decision["receiptRef"]), now),
                )
                if admission == "accepted":
                    accepted.append(ref)
            receipt = self._receipt(connection, scope, input_refs, accepted)
            return {"acceptedRefs": accepted, "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="material_decision",
            audit={"decision": admission, "materialRefs": input_refs},
        )

    def withdraw_material(self, actor_id: str, scope: dict, key: dict,
                          material_ref: dict, decision: dict) -> dict:
        _require_fields(decision, {"action", "reasonRef", "receiptRef"},
                        {"action", "reasonRef", "receiptRef"})
        if decision["action"] != "withdraw":
            raise UnitsError("decision_action_invalid")
        command = {"op": "withdraw_material", "materialRef": material_ref}
        closure = self.store.invalidation_closure(
            source_owner=material_ref.get("owner", "harness"),
            source_id=material_ref["id"],
            source_version=str(material_ref.get("version", "1")),
        )

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                """
                SELECT revision FROM material_candidates
                WHERE matter_id=? AND material_id=?
                ORDER BY revision DESC LIMIT 1
                """,
                (scope["matterId"], material_ref["id"]),
            ).fetchone()
            if row is not None:
                connection.execute(
                    "UPDATE material_candidates SET admission='withdrawn', updated_at=?"
                    " WHERE matter_id=? AND material_id=? AND revision=?",
                    (_now(), scope["matterId"], material_ref["id"], row["revision"]),
                )
            invalidated = self.store.invalidate_closure_tx(
                connection, source_ref=material_ref,
                decision_ref=_ref_text(decision["receiptRef"]),
            )
            receipt = self._receipt(connection, scope, [_ref_text(material_ref)], [])
            return {
                "invalidatedRefs": [
                    {"owner": row["owner"], "kind": "object", "id": row["object_id"],
                     "version": str(row["version"]), "matterId": scope.get("matterId")}
                    for row in invalidated["invalidated"]
                ],
                "receipt": receipt,
            }

        return self._run(
            actor_id=actor_id, scope=scope, key=key,
            command=command, apply=_apply, event_kind="material_withdrawn",
            audit={"materialRef": _ref_text(material_ref),
                   "closureSize": len(closure)},
        )

    # ------------------------------------------------------------------
    # W07/W13 facts, issues, links, reviews
    # ------------------------------------------------------------------

    def _save_versioned(self, actor_id: str, scope: dict, key: dict, *,
                        kind: str, payload: dict, table: str,
                        event_kind: str) -> dict:
        _matter_scope(scope)
        object_id = payload["id"]
        revision = int(payload["revision"])
        if revision < 1:
            raise UnitsError("revision_invalid")
        payload = {**payload, "ref": {"owner": "harness", "kind": kind,
                                      "id": object_id, "version": str(revision),
                                      "matterId": scope["matterId"]}}
        body = _canonical(payload).decode("utf-8")
        record_hash = _digest(payload)
        command = {"op": f"save_{kind}", "id": object_id, "revision": revision}
        ref = payload["ref"]

        def _apply(connection: sqlite3.Connection) -> dict:
            current = connection.execute(
                f"SELECT MAX(revision) AS rev FROM {table} WHERE matter_id=? AND {kind}_id=?"
                if table in {"case_facts", "case_issues", "procedure_events"}
                else f"SELECT MAX(revision) AS rev FROM {table} WHERE matter_id=? AND id=?",
                (scope["matterId"], object_id),
            ).fetchone()
            top = current["rev"] if current is not None else None
            if table in {"case_facts", "case_issues", "procedure_events"}:
                exists = connection.execute(
                    f"SELECT 1 FROM {table} WHERE matter_id=? AND {kind}_id=? AND revision=?",
                    (scope["matterId"], object_id, revision),
                ).fetchone()
                insert = f"""
                    INSERT INTO {table}({kind}_id, matter_id, revision, {kind}_json,
                        record_hash, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """
            else:
                exists = connection.execute(
                    f"SELECT 1 FROM {table} WHERE matter_id=? AND id=? AND revision=?",
                    (scope["matterId"], object_id, revision),
                ).fetchone()
                insert = f"""
                    INSERT INTO {table}(id, matter_id, revision, {kind.rsplit('_', 1)[0]}_json,
                        record_hash, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """
            if exists is not None:
                raise UnitsError("revision_conflict")
            if top is not None and revision <= int(top):
                raise UnitsError("revision_conflict")
            params: list = [object_id, scope["matterId"], revision, body, record_hash]
            if table == "case_facts":
                establishment = payload.get("establishment")
                if establishment not in {"candidate", "established", "disputed", "withdrawn"}:
                    raise UnitsError(f"establishment_invalid:{establishment}")
                insert = insert.replace(
                    "record_hash, created_at, updated_at",
                    "record_hash, establishment, created_at, updated_at",
                ).replace("VALUES (?, ?, ?, ?, ?, ?, ?)",
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
                params.append(establishment)
            if table == "procedure_events":
                admission = payload.get("admission", "candidate")
                if admission not in {"candidate", "accepted", "withdrawn"}:
                    raise UnitsError(f"admission_invalid:{admission}")
                insert = insert.replace(
                    "record_hash, created_at, updated_at",
                    "record_hash, admission, created_at, updated_at",
                ).replace("VALUES (?, ?, ?, ?, ?, ?, ?)",
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
                params.append(admission)
            params.extend([_now(), _now()])
            connection.execute(insert, params)
            connection.execute(
                """
                INSERT INTO object_revisions(object_id, owner, kind, matter_id, revision,
                    state, ref_json, created_at, updated_at)
                VALUES (?, 'harness', ?, ?, ?, 'active', ?, ?, ?)
                ON CONFLICT(object_id) DO UPDATE SET
                    revision=excluded.revision, ref_json=excluded.ref_json, updated_at=excluded.updated_at
                """,
                (object_id, kind, scope["matterId"], revision,
                 _canonical(ref).decode("utf-8"), _now(), _now()),
            )
            receipt = self._receipt(connection, scope, [], [ref])
            return {"ref": ref, "revision": revision,
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key,
            command=command, apply=_apply, event_kind=event_kind,
            audit={f"{kind}Ref": ref, "revision": revision},
        )

    def save_fact(self, actor_id: str, scope: dict, key: dict, fact: dict) -> dict:
        self._validate_fact(fact)
        return self._save_versioned(
            actor_id, scope, key, kind="fact", payload=fact,
            table="case_facts", event_kind="fact_saved",
        )

    @staticmethod
    def _validate_fact(fact: dict) -> None:
        _require_fields(
            fact,
            {"id", "revision", "text", "establishment", "sourceLocations",
             "partyIds", "issueIds"},
            {"id", "revision", "text", "establishment", "sourceLocations",
             "partyIds", "issueIds", "decisionRef"},
        )
        if fact["establishment"] not in {"candidate", "established", "disputed", "withdrawn"}:
            raise UnitsError(f"establishment_invalid:{fact['establishment']}")
        for location in fact["sourceLocations"]:
            _require_fields(location, {"materialRef", "documentId", "pageIndex", "blockId"},
                            {"materialRef", "volumeId", "documentId", "pageIndex",
                             "printedPageLabel", "blockId", "span", "bbox", "tableId", "cellId"})
            if not isinstance(location["pageIndex"], int) or location["pageIndex"] < 1:
                raise UnitsError("page_index_must_start_at_1")
            span = location.get("span")
            if span is not None:
                _require_fields(span, {"startCodePoint", "endCodePoint"},
                                {"startCodePoint", "endCodePoint"})
                if span["endCodePoint"] < span["startCodePoint"]:
                    raise UnitsError("span_invalid")
        if fact["establishment"] == "established" and not fact.get("decisionRef"):
            raise UnitsError("established_requires_decision")

    def save_issue(self, actor_id: str, scope: dict, key: dict, issue: dict) -> dict:
        _require_fields(issue, {"id", "revision", "title", "claimRefs", "factRefs", "partyIds"},
                        {"id", "revision", "title", "claimRefs", "factRefs", "partyIds"})
        return self._save_versioned(
            actor_id, scope, key, kind="issue", payload=issue,
            table="case_issues", event_kind="issue_saved",
        )

    def save_procedure_event(self, actor_id: str, scope: dict, key: dict, event: dict) -> dict:
        _require_fields(
            event, {"id", "revision", "matterId", "kind"}, {"id", "revision", "matterId", "kind"},
        )
        if event["matterId"] != scope["matterId"]:
            raise UnitsError("scope_mismatch")
        return self._save_versioned(
            actor_id, scope, key, kind="procedure_event", payload=event,
            table="procedure_events", event_kind="procedure_event_saved",
        )

    def link_case_objects(self, actor_id: str, scope: dict, key: dict, links: list) -> dict:
        _matter_scope(scope)
        if not isinstance(links, list) or not links:
            raise UnitsError("links_required")
        link_ids: list[str] = []
        command = {"op": "link_case_objects", "count": len(links)}

        def _apply(connection: sqlite3.Connection) -> dict:
            now = _now()
            for link in links:
                _require_fields(link, {"dependentRef", "sourceRef", "relation"},
                                {"dependentRef", "sourceRef", "relation"})
                dependent = _ref_text(link["dependentRef"])
                source = _ref_text(link["sourceRef"])
                link_id = "link-" + hashlib.sha256(
                    f"{scope['matterId']}|{dependent}|{source}|{link['relation']}".encode("utf-8"),
                ).hexdigest()[:24]
                connection.execute(
                    """
                    INSERT INTO case_object_links(link_id, matter_id, dependent_ref_json,
                        source_ref_json, relation, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(link_id) DO NOTHING
                    """,
                    (link_id, scope["matterId"],
                     _canonical(link["dependentRef"]).decode("utf-8"),
                     _canonical(link["sourceRef"]).decode("utf-8"),
                     link["relation"], now),
                )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO object_dependencies(
                      dependent_owner, dependent_id, dependent_version,
                      source_owner, source_id, source_version, relation, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (link["dependentRef"].get("owner", "harness"), link["dependentRef"]["id"],
                     str(link["dependentRef"].get("version", "1")),
                     link["sourceRef"].get("owner", "harness"), link["sourceRef"]["id"],
                     str(link["sourceRef"].get("version", "1")),
                     link["relation"], now),
                )
                link_ids.append(link_id)
            receipt = self._receipt(connection, scope, [], [])
            return {"linkIds": link_ids, "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="case_objects_linked", audit={"linkCount": len(links)},
        )

    def query_case_objects(self, scope: dict, issue_id: str | None, cursor: dict | None) -> dict:
        matter_id, _ = _matter_scope(scope)
        if cursor is not None:
            if not isinstance(cursor, dict) or cursor.get("matterId") != matter_id:
                raise UnitsError("cursor_expired")
            after_seq = int(cursor.get("afterSeq", 0))
        else:
            after_seq = 0
        with self.store.transaction() as connection:
            if issue_id:
                rows = connection.execute(
                    """
                    SELECT ci.issue_json, ce.seq FROM case_issues ci
                    JOIN change_events ce ON ce.matter_id=ci.matter_id AND ce.kind='issue_saved'
                    WHERE ci.matter_id=? AND ci.issue_json LIKE ?
                      AND ce.seq > ? ORDER BY ce.seq LIMIT 101
                    """,
                    (matter_id, f"%\"{issue_id}\"%", after_seq),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT ref_json, seq FROM change_events
                    WHERE matter_id=? AND kind IN ('issue_saved','fact_saved')
                      AND seq > ? ORDER BY seq LIMIT 101
                    """,
                    (matter_id, after_seq),
                ).fetchall()
        items = [json.loads(row[0]) for row in rows[:100]]
        next_cursor = None
        if len(rows) > 100 and rows:
            next_cursor = {"matterId": matter_id, "afterSeq": int(rows[99]["seq"])}
        return {"items": items, "nextCursor": next_cursor,
                "sourceRevision": int(rows[-1]["seq"]) if rows else after_seq}

    def start_review_round(self, actor_id: str, scope: dict, key: dict,
                           material_refs: list, purpose: str) -> dict:
        _matter_scope(scope)
        round_id = f"round-{key['requestId'][:24]}"
        command = {"op": "start_review_round", "roundId": round_id, "purpose": purpose}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO review_rounds(round_id, matter_id, purpose, material_refs_json,
                    state, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'open', ?, ?)
                ON CONFLICT(round_id) DO NOTHING
                """,
                (round_id, scope["matterId"], purpose,
                 _canonical(material_refs).decode("utf-8"), _now(), _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": {"owner": "harness", "kind": "review-round", "id": round_id,
                            "version": "1", "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="review_round_started", audit={"roundId": round_id},
        )

    def save_case_note(self, actor_id: str, scope: dict, key: dict, review_round_ref: Any,
                       note_ref: dict, source_locations: list) -> dict:
        _matter_scope(scope)
        note_id = f"note-{key['requestId'][:24]}"
        command = {"op": "save_case_note", "noteId": note_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO case_notes(note_id, matter_id, round_id, note_ref,
                    source_locations_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(note_id) DO NOTHING
                """,
                (note_id, scope["matterId"],
                 review_round_ref.get("id") if isinstance(review_round_ref, dict) else None,
                 _ref_text(note_ref),
                 _canonical(source_locations).decode("utf-8"), _now()),
            )
            receipt = self._receipt(connection, scope, [], [note_ref])
            return {"ref": {"owner": "harness", "kind": "case-note", "id": note_id,
                            "version": "1", "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="case_note_saved", audit={"noteId": note_id},
        )

    # ------------------------------------------------------------------
    # W08 lifecycle
    # ------------------------------------------------------------------

    TRANSITIONS = {
        "open_matter": "open", "stage_change": "stage_change", "close": "closed",
        "reopen": "open", "resume_execution": "stage_change",
    }

    def create_matter(self, actor_id: str, scope: dict, key: dict,
                      profile_ref: dict, intake_ref: dict) -> dict:
        matter_id, _ = _matter_scope(scope)

        def _apply(connection: sqlite3.Connection) -> dict:
            try:
                connection.execute(
                    "INSERT INTO matters(matter_id, profile_ref, revision, created_at, updated_at)"
                    " VALUES (?, ?, 1, ?, ?)",
                    (matter_id, _ref_text(profile_ref), _now(), _now()),
                )
            except sqlite3.IntegrityError as error:
                raise UnitsError("idempotency_conflict") from error
            connection.execute(
                "INSERT INTO matter_lifecycle_events(lifecycle_id, matter_id, transition,"
                " source_refs_json, decision_ref, recorded_at) VALUES (?, ?, 'open', ?, NULL, ?)",
                (f"life-{key['requestId'][:24]}", matter_id,
                 _canonical([intake_ref]).decode("utf-8"), _now()),
            )
            receipt = self._receipt(connection, scope, [_ref_text(profile_ref)], [])
            return {"ref": {"owner": "harness", "kind": "matter", "id": matter_id,
                            "version": "1", "matterId": matter_id},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key,
            # The canonical command carries the full payload: two calls with
            # the same CommandKey but different intake/profiles MUST conflict
            # instead of replaying a cached result.
            command={"op": "create_matter", "matterId": matter_id,
                     "profile": _ref_text(profile_ref),
                     "intake": _ref_text(intake_ref)},
            apply=_apply,
            event_kind="matter_created", audit={"matterId": matter_id},
            matter_required=False,  # §0b.2: creation commands authorize a
            # non-existent target (expectedRevision=null); the FK-bound insert
            # in _apply is the existence check, not the authorize gate.
        )

    def transition_matter(self, actor_id: str, scope: dict, key: dict, transition: str,
                          source_refs: list, decision_ref: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        if transition not in self.TRANSITIONS:
            raise UnitsError(f"transition_invalid:{transition}")
        command = {"op": "transition_matter", "transition": transition}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                "INSERT INTO matter_lifecycle_events(lifecycle_id, matter_id, transition,"
                " source_refs_json, decision_ref, recorded_at) VALUES (?, ?, ?, ?, ?, ?)",
                (f"life-{key['requestId'][:24]}", matter_id, transition,
                 _canonical(source_refs).decode("utf-8"), _ref_text(decision_ref), _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": {"owner": "harness", "kind": "matter-lifecycle",
                            "id": f"life-{key['requestId'][:24]}", "version": "1",
                            "matterId": matter_id},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="matter_transition", audit={"transition": transition},
        )

    def save_meeting(self, actor_id: str, scope: dict, key: dict, meeting_ref: dict,
                     credential_refs: list) -> dict:
        return self._save_linked_object(
            actor_id, scope, key, kind="meeting", ref=meeting_ref,
            extra_refs=credential_refs, event_kind="meeting_saved",
        )

    def save_preservation(self, actor_id: str, scope: dict, key: dict, preservation_ref: dict,
                          court_expiry_ref: Any, guarantee_ref: Any) -> dict:
        return self._save_linked_object(
            actor_id, scope, key, kind="preservation", ref=preservation_ref,
            extra_refs=[court_expiry_ref, guarantee_ref],
            event_kind="preservation_saved",
        )

    def _save_linked_object(self, actor_id: str, scope: dict, key: dict, *, kind: str,
                            ref: dict, extra_refs: list, event_kind: str) -> dict:
        _matter_scope(scope)
        object_id = f"{kind}-{key['requestId'][:24]}"
        command = {"op": f"save_{kind}", "objectId": object_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO object_revisions(object_id, owner, kind, matter_id, revision,
                    state, ref_json, created_at, updated_at)
                VALUES (?, 'harness', ?, ?, 1, 'active', ?, ?, ?)
                ON CONFLICT(object_id) DO NOTHING
                """,
                (object_id, kind, scope["matterId"],
                 _canonical({"ref": _ref_text(ref),
                             "linked": [_ref_text(r) for r in extra_refs if r]}).decode("utf-8"),
                 _now(), _now()),
            )
            receipt = self._receipt(connection, scope, [_ref_text(ref)], [])
            return {"ref": {"owner": "harness", "kind": kind, "id": object_id,
                            "version": "1", "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind=event_kind, audit={"objectRef": _ref_text(ref)},
        )

    # ------------------------------------------------------------------
    # W09 / contacts
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize(name: str) -> str:
        return unicodedata.normalize("NFKC", name).strip().lower()

    def contacts_upsert(self, actor_id: str, scope: dict, key: dict, party_ref: dict,
                        alias_refs: list, relationship_refs: list) -> dict:
        _matter_scope(scope)
        party_id = party_ref["id"]
        display_name = str(party_ref.get("displayName") or party_id)
        command = {"op": "contacts_upsert", "partyId": party_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            now = _now()
            existing = connection.execute(
                "SELECT 1 FROM parties WHERE party_id=?", (party_id,),
            ).fetchone()
            if existing is None:
                connection.execute(
                    "INSERT INTO parties(party_id, display_name, normalized_name,"
                    " payload_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (party_id, display_name, self._normalize(display_name),
                     _canonical(party_ref).decode("utf-8"), now, now),
                )
            else:
                connection.execute(
                    "UPDATE parties SET display_name=?, updated_at=? WHERE party_id=?",
                    (display_name, now, party_id),
                )
            for alias in alias_refs:
                alias_text = str(alias.get("alias") or alias.get("id") or "")
                if not alias_text:
                    raise UnitsError("alias_invalid")
                connection.execute(
                    """
                    INSERT INTO party_aliases(alias_id, party_id, alias, normalized_alias, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(party_id, normalized_alias) DO NOTHING
                    """,
                    (alias.get("id") or f"alias-{hashlib.sha256(alias_text.encode('utf-8')).hexdigest()[:16]}",
                     party_id, alias_text, self._normalize(alias_text), now),
                )
            for relationship in relationship_refs:
                connection.execute(
                    """
                    INSERT INTO party_relationships(relationship_id, party_id,
                        related_party_id, kind, payload_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(relationship_id) DO NOTHING
                    """,
                    (relationship.get("id") or f"rel-{key['requestId'][:16]}-{len(relationship_refs)}",
                     party_id, relationship["relatedPartyId"],
                     relationship.get("kind", "related"),
                     _canonical(relationship).decode("utf-8"), now),
                )
            receipt = self._receipt(connection, scope, [], [party_ref])
            return {"ref": party_ref, "revision": 1,
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="party_upserted", audit={"partyId": party_id},
        )

    def contacts_search(self, scope: dict, query: str, cursor: dict | None) -> dict:
        _matter_scope(scope)
        normalized = self._normalize(query)
        with self.store.transaction() as connection:
            rows = connection.execute(
                """
                SELECT p.party_id, p.display_name FROM party_aliases a
                JOIN parties p ON p.party_id=a.party_id
                WHERE a.normalized_alias LIKE ? OR p.normalized_name LIKE ?
                ORDER BY p.party_id LIMIT 101
                """,
                (f"%{normalized}%", f"%{normalized}%"),
            ).fetchall()
        items = [{"owner": "harness", "kind": "party", "id": row["party_id"],
                  "version": "1", "displayName": row["display_name"]} for row in rows[:100]]
        next_cursor = {"matterId": scope["matterId"], "afterSeq": len(rows)} if len(rows) > 100 else None
        return {"items": items, "nextCursor": next_cursor, "sourceRevision": len(rows)}

    def contacts_check_conflicts(self, scope: dict, party_ids: list, search_matter_ids: list) -> dict:
        _matter_scope(scope)
        if scope["kind"] != "matter":
            raise UnitsError("scope_mismatch")
        check_id = f"conflict-{_digest({'partyIds': party_ids, 'matters': search_matter_ids})[:24]}"
        with self.store.transaction() as connection:
            existing = connection.execute(
                "SELECT matches_json, checked_matter_ids_json FROM conflict_checks WHERE check_id=?",
                (check_id,),
            ).fetchone()
            if existing is None:
                matches: list[str] = []
                for party_id in party_ids:
                    rows = connection.execute(
                        """
                        SELECT DISTINCT p.party_id, p.display_name FROM parties p
                        LEFT JOIN party_aliases a ON a.party_id=p.party_id
                        WHERE p.party_id=? OR p.normalized_name=(
                          SELECT normalized_name FROM parties WHERE party_id=?)
                        """,
                        (party_id, party_id),
                    ).fetchall()
                    matches.extend(
                        {"owner": "harness", "kind": "party", "id": row["party_id"],
                         "version": "1", "displayName": row["display_name"]}
                        for row in rows
                    )
                connection.execute(
                    "INSERT INTO conflict_checks(check_id, party_ids_json,"
                    " search_matter_ids_json, matches_json, checked_matter_ids_json, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (check_id, _canonical(party_ids).decode("utf-8"),
                     _canonical(search_matter_ids).decode("utf-8"),
                     _canonical(matches).decode("utf-8"),
                     _canonical(search_matter_ids).decode("utf-8"), _now()),
                )
            else:
                matches = json.loads(existing["matches_json"])
        return {
            "checkRef": {"owner": "harness", "kind": "conflict-check", "id": check_id,
                         "version": "1", "matterId": scope["matterId"]},
            "matchRefs": matches, "checkedMatterIds": search_matter_ids,
        }

    def contacts_decide_conflict(self, actor_id: str, scope: dict, key: dict,
                                 check_ref: dict, decision: dict) -> dict:
        _matter_scope(scope)
        _require_fields(decision, {"action", "reasonRef", "receiptRef"},
                        {"action", "reasonRef", "receiptRef"})
        command = {"op": "decide_conflict", "checkId": check_ref["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                "SELECT matches_json FROM conflict_checks WHERE check_id=?",
                (check_ref["id"],),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{check_ref['id']}")
            if connection.execute(
                "SELECT 1 FROM conflict_decisions WHERE check_id=?", (check_ref["id"],),
            ).fetchone() is not None:
                raise UnitsError("revision_conflict")
            connection.execute(
                "INSERT INTO conflict_decisions(check_id, decision_json, decision_ref, recorded_at)"
                " VALUES (?, ?, ?, ?)",
                (check_ref["id"], _canonical(decision).decode("utf-8"),
                 _ref_text(decision["receiptRef"]), _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": {"owner": "harness", "kind": "conflict-decision",
                            "id": f"confdec-{key['requestId'][:24]}", "version": "1",
                            "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="conflict_decision", audit={"checkId": check_ref["id"]},
        )

    # ------------------------------------------------------------------
    # W10/W11/W12
    # ------------------------------------------------------------------

    def apply_workflow(self, actor_id: str, scope: dict, key: dict,
                       template_record_ref: dict, stage_event_ref: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        application_hash = _digest({
            "template": _ref_text(template_record_ref), "stage": _ref_text(stage_event_ref),
        })
        application_id = f"wf-{application_hash[:24]}"
        command = {"op": "apply_workflow", "applicationId": application_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            existing = connection.execute(
                "SELECT task_plan_ref FROM workflow_applications WHERE application_id=?",
                (application_id,),
            ).fetchone()
            if existing is not None:
                plan_ref = json.loads(existing["task_plan_ref"])
            else:
                plan_id = f"wfplan-{application_hash[:24]}"
                connection.execute(
                    """
                    INSERT INTO proposed_tasks(matter_id, task_id, description, status,
                        source_node_id, created_at)
                    VALUES (?, ?, ?, 'proposed_task', 'workflow_application', ?)
                    ON CONFLICT(matter_id, task_id) DO NOTHING
                    """,
                    (matter_id, f"{plan_id}-stage-task",
                     f"工作流阶段任务（模板 {_ref_text(template_record_ref)}）", _now()),
                )
                plan_ref = {"owner": "harness", "kind": "task-plan", "id": plan_id,
                            "version": "1", "matterId": matter_id}
                connection.execute(
                    """
                    INSERT INTO workflow_applications(application_id, matter_id,
                        template_record_ref, stage_event_ref, task_plan_ref,
                        proposed_tasks_json, application_hash, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (application_id, matter_id,
                     _canonical(template_record_ref).decode("utf-8"),
                     _canonical(stage_event_ref).decode("utf-8"),
                     _canonical(plan_ref).decode("utf-8"),
                     _canonical({"tasks": [f"{plan_id}-stage-task"]}).decode("utf-8"),
                     application_hash, _now()),
                )
            receipt = self._receipt(connection, scope, [], [plan_ref])
            return {"taskPlanRef": plan_ref,
                    "proposedTaskRefs": [{"owner": "harness", "kind": "task",
                                          "id": f"{plan_ref['id']}-stage-task",
                                          "version": "1", "matterId": matter_id}],
                    "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="workflow_applied", audit={"applicationId": application_id},
        )

    def select_playbook(self, actor_id: str, scope: dict, key: dict, stance: str,
                        record_ref: dict, document_set_ref: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        if stance not in {"plaintiff", "defendant", "neutral", "criminal_defence"}:
            raise UnitsError(f"stance_invalid:{stance}")
        selection_id = f"playbook-{key['requestId'][:24]}"
        command = {"op": "select_playbook", "selectionId": selection_id, "stance": stance}

        def _apply(connection: sqlite3.Connection) -> dict:
            top = connection.execute(
                "SELECT MAX(revision) AS rev FROM playbook_selections WHERE matter_id=?"
                " AND superseded_at IS NULL",
                (matter_id,),
            ).fetchone()
            revision = int(top["rev"] or 0) + 1
            connection.execute(
                "UPDATE playbook_selections SET superseded_at=? WHERE matter_id=?"
                " AND superseded_at IS NULL",
                (_now(), matter_id),
            )
            connection.execute(
                """
                INSERT INTO playbook_selections(selection_id, matter_id, stance, record_ref,
                    document_set_ref, revision, created_at, superseded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (selection_id, matter_id, stance,
                 _canonical(record_ref).decode("utf-8"),
                 _canonical(document_set_ref).decode("utf-8"), revision, _now()),
            )
            required = self._required_document_types(connection, matter_id, stance)
            snapshot_id = f"docset-{key['requestId'][:24]}"
            connection.execute(
                """
                INSERT INTO document_set_snapshots(snapshot_id, matter_id, stance,
                    required_document_types_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_id) DO NOTHING
                """,
                (snapshot_id, matter_id, stance,
                 _canonical(required).decode("utf-8"), _now()),
            )
            receipt = self._receipt(connection, scope, [], [record_ref])
            return {"ref": {"owner": "harness", "kind": "playbook-selection",
                            "id": selection_id, "version": str(revision),
                            "matterId": matter_id},
                    "revision": revision, "changeSeq": receipt["changeSeq"],
                    "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="playbook_selected", audit={"stance": stance},
        )

    @staticmethod
    def _required_document_types(connection: sqlite3.Connection, matter_id: str,
                                 stance: str) -> list:
        """Required document types come from the stored document-set snapshot
        (U04 document-set-policy defaults recorded at selection time); unknown
        stays an empty list — never fabricated."""
        row = connection.execute(
            "SELECT required_document_types_json FROM document_set_snapshots"
            " WHERE matter_id=? AND stance=? ORDER BY created_at DESC LIMIT 1",
            (matter_id, stance),
        ).fetchone()
        if row is None:
            return []
        return list(json.loads(row["required_document_types_json"]))

    def read_playbook(self, scope: dict, selection_ref: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM playbook_selections WHERE selection_id=? AND matter_id=?",
                (selection_ref["id"], matter_id),
            ).fetchone()
        if row is None:
            raise UnitsError(f"ref_not_found:{selection_ref['id']}")
        record_ref = json.loads(row["record_ref"])
        with self.store.transaction() as connection:
            required = self._required_document_types(connection, matter_id, row["stance"])
        return {
            "contentRef": json.loads(row["record_ref"]),
            "requiredDocumentTypes": required,
            "selectionRevision": int(row["revision"]),
        }

    def record_deviation(self, actor_id: str, scope: dict, key: dict, observation_ref: dict) -> dict:
        deviation_id = f"dev-{key['requestId'][:24]}"
        command = {"op": "record_deviation", "deviationId": deviation_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO object_revisions(object_id, owner, kind, matter_id, revision,
                    state, ref_json, created_at, updated_at)
                VALUES (?, 'harness', 'deviation', ?, 1, 'active', ?, ?, ?)
                ON CONFLICT(object_id) DO NOTHING
                """,
                (deviation_id, scope["matterId"],
                 _canonical({"observationRef": _ref_text(observation_ref)}).decode("utf-8"),
                 _now(), _now()),
            )
            receipt = self._receipt(connection, scope, [_ref_text(observation_ref)], [])
            return {"ref": {"owner": "harness", "kind": "deviation", "id": deviation_id,
                            "version": "1", "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="deviation_recorded", audit={"deviationId": deviation_id},
        )

    def propose_improvement(self, actor_id: str, scope: dict, key: dict, based_on_refs: list,
                            target_kind: str, candidate_ref: dict) -> dict:
        if target_kind not in {"preference", "calibration", "legal_rule", "code"}:
            raise UnitsError(f"target_kind_invalid:{target_kind}")
        proposal_id = f"prop-{key['requestId'][:24]}"
        command = {"op": "propose_improvement", "proposalId": proposal_id,
                   "targetKind": target_kind}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO improvement_proposals(proposal_id, matter_id, proposal_json,
                    proposal_hash, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'proposed', ?, ?)
                ON CONFLICT(proposal_id) DO NOTHING
                """,
                (proposal_id, scope["matterId"],
                 _canonical({"targetKind": target_kind,
                             "candidateRef": _ref_text(candidate_ref),
                             "basedOn": [_ref_text(r) for r in based_on_refs]}).decode("utf-8"),
                 _digest({"candidateRef": candidate_ref}), _now(), _now()),
            )
            receipt = self._receipt(connection, scope, [_ref_text(candidate_ref)], [])
            return {"ref": {"owner": "harness", "kind": "improvement-proposal",
                            "id": proposal_id, "version": "1",
                            "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="improvement_proposed", audit={"proposalId": proposal_id},
        )

    def decide_improvement(self, actor_id: str, scope: dict, key: dict, proposal_ref: dict,
                           decision: dict) -> dict:
        command = {"op": "decide_improvement", "proposalId": proposal_ref["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                "SELECT status FROM improvement_proposals WHERE proposal_id=?",
                (proposal_ref["id"],),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{proposal_ref['id']}")
            if decision["action"] not in {"accept", "reject", "withdraw", "needs_review"}:
                raise UnitsError(f"decision_action_invalid:{decision['action']}")
            connection.execute(
                "UPDATE improvement_proposals SET status=?, updated_at=? WHERE proposal_id=?",
                ("decided_" + decision["action"], _now(), proposal_ref["id"]),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": proposal_ref, "revision": 1,
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="improvement_decided", audit={"proposalId": proposal_ref["id"]},
        )

    def activate_improvement(self, actor_id: str, scope: dict, key: dict,
                             proposal_ref: dict, decision_ref: dict) -> dict:
        command = {"op": "activate_improvement", "proposalId": proposal_ref["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                "SELECT status FROM improvement_proposals WHERE proposal_id=?",
                (proposal_ref["id"],),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{proposal_ref['id']}")
            if row["status"] != "decided_accept":
                raise UnitsError("approval_binding_mismatch")
            activation_id = f"act-{key['requestId'][:24]}"
            connection.execute(
                """
                INSERT INTO improvement_activations(activation_id, proposal_id,
                    decision_ref, activated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(activation_id) DO NOTHING
                """,
                (activation_id, proposal_ref["id"], _ref_text(decision_ref), _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": {"owner": "harness", "kind": "improvement-activation",
                            "id": activation_id, "version": "1",
                            "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="improvement_activated", audit={"proposalId": proposal_ref["id"]},
        )

    def rollback_improvement(self, actor_id: str, scope: dict, key: dict,
                             activation_ref: dict, reason_ref: dict) -> dict:
        command = {"op": "rollback_improvement", "activationId": activation_ref["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            updated = connection.execute(
                "UPDATE improvement_activations SET rolled_back_at=?, rollback_reason_ref=?"
                " WHERE activation_id=? AND rolled_back_at IS NULL",
                (_now(), _ref_text(reason_ref), activation_ref["id"]),
            )
            if updated.rowcount != 1:
                raise UnitsError(f"ref_not_found:{activation_ref['id']}")
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": activation_ref, "revision": 1,
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="improvement_rolled_back", audit={"activationId": activation_ref["id"]},
        )

    # ------------------------------------------------------------------
    # W13 contract review
    # ------------------------------------------------------------------

    def review_contract(self, actor_id: str, scope: dict, key: dict, material_ref: dict,
                        clause_set_ref: dict, rule_selection_ref: dict,
                        playbook_ref: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        review_id = f"review-{key['requestId'][:24]}"
        command = {"op": "review_contract", "reviewId": review_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO review_rounds(round_id, matter_id, purpose, material_refs_json,
                    state, created_at, updated_at)
                VALUES (?, ?, 'contract_review', ?, 'open', ?, ?)
                ON CONFLICT(round_id) DO NOTHING
                """,
                (review_id, matter_id,
                 _canonical([material_ref]).decode("utf-8"), _now(), _now()),
            )
            finding_refs: list[dict] = []
            clause_set: dict[str, Any] = {}
            try:
                clause_set = load_cas_json(
                    self.store, f"cas://{clause_set_ref.get('id', '')}",
                ) or {}
            except (KeyError, ValueError):  # noqa: BLE001 - clause set body is optional context
                clause_set = {}
            for index, finding in enumerate(clause_set.get("findings", [])):
                finding_id = f"{review_id}-f{index}"
                connection.execute(
                    """
                    INSERT INTO contract_findings(finding_id, review_id, finding_json,
                        state, created_at, updated_at)
                    VALUES (?, ?, ?, 'open', ?, ?)
                    ON CONFLICT(finding_id) DO NOTHING
                    """,
                    (finding_id, review_id, _canonical(finding).decode("utf-8"),
                     _now(), _now()),
                )
                finding_refs.append({"owner": "harness", "kind": "contract-finding",
                                     "id": finding_id, "version": "1", "matterId": matter_id})
            receipt = self._receipt(connection, scope, [_ref_text(material_ref)], finding_refs)
            return {"reviewRef": {"owner": "harness", "kind": "contract-review",
                                  "id": review_id, "version": "1", "matterId": matter_id},
                    "findingRefs": finding_refs, "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="contract_review_started", audit={"reviewId": review_id},
        )

    def apply_contract_revision(self, actor_id: str, scope: dict, key: dict,
                                review_ref: dict, finding_ids: list, decision_ref: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        command = {"op": "apply_contract_revision", "reviewId": review_ref["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            revision_map: dict[str, str] = {}
            for finding_id in finding_ids:
                updated = connection.execute(
                    "UPDATE contract_findings SET state='applied', updated_at=?"
                    " WHERE finding_id=? AND review_id=?",
                    (_now(), finding_id, review_ref["id"]),
                )
                if updated.rowcount != 1:
                    raise UnitsError(f"ref_not_found:{finding_id}")
                revision_map[finding_id] = "applied"
            map_body = _canonical({"reviewId": review_ref["id"], "revisions": revision_map})
            map_digest = hashlib.sha256(map_body).hexdigest()
            connection.execute(
                "INSERT OR REPLACE INTO cas_provenance(sha256, provenance, recorded_at)"
                " VALUES (?, 'CONTRACT_REVISION_MAP', ?)",
                (map_digest, _now()),
            )
            map_ref = {"owner": "harness", "kind": "revision-map", "id": map_digest,
                       "version": "1", "matterId": matter_id}
            receipt = self._receipt(connection, scope, [], [map_ref])
            return {"materialRef": {"owner": "harness", "kind": "material",
                                    "id": review_ref["id"], "version": "1",
                                    "matterId": matter_id},
                    "revisionMapRef": map_ref, "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="contract_revision_applied", audit={"reviewId": review_ref["id"]},
        )

    # ------------------------------------------------------------------
    # W15a-e communications / execution / archive / advisory / reports
    # ------------------------------------------------------------------

    def record_communication(self, actor_id: str, scope: dict, key: dict, channel: str,
                             occurred_at: str, summary_ref: dict, attachment_refs: list,
                             party_refs: list) -> dict:
        matter_id, _ = _matter_scope(scope)
        communication_id = f"comm-{key['requestId'][:24]}"
        command = {"op": "record_communication", "communicationId": communication_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO communications(communication_id, matter_id, channel, occurred_at,
                    summary_ref, attachment_refs_json, party_ids_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(communication_id) DO NOTHING
                """,
                (communication_id, matter_id, channel, occurred_at, _ref_text(summary_ref),
                 _canonical(attachment_refs).decode("utf-8"),
                 _canonical([ref.get("id") for ref in party_refs]).decode("utf-8"), _now()),
            )
            receipt = self._receipt(connection, scope, [], [summary_ref])
            return {"ref": {"owner": "harness", "kind": "communication",
                            "id": communication_id, "version": "1", "matterId": matter_id},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="communication_recorded", audit={"communicationId": communication_id},
        )

    def link_communication(self, actor_id: str, scope: dict, key: dict, communication_ref: dict,
                           event_refs: list, task_refs: list) -> dict:
        _matter_scope(scope)
        command = {"op": "link_communication", "communicationId": communication_ref["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            now = _now()
            if connection.execute(
                "SELECT 1 FROM communications WHERE communication_id=?",
                (communication_ref["id"],),
            ).fetchone() is None:
                raise UnitsError(f"ref_not_found:{communication_ref['id']}")
            link_ids = []
            for kind, refs in (("event", event_refs), ("task", task_refs)):
                for ref in refs:
                    link_id = f"clink-{hashlib.sha256((_ref_text(communication_ref) + _ref_text(ref) + kind).encode('utf-8')).hexdigest()[:24]}"
                    connection.execute(
                        """
                        INSERT INTO communication_links(link_id, communication_id,
                            target_kind, target_ref, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(link_id) DO NOTHING
                        """,
                        (link_id, communication_ref["id"], kind, _ref_text(ref), now),
                    )
                    link_ids.append(link_id)
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": communication_ref, "revision": 1,
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="communication_linked", audit={"communicationId": communication_ref["id"]},
        )

    def record_execution_item(self, actor_id: str, scope: dict, key: dict, item_type: str,
                              item_ref: dict, source_refs: list) -> dict:
        matter_id, _ = _matter_scope(scope)
        if item_type not in {"asset_lead", "investigation_order", "disposal", "court_event"}:
            raise UnitsError(f"item_type_invalid:{item_type}")
        item_id = f"exec-{key['requestId'][:24]}"
        command = {"op": "record_execution_item", "itemId": item_id, "itemType": item_type}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO execution_items(item_id, matter_id, item_type, item_ref,
                    source_refs_json, state, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'open', ?, ?)
                ON CONFLICT(item_id) DO NOTHING
                """,
                (item_id, matter_id, item_type, _ref_text(item_ref),
                 _canonical(source_refs).decode("utf-8"), _now(), _now()),
            )
            receipt = self._receipt(connection, scope, [_ref_text(item_ref)], [])
            return {"ref": {"owner": "harness", "kind": "execution-item", "id": item_id,
                            "version": "1", "matterId": matter_id},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="execution_item_recorded", audit={"itemId": item_id},
        )

    def transition_execution(self, actor_id: str, scope: dict, key: dict, event_ref: dict,
                             decision_ref: dict) -> dict:
        _matter_scope(scope)
        command = {"op": "transition_execution", "eventRef": _ref_text(event_ref)}

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                "SELECT item_id FROM execution_items WHERE item_ref=?",
                (_ref_text(event_ref),),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{_ref_text(event_ref)}")
            transition_id = f"exectx-{key['requestId'][:24]}"
            connection.execute(
                """
                INSERT INTO execution_transitions(transition_id, item_id, event_ref,
                    decision_ref, recorded_at) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(transition_id) DO NOTHING
                """,
                (transition_id, row["item_id"], _ref_text(event_ref),
                 _ref_text(decision_ref), _now()),
            )
            connection.execute(
                "UPDATE execution_items SET state='advanced', updated_at=? WHERE item_id=?",
                (_now(), row["item_id"]),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": {"owner": "harness", "kind": "execution-transition",
                            "id": transition_id, "version": "1",
                            "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="execution_transition", audit={"transitionId": f"exectx-{key['requestId'][:24]}"},
        )

    def prepare_archive(self, actor_id: str, scope: dict, key: dict, closed_event_ref: dict,
                        document_refs: list, retention_policy_ref: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        archive_id = f"arch-{key['requestId'][:24]}"
        command = {"op": "prepare_archive", "archiveId": archive_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            missing = [
                _ref_text(ref) for ref in document_refs
                if connection.execute(
                    "SELECT 1 FROM cas_provenance WHERE sha256=?",
                    (ref.get("id", ""),),
                ).fetchone() is None
            ]
            catalog_digest = _digest({"documents": document_refs})
            connection.execute(
                """
                INSERT INTO archive_versions(archive_id, matter_id, closed_event_ref,
                    catalog_ref, document_refs_json, missing_items_json, retention_policy_ref,
                    state, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'prepared', ?)
                ON CONFLICT(archive_id) DO NOTHING
                """,
                (archive_id, matter_id, _ref_text(closed_event_ref),
                 f"cas://{catalog_digest}",
                 _canonical(document_refs).decode("utf-8"),
                 _canonical(missing).decode("utf-8"),
                 _ref_text(retention_policy_ref), _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"archiveRef": {"owner": "harness", "kind": "archive", "id": archive_id,
                                   "version": "1", "matterId": matter_id},
                    "catalogRef": {"owner": "harness", "kind": "archive-catalog",
                                   "id": catalog_digest, "version": "1", "matterId": matter_id},
                    "missingItems": missing, "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="archive_prepared", audit={"archiveId": archive_id},
        )

    def commit_archive(self, actor_id: str, scope: dict, key: dict, archive_ref: dict,
                       decision_ref: dict) -> dict:
        _matter_scope(scope)
        command = {"op": "commit_archive", "archiveId": archive_ref["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            updated = connection.execute(
                "UPDATE archive_versions SET state='committed', committed_at=?"
                " WHERE archive_id=? AND state='prepared'",
                (_now(), archive_ref["id"]),
            )
            if updated.rowcount != 1:
                raise UnitsError(f"ref_not_found:{archive_ref['id']}")
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": archive_ref, "revision": 1,
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="archive_committed", audit={"archiveId": archive_ref["id"]},
        )

    def authorize_disposal(self, actor_id: str, scope: dict, key: dict, archive_ref: dict,
                           target_refs: list, policy_ref: dict, reason_ref: dict,
                           decision_ref: dict) -> dict:
        _matter_scope(scope)
        authorization_id = f"disp-{key['requestId'][:24]}"
        command = {"op": "authorize_disposal", "authorizationId": authorization_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                "SELECT state FROM archive_versions WHERE archive_id=?",
                (archive_ref["id"],),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{archive_ref['id']}")
            if row["state"] != "committed":
                raise UnitsError("scope_mismatch")
            connection.execute(
                """
                INSERT INTO disposal_authorizations(authorization_id, archive_id,
                    target_refs_json, policy_ref, reason_ref, decision_ref, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(authorization_id) DO NOTHING
                """,
                (authorization_id, archive_ref["id"],
                 _canonical(target_refs).decode("utf-8"), _ref_text(policy_ref),
                 _ref_text(reason_ref), _ref_text(decision_ref), _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"authorizationRef": {"owner": "harness", "kind": "disposal-authorization",
                                         "id": authorization_id, "version": "1",
                                         "matterId": scope["matterId"]},
                    "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="disposal_authorized", audit={"authorizationId": authorization_id},
        )

    def upsert_advisory_item(self, actor_id: str, scope: dict, key: dict, client_party_id: str,
                             contract_ref: dict, obligations_ref: dict,
                             renewal_terms_ref: dict) -> dict:
        item_id = f"adv-{key['requestId'][:24]}"
        command = {"op": "upsert_advisory_item", "itemId": item_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            existing = connection.execute(
                "SELECT 1 FROM advisory_items WHERE item_id=?", (item_id,),
            ).fetchone()
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO advisory_items(item_id, client_party_id, contract_ref,
                        obligations_ref, renewal_terms_ref, state, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 'open', ?, ?)
                    """,
                    (item_id, client_party_id, _ref_text(contract_ref),
                     _ref_text(obligations_ref), _ref_text(renewal_terms_ref), _now(), _now()),
                )
            else:
                connection.execute(
                    "UPDATE advisory_items SET updated_at=? WHERE item_id=?",
                    (_now(), item_id),
                )
            receipt = self._receipt(connection, scope, [], [contract_ref])
            return {"ref": {"owner": "harness", "kind": "advisory-item", "id": item_id,
                            "version": "1", "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="advisory_item_upserted", audit={"itemId": item_id},
        )

    def decide_law_change_impact(self, actor_id: str, scope: dict, key: dict, diff_ref: dict,
                                 item_ids: list, decision_ref: dict) -> dict:
        impact_id = f"impact-{_digest({'diff': _ref_text(diff_ref), 'items': item_ids})[:24]}"
        command = {"op": "decide_law_change_impact", "impactId": impact_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO law_change_impacts(impact_id, diff_ref, advisory_item_ids_json,
                    state, decision_ref, created_at, updated_at)
                VALUES (?, ?, ?, 'decided', ?, ?, ?)
                ON CONFLICT(impact_id) DO UPDATE SET
                    state='decided', decision_ref=excluded.decision_ref, updated_at=excluded.updated_at
                """,
                (impact_id, _ref_text(diff_ref),
                 _canonical(item_ids).decode("utf-8"), _ref_text(decision_ref), _now(), _now()),
            )
            receipt = self._receipt(connection, scope, [_ref_text(diff_ref)], [])
            return {"ref": {"owner": "harness", "kind": "law-change-impact",
                            "id": impact_id, "version": "1", "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="law_change_impact_decided", audit={"impactId": impact_id},
        )

    def build_portfolio_report(self, actor_id: str, scope: dict, key: dict, matter_ids: list,
                               from_at: str, to_at: str, as_of_revision: int,
                               report_type: str) -> dict:
        _matter_scope(scope)
        if report_type not in {"deadline_risk", "weekly", "billing", "advisory"}:
            raise UnitsError(f"report_type_invalid:{report_type}")
        snapshot_id = f"port-{key['requestId'][:24]}"
        command = {"op": "build_portfolio_report", "snapshotId": snapshot_id,
                   "reportType": report_type}

        def _apply(connection: sqlite3.Connection) -> dict:
            rows: dict[str, Any] = {}
            for matter_id in matter_ids:
                deadlines = connection.execute(
                    "SELECT COUNT(*) AS n FROM deadlines WHERE matter_id=? AND current=1",
                    (matter_id,),
                ).fetchone()["n"]
                time_rows = connection.execute(
                    "SELECT COALESCE(SUM(duration_seconds),0) AS s FROM time_entries"
                    " WHERE matter_id=? AND started_at BETWEEN ? AND ?",
                    (matter_id, from_at, to_at),
                ).fetchone()["s"]
                bills = connection.execute(
                    "SELECT COUNT(*) AS n FROM bill_versions WHERE matter_id=?",
                    (matter_id,),
                ).fetchone()["n"]
                rows[matter_id] = {"activeDeadlines": deadlines,
                                   "secondsInRange": int(time_rows), "bills": bills}
            report_body = _canonical({"reportType": report_type, "rows": rows,
                                      "from": from_at, "to": to_at,
                                      "asOfRevision": as_of_revision})
            report_digest = hashlib.sha256(report_body).hexdigest()
            connection.execute(
                "INSERT OR REPLACE INTO cas_provenance(sha256, provenance, recorded_at)"
                " VALUES (?, 'PORTFOLIO_REPORT', ?)",
                (report_digest, _now()),
            )
            connection.execute(
                """
                INSERT INTO portfolio_snapshots(snapshot_id, report_type, matter_ids_json,
                    from_at, to_at, as_of_revision, report_ref, coverage_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_id) DO NOTHING
                """,
                (snapshot_id, report_type, _canonical(matter_ids).decode("utf-8"),
                 from_at, to_at, as_of_revision, f"cas://{report_digest}",
                 _canonical({"asOfRevision": as_of_revision}).decode("utf-8"), _now()),
            )
            report_ref = {"owner": "harness", "kind": "portfolio-report",
                          "id": report_digest, "version": "1", "matterId": scope["matterId"]}
            receipt = self._receipt(connection, scope, [], [report_ref])
            return {"reportRef": report_ref,
                    "snapshotRef": {"owner": "harness", "kind": "portfolio-snapshot",
                                    "id": snapshot_id, "version": "1",
                                    "matterId": scope["matterId"]},
                    "coverage": {"selectedMaterialIds": matter_ids,
                                 "declaredPageCount": None,
                                 "availablePageCount": 0, "parsedPageCount": 0,
                                 "readPageIndexes": [], "missingDeclaredPages": [],
                                 "unreadPageIndexes": [],
                                 "completeness": "complete",
                                 "scopeDescription": f"matters:{len(matter_ids)}"},
                    "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="portfolio_report_built", audit={"snapshotId": snapshot_id},
        )

    def export_portfolio_report(self, scope: dict, report_ref: dict, report_format: str) -> dict:
        _matter_scope(scope)
        if report_format not in {"md", "html", "csv", "docx"}:
            raise UnitsError(f"format_invalid:{report_format}")
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT report_ref, report_type FROM portfolio_snapshots WHERE snapshot_id=?",
                (report_ref["id"],),
            ).fetchone()
        if row is None:
            raise UnitsError(f"ref_not_found:{report_ref['id']}")
        return {"artifactRef": {"owner": "harness", "kind": "report-export",
                                "id": row["report_ref"].removeprefix("cas://"),
                                "version": "1", "matterId": scope["matterId"]}}

    # ------------------------------------------------------------------
    # W15f time / billing
    # ------------------------------------------------------------------

    def record_time(self, actor_id: str, scope: dict, key: dict, entry: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        _require_fields(
            entry,
            {"id", "revision", "matterId", "startedAt", "endedAt", "durationSeconds",
             "activityKind", "sourceRef", "allocations", "unattributedSeconds",
             "travelSeconds", "billable"},
            {"id", "revision", "matterId", "startedAt", "endedAt", "durationSeconds",
             "activityKind", "sourceRef", "allocations", "unattributedSeconds",
             "travelSeconds", "billable"},
        )
        if entry["matterId"] != matter_id:
            raise UnitsError("scope_mismatch")
        allocated = sum(int(a["seconds"]) for a in entry["allocations"])
        if allocated + int(entry["unattributedSeconds"]) != int(entry["durationSeconds"]):
            raise UnitsError("overlap_merge_required")
        command = {"op": "record_time", "entryId": entry["id"], "revision": entry["revision"]}
        ref = {"owner": "harness", "kind": "time-entry", "id": entry["id"],
               "version": str(entry["revision"]), "matterId": matter_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            try:
                connection.execute(
                    """
                    INSERT INTO time_entries(entry_id, matter_id, revision, started_at,
                        ended_at, duration_seconds, activity_kind, source_ref,
                        unattributed_seconds, travel_seconds, billable, entry_json,
                        record_hash, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (entry["id"], matter_id, entry["revision"], entry["startedAt"],
                     entry["endedAt"], int(entry["durationSeconds"]), entry["activityKind"],
                     _ref_text(entry["sourceRef"]), int(entry["unattributedSeconds"]),
                     int(entry["travelSeconds"]), 1 if entry["billable"] else 0,
                     _canonical(entry).decode("utf-8"), _digest(entry), _now(), _now()),
                )
            except sqlite3.IntegrityError as error:
                raise UnitsError("revision_conflict") from error
            for allocation in entry["allocations"]:
                connection.execute(
                    "INSERT INTO time_allocations(entry_id, issue_id, issue_revision, seconds)"
                    " VALUES (?, ?, ?, ?)",
                    (entry["id"], allocation["issueId"],
                     int(allocation["issueRevision"]), int(allocation["seconds"])),
                )
            receipt = self._receipt(connection, scope, [], [ref])
            return {"ref": ref, "revision": int(entry["revision"]),
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="time_recorded", audit={"entryId": entry["id"]},
        )

    def attribute_time(self, actor_id: str, scope: dict, key: dict, time_entry_ref: dict,
                       allocations: list) -> dict:
        matter_id, _ = _matter_scope(scope)
        command = {"op": "attribute_time", "entryId": time_entry_ref["id"]}
        ref = dict(time_entry_ref)

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                "SELECT * FROM time_entries WHERE entry_id=? AND matter_id=?",
                (time_entry_ref["id"], matter_id),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{time_entry_ref['id']}")
            allocated = sum(int(a["seconds"]) for a in allocations)
            if allocated + int(row["unattributed_seconds"]) != int(row["duration_seconds"]):
                raise UnitsError("allocation_total_mismatch")
            connection.execute(
                "DELETE FROM time_allocations WHERE entry_id=?", (time_entry_ref["id"],),
            )
            for allocation in allocations:
                connection.execute(
                    "INSERT INTO time_allocations(entry_id, issue_id, issue_revision, seconds)"
                    " VALUES (?, ?, ?, ?)",
                    (time_entry_ref["id"], allocation["issueId"],
                     int(allocation["issueRevision"]), int(allocation["seconds"])),
                )
            entry = json.loads(row["entry_json"])
            entry["allocations"] = allocations
            new_revision = int(row["revision"]) + 1
            connection.execute(
                "UPDATE time_entries SET revision=?, entry_json=?, updated_at=? WHERE entry_id=?",
                (new_revision, _canonical(entry).decode("utf-8"), _now(), time_entry_ref["id"]),
            )
            ref = {**time_entry_ref, "version": str(new_revision)}
            receipt = self._receipt(connection, scope, [], [ref])
            return {"ref": ref, "revision": new_revision,
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="time_attributed", audit={"entryId": time_entry_ref["id"]},
        )

    def freeze_calibration_dataset(self, actor_id: str, scope: dict, key: dict,
                                   time_entry_refs: list, feature_refs: list,
                                   feature_definition_version: str) -> dict:
        dataset_id = f"cal-{key['requestId'][:24]}"
        command = {"op": "freeze_calibration_dataset", "datasetId": dataset_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            for ref in time_entry_refs:
                if connection.execute(
                    "SELECT 1 FROM time_entries WHERE entry_id=?", (ref["id"],),
                ).fetchone() is None:
                    raise UnitsError(f"ref_not_found:{ref['id']}")
            connection.execute(
                """
                INSERT INTO calibration_datasets(dataset_id, time_entry_refs_json,
                    feature_refs_json, feature_definition_version, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(dataset_id) DO NOTHING
                """,
                (dataset_id, _canonical(time_entry_refs).decode("utf-8"),
                 _canonical(feature_refs).decode("utf-8"),
                 feature_definition_version, _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"datasetRef": {"owner": "harness", "kind": "calibration-dataset",
                                   "id": dataset_id, "version": "1",
                                   "matterId": scope["matterId"]},
                    "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="calibration_dataset_frozen", audit={"datasetId": dataset_id},
        )

    def activate_calibration(self, actor_id: str, scope: dict, key: dict,
                             calibration_ref: dict, decision_ref: dict) -> dict:
        command = {"op": "activate_calibration", "calibrationId": calibration_ref["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                "SELECT calibration_json FROM calibration_adoptions WHERE calibration_id=?",
                (calibration_ref["id"],),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{calibration_ref['id']}")
            if connection.execute(
                "SELECT 1 FROM calibration_adoptions WHERE calibration_id=? AND active=1"
                " AND decision_ref=?", (calibration_ref["id"], _ref_text(decision_ref)),
            ).fetchone() is not None:
                receipt = self._receipt(connection, scope, [], [])
                return {"ref": calibration_ref, "revision": 1,
                        "changeSeq": receipt["changeSeq"], "receipt": receipt}
            raise UnitsError("approval_binding_mismatch")

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="calibration_activated", audit={"calibrationId": calibration_ref["id"]},
        )

    def save_calibration(self, actor_id: str, scope: dict, key: dict,
                         calibration_snapshot: dict) -> dict:
        """Persist a JC-produced CalibrationSnapshot; activation stays a separate
        human/authorized decision (activate_calibration)."""
        calibration_id = calibration_snapshot["ref"]["id"]
        command = {"op": "save_calibration", "calibrationId": calibration_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO calibration_adoptions(calibration_id, dataset_id,
                    calibration_json, decision_ref, active, activated_at)
                VALUES (?, ?, ?, ?, 0, ?)
                ON CONFLICT(calibration_id) DO NOTHING
                """,
                (calibration_id, calibration_snapshot["datasetRef"]["id"],
                 _canonical(calibration_snapshot).decode("utf-8"),
                 f"pending:{_digest(calibration_snapshot)[:16]}", _now()),
            )
            receipt = self._receipt(connection, scope, [], [calibration_snapshot["ref"]])
            return {"ref": calibration_snapshot["ref"], "revision": 1,
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="calibration_saved", audit={"calibrationId": calibration_id},
        )

    def save_quote(self, actor_id: str, scope: dict, key: dict, quote: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        model_version = quote.get("input", {}).get("modelVersion")
        if model_version not in self.KNOWN_MODEL_VERSIONS:
            raise UnitsError(f"model_version_unknown:{model_version}")
        quote_id = f"quote-{key['requestId'][:24]}"
        command = {"op": "save_quote", "quoteId": quote_id, "modelVersion": model_version}

        def _apply(connection: sqlite3.Connection) -> dict:
            connection.execute(
                """
                INSERT INTO quote_versions(quote_id, matter_id, model_version, quote_json,
                    record_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(quote_id) DO NOTHING
                """,
                (quote_id, matter_id, model_version, _canonical(quote).decode("utf-8"),
                 _digest(quote), _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": {"owner": "harness", "kind": "quote", "id": quote_id,
                            "version": "1", "matterId": matter_id},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="quote_saved", audit={"quoteId": quote_id},
        )

    def issue_bill(self, actor_id: str, scope: dict, key: dict, bill: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        _require_fields(
            bill,
            {"id", "revision", "version", "basis", "feePolicySnapshotRef", "totalMinor",
             "currency", "decisionRef"},
            {"id", "revision", "version", "quoteRef", "timeSnapshotRef", "basis",
             "feePolicySnapshotRef", "totalMinor", "currency", "decisionRef",
             "supersedesBillVersion", "adjustmentReason"},
        )
        if not isinstance(bill["totalMinor"], int):
            raise UnitsError("amount_not_minor_units")
        command = {"op": "issue_bill", "billId": bill["id"], "version": bill["version"]}
        ref = {"owner": "harness", "kind": "bill", "id": bill["id"],
               "version": bill["version"], "matterId": matter_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            try:
                connection.execute(
                    """
                    INSERT INTO bill_versions(bill_id, version, matter_id, bill_json,
                        record_hash, decision_ref, supersedes_version, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (bill["id"], bill["version"], matter_id, _canonical(bill).decode("utf-8"),
                     _digest(bill), _ref_text(bill["decisionRef"]),
                     bill.get("supersedesBillVersion"), _now()),
                )
            except sqlite3.IntegrityError as error:
                raise UnitsError("revision_conflict") from error
            receipt = self._receipt(connection, scope, [], [ref])
            return {"ref": ref, "revision": int(bill["revision"]),
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="bill_issued", audit={"billId": bill["id"]},
        )

    def record_payment(self, actor_id: str, scope: dict, key: dict, payment: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        _require_fields(
            payment,
            {"id", "revision", "billId", "billVersion", "paidMinor", "occurredAt", "sourceRef"},
            {"id", "revision", "billId", "billVersion", "paidMinor", "occurredAt", "sourceRef"},
        )
        command = {"op": "record_payment", "paymentId": payment["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            bill = connection.execute(
                "SELECT bill_json FROM bill_versions WHERE bill_id=? AND version=?",
                (payment["billId"], payment["billVersion"]),
            ).fetchone()
            if bill is None:
                raise UnitsError("ref_version_unavailable")
            try:
                connection.execute(
                    """
                    INSERT INTO payments(payment_id, bill_id, bill_version, paid_minor,
                        occurred_at, source_ref, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (payment["id"], payment["billId"], payment["billVersion"],
                     int(payment["paidMinor"]), payment["occurredAt"],
                     _ref_text(payment["sourceRef"]), _now()),
                )
            except sqlite3.IntegrityError as error:
                raise UnitsError("revision_conflict") from error
            paid = connection.execute(
                "SELECT COALESCE(SUM(paid_minor),0) AS p FROM payments WHERE bill_id=?",
                (payment["billId"],),
            ).fetchone()["p"]
            total = json.loads(bill["bill_json"])["totalMinor"]
            receipt = self._receipt(connection, scope, [], [])
            return {"paymentRef": {"owner": "harness", "kind": "payment",
                                   "id": payment["id"], "version": "1",
                                   "matterId": matter_id},
                    "balanceMinor": int(total) - int(paid), "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="payment_recorded", audit={"paymentId": payment["id"]},
        )

    # ------------------------------------------------------------------
    # machine decisions (00 §8.5 frozen signature)
    # ------------------------------------------------------------------

    def record_machine_decision(self, actor_id: str, scope: dict, key: dict, *,
                                decision_scope: str, candidate_refs: list, sources: list,
                                decision: str, applicable_conditions: str, rationale: str,
                                actor: dict) -> dict:
        _matter_scope(scope)
        if actor.get("kind") != "machine" or not actor.get("id"):
            raise UnitsError("actor_not_machine")
        if decision not in {"accept", "reject", "withdraw", "conditional"}:
            raise UnitsError(f"decision_invalid:{decision}")
        decision_id = f"mdec-{key['requestId'][:24]}"
        command = {"op": "record_machine_decision", "decisionId": decision_id,
                   "decisionScope": decision_scope}

        def _apply(connection: sqlite3.Connection) -> dict:
            receipt_body = {
                "schema_version": "1.0", "decisionId": decision_id,
                "actor": actor, "decision": decision,
                "candidates": [_ref_text(ref) for ref in candidate_refs],
                "sources": sources, "recordedAt": _now(),
            }
            receipt_digest = _digest(receipt_body)
            connection.execute(
                "INSERT OR REPLACE INTO cas_provenance(sha256, provenance, recorded_at)"
                " VALUES (?, 'MACHINE_DECISION_RECEIPT', ?)",
                (receipt_digest, _now()),
            )
            connection.execute(
                """
                INSERT INTO machine_decisions(decision_id, decision_scope, candidate_refs_json,
                    sources_json, decision, applicable_conditions, rationale, actor_json,
                    rule_version, receipt_ref, command_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(decision_id) DO NOTHING
                """,
                (decision_id, decision_scope,
                 _canonical(candidate_refs).decode("utf-8"),
                 _canonical(sources).decode("utf-8"), decision, applicable_conditions,
                 rationale, _canonical(actor).decode("utf-8"),
                 scope.get("ruleVersion"), f"cas://{receipt_digest}",
                 _canonical(command).decode("utf-8"), _now()),
            )
            saved_ref = {"owner": "harness", "kind": "machine-decision",
                         "id": decision_id, "version": "1", "matterId": scope["matterId"]}
            receipt_ref = {"owner": "harness", "kind": "machine-decision-receipt",
                           "id": receipt_digest, "version": "1", "matterId": scope["matterId"]}
            machine_receipt = self._receipt(connection, scope, [], [receipt_ref])
            return {"savedRef": saved_ref, "receiptRef": receipt_ref,
                    "receipt": machine_receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="machine_decision_recorded",
            audit={"decisionId": decision_id, "decisionScope": decision_scope,
                   "decision": decision, "actorKind": "machine"},
        )

    # ------------------------------------------------------------------
    # W15f work events + forecasts (V4 group 14)
    # ------------------------------------------------------------------

    def record_work_event(self, actor_id: str, scope: dict, key: dict, event: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        _require_fields(
            event,
            {"eventId", "revision", "actorKind", "actorId", "matterId", "confirmed", "effort"},
            {"eventId", "revision", "actorKind", "actorId", "matterId", "taskId", "phase",
             "start", "end", "confirmed", "effort"},
        )
        if event["matterId"] != matter_id:
            raise UnitsError("scope_mismatch")
        if event["actorKind"] not in {"human", "ai"}:
            raise UnitsError(f"actor_kind_invalid:{event['actorKind']}")
        effort = event["effort"]
        _require_fields(effort, {"seconds"}, {"seconds", "energy"})
        if int(effort["seconds"]) < 0:
            raise UnitsError("effort_negative")
        if event["actorKind"] == "ai" and not event.get("taskId"):
            raise UnitsError("ai_event_requires_task")
        start = event.get("start")
        end = event.get("end")
        command = {"op": "record_work_event", "eventId": event["eventId"],
                   "revision": int(event["revision"])}

        def _apply(connection: sqlite3.Connection) -> dict:
            existing = connection.execute(
                "SELECT * FROM work_events WHERE event_id=?", (event["eventId"],),
            ).fetchone()
            if existing is not None:
                if existing["record_hash"] != _digest(event):
                    raise UnitsError("revision_conflict")
                receipt = self._receipt(connection, scope, [], [])
                ref = {"owner": "harness", "kind": "work-event",
                       "id": event["eventId"], "version": str(existing["revision"]),
                       "matterId": matter_id}
                return {"ref": ref, "revision": int(existing["revision"]),
                        "changeSeq": receipt["changeSeq"], "receipt": receipt, "merged": False}
            merged_into = None
            merged = False
            if event["actorKind"] == "human" and start and end:
                overlap = connection.execute(
                    """
                    SELECT event_id, start_at, end_at, effort_seconds FROM work_events
                    WHERE actor_kind='human' AND actor_id=? AND matter_id=?
                      AND merged_into IS NULL AND start_at < ? AND end_at > ?
                    """,
                    (event["actorId"], matter_id, end, start),
                ).fetchone()
                if overlap is not None:
                    merged_into = overlap["event_id"]
                    merged = True
            try:
                connection.execute(
                    """
                    INSERT INTO work_events(event_id, matter_id, revision, actor_kind,
                        actor_id, task_id, phase, start_at, end_at, confirmed,
                        effort_seconds, effort_energy, event_json, record_hash,
                        merged_into, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (event["eventId"], matter_id, int(event["revision"]),
                     event["actorKind"], event["actorId"], event.get("taskId"),
                     event.get("phase"), start, end, 1 if event["confirmed"] else 0,
                     int(effort["seconds"]),
                     _canonical(effort.get("energy")).decode("utf-8")
                     if effort.get("energy") is not None else None,
                     _canonical(event).decode("utf-8"), _digest(event),
                     merged_into, _now(), _now()),
                )
            except sqlite3.IntegrityError as error:
                raise UnitsError("revision_conflict") from error
            if merged:
                connection.execute(
                    "UPDATE work_events SET effort_seconds = effort_seconds + ?, updated_at=?"
                    " WHERE event_id=?",
                    (int(effort["seconds"]), _now(), merged_into),
                )
            receipt = self._receipt(connection, scope, [], [])
            ref = {"owner": "harness", "kind": "work-event", "id": event["eventId"],
                   "version": str(event["revision"]), "matterId": matter_id}
            return {"ref": ref, "revision": int(event["revision"]),
                    "changeSeq": receipt["changeSeq"], "receipt": receipt, "merged": merged}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="work_event_recorded",
            audit={"eventId": event["eventId"], "actorKind": event["actorKind"]},
        )

    def complete_forecast(self, actor_id: str, scope: dict, key: dict, forecast_id: str,
                          actual_seconds: int, note: Any = None) -> dict:
        _matter_scope(scope)
        command = {"op": "complete_forecast", "forecastId": forecast_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                "SELECT status FROM forecasts WHERE forecast_id=?", (forecast_id,),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{forecast_id}")
            if row["status"] == "completed":
                raise UnitsError("revision_conflict")
            updated = connection.execute(
                "UPDATE forecasts SET status='completed', actual_seconds=?, updated_at=?"
                " WHERE forecast_id=? AND status='open'",
                (int(actual_seconds), _now(), forecast_id),
            )
            if updated.rowcount != 1:
                raise UnitsError("revision_conflict")
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": {"owner": "harness", "kind": "forecast", "id": forecast_id,
                            "version": "1", "matterId": scope["matterId"]},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="forecast_completed", audit={"forecastId": forecast_id},
        )

    def refit_forecast(self, actor_id: str, scope: dict, key: dict, matter_id: str,
                       model_version: str, *, pricing_port: Callable | None = None) -> dict:
        _matter_scope(scope)
        if model_version not in self.KNOWN_MODEL_VERSIONS:
            raise UnitsError(f"model_version_unknown:{model_version}")
        command = {"op": "refit_forecast", "matterId": matter_id,
                   "modelVersion": model_version}

        def _apply(connection: sqlite3.Connection) -> dict:
            dataset = connection.execute(
                """
                SELECT COUNT(*) AS n, COALESCE(SUM(effort_seconds),0) AS s FROM work_events
                WHERE matter_id=? AND actor_kind='human' AND confirmed=1
                """,
                (matter_id,),
            ).fetchone()
            forecast_id = f"fcst-{key['requestId'][:24]}"
            if dataset["n"] < 5:
                connection.execute(
                    """
                    INSERT INTO forecasts(forecast_id, matter_id, model_version, status,
                        actual_seconds, forecast_json, created_at, updated_at)
                    VALUES (?, ?, ?, 'insufficient_data', NULL, ?, ?, ?)
                    ON CONFLICT(forecast_id) DO NOTHING
                    """,
                    (forecast_id, matter_id, model_version,
                     _canonical({"samples": dataset["n"]}).decode("utf-8"), _now(), _now()),
                )
                return {"forecastRef": {"owner": "harness", "kind": "forecast",
                                        "id": forecast_id, "version": "1", "matterId": matter_id},
                        "status": "insufficient_data"}
            if pricing_port is None:
                raise UnitsError("provider_unavailable")
            estimate = pricing_port(matter_id=matter_id, samples=int(dataset["n"]),
                                    seconds=int(dataset["s"]), model_version=model_version)
            connection.execute(
                """
                INSERT INTO forecasts(forecast_id, matter_id, model_version, status,
                    actual_seconds, forecast_json, created_at, updated_at)
                VALUES (?, ?, ?, 'refit', NULL, ?, ?, ?)
                ON CONFLICT(forecast_id) DO NOTHING
                """,
                (forecast_id, matter_id, model_version,
                 _canonical(estimate).decode("utf-8"), _now(), _now()),
            )
            return {"forecastRef": {"owner": "harness", "kind": "forecast",
                                    "id": forecast_id, "version": "1", "matterId": matter_id},
                    "status": "refit"}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="forecast_refit", audit={"matterId": matter_id,
                                                "modelVersion": model_version},
        )

    # ------------------------------------------------------------------
    # W06/step 12 method adoption: a search hit is not an adoption
    # ------------------------------------------------------------------

    def record_method_adoption(self, actor_id: str, scope: dict, key: dict, *,
                               method_ref: dict, purpose: str, output_ref: dict,
                               run_id: str | None = None,
                               node_id: str | None = None) -> dict:
        """Bind a manual.* method to THIS use and output; the persisted
        binding is what makes the method change the runtime step."""
        matter_id, _ = _matter_scope(scope)
        adoption_id = f"adopt-{key['requestId'][:24]}"
        command: dict[str, Any] = {"op": "record_method_adoption",
                                   "adoptionId": adoption_id, "purpose": purpose}

        def _apply(connection: sqlite3.Connection) -> dict[str, Any]:
            connection.execute(
                """
                INSERT INTO method_adoption_records(adoption_id, matter_id, run_id,
                    node_id, method_ref, purpose, output_ref, adopted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(adoption_id) DO NOTHING
                """,
                (adoption_id, matter_id, run_id, node_id,
                 _ref_text(method_ref), purpose, _ref_text(output_ref), _now()),
            )
            receipt = self._receipt(connection, scope, [method_ref], [output_ref])
            return {"ref": {"owner": "harness", "kind": "method-adoption",
                            "id": adoption_id, "version": "1", "matterId": matter_id},
                    "revision": 1, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="method_adopted",
            audit={"adoptionId": adoption_id, "methodRef": _ref_text(method_ref),
                   "purpose": purpose},
        )

    # ------------------------------------------------------------------
    # W05 propose + IFC-1 ingestion (§0b.3) + reads
    # ------------------------------------------------------------------

    def propose_materials(self, actor_id: str, scope: dict, key: dict,
                          bundle_ref: dict, manifest_ref: dict) -> dict:
        """W05 propose step.

        owner=harness refs resolve against local material_candidates (created
        by register_sanitized_bundle). Foreign-owner refs (e.g.
        owner=anonymizer) resolve through the composition-injected external
        ref resolver port (M2 F-C): the resolved Material DTOs are persisted
        here as candidates with their 05-side coverage facts intact, so the
        admission chain starts from the real handoff, never from "handoff
        passed"."""
        matter_id, _ = _matter_scope(scope)
        bundle_owner = bundle_ref.get("owner") if isinstance(bundle_ref, dict) else None
        manifest_owner = manifest_ref.get("owner") if isinstance(manifest_ref, dict) else None
        command = {"op": "propose_materials",
                   "manifestId": manifest_ref.get("id") if isinstance(manifest_ref, dict) else None,
                   "bundleOwner": bundle_owner}

        if bundle_owner not in (None, "harness") or manifest_owner not in (None, "harness"):
            # Resolve OUTSIDE the write transaction: the resolver may cross to
            # the owner repo through the bridge; holding BEGIN IMMEDIATE
            # during remote IO would stall every other writer.
            if self._external_ref_resolver is None:
                raise UnitsError("ref_store_unavailable")
            resolved = self._external_ref_resolver({
                "bundleRef": bundle_ref, "manifestRef": manifest_ref,
            })
            materials = resolved.get("materials")
            if not isinstance(materials, list) or not materials:
                raise UnitsError("ref_resolution_empty")

            def _apply_external(connection: sqlite3.Connection) -> dict:
                persisted: list[dict[str, Any]] = []
                now = _now()
                for material in materials:
                    if not isinstance(material, dict) or not material.get("id"):
                        raise UnitsError("ref_resolution_material_invalid")
                    if material.get("matterId") not in (None, matter_id):
                        material = {**material, "matterId": matter_id}
                        if isinstance(material.get("ref"), dict):
                            material["ref"] = {**material["ref"], "matterId": matter_id}
                    payload = _canonical(material).decode("utf-8")
                    record_hash = _digest(material)
                    connection.execute(
                        """
                        INSERT INTO material_candidates(
                          material_id, matter_id, revision, material_json, record_hash,
                          admission, source_manifest_ref, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, 'candidate', ?, ?, ?)
                        ON CONFLICT(matter_id, material_id, revision) DO NOTHING
                        """,
                        (material["id"], matter_id,
                         int(material.get("revision") or 1), payload, record_hash,
                         manifest_ref.get("id") if isinstance(manifest_ref, dict) else None,
                         now, now),
                    )
                    persisted.append(material)
                receipt = self._receipt(connection, scope, [_ref_text(bundle_ref)], [])
                return {"materials": persisted, "receipt": receipt}

            return self._run(
                actor_id=actor_id, scope=scope, key=key, command=command,
                apply=_apply_external, event_kind="materials_proposed_external",
                audit={"manifestId": manifest_ref.get("id"),
                       "bundleOwner": bundle_owner},
            )

        def _apply(connection: sqlite3.Connection) -> dict:
            rows = connection.execute(
                "SELECT material_json FROM material_candidates WHERE matter_id=?"
                " ORDER BY material_id, revision DESC",
                (matter_id,),
            ).fetchall()
            seen: set[str] = set()
            materials = []
            for row in rows:
                material = json.loads(row["material_json"])
                if material["id"] in seen:
                    continue
                seen.add(material["id"])
                materials.append(material)
            receipt = self._receipt(connection, scope, [], [])
            return {"materials": materials, "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="materials_proposed", audit={"manifestId": manifest_ref.get("id")},
        )

    def record_deadline_result(self, actor_id: str, scope: dict, key: dict, *,
                               deadline: dict, derived_tasks: list, reminders: list) -> dict:
        """IFC-1 atomic ingestion: deadline + derived tasks + reminders + audit in
        ONE transaction. A late older result never overwrites a newer one;
        manual dates (manual_override) are preserved."""
        matter_id, _ = _matter_scope(scope)
        _require_fields(deadline, {"id", "revision", "eventId", "eventRevision"},
                        {"id", "revision", "eventId", "eventRevision", "dueDate", "dueAt",
                         "dateOrigin", "rule", "calendar", "calculationSteps",
                         "obligations", "parentDeadlineId", "manualOverrideRef",
                         "adjustmentEventRefs", "calculationReceiptRef"})
        command = {"op": "record_deadline_result", "deadlineId": deadline["id"],
                   "deadlineRevision": int(deadline["revision"])}
        ref = {"owner": "harness", "kind": "deadline", "id": deadline["id"],
               "version": str(deadline["revision"]), "matterId": matter_id}

        def _apply(connection: sqlite3.Connection) -> dict:
            current = connection.execute(
                """
                SELECT revision, event_revision, manual_override FROM deadlines
                WHERE matter_id=? AND deadline_id=? AND current=1
                """,
                (matter_id, deadline["id"]),
            ).fetchone()
            if current is not None:
                if int(deadline["eventRevision"]) < int(current["event_revision"]):
                    receipt = self._receipt(connection, scope, [], [])
                    return {"ref": ref, "revision": int(current["revision"]),
                            "accepted": False, "reason": "late_result_not_overwriting",
                            "changeSeq": receipt["changeSeq"], "receipt": receipt}
                if current["manual_override"]:
                    receipt = self._receipt(connection, scope, [], [])
                    return {"ref": ref, "revision": int(current["revision"]),
                            "accepted": False, "reason": "manual_date_preserved",
                            "changeSeq": receipt["changeSeq"], "receipt": receipt}
                connection.execute(
                    "UPDATE deadlines SET current=0 WHERE matter_id=? AND deadline_id=?"
                    " AND current=1",
                    (matter_id, deadline["id"]),
                )
            origin = deadline.get("dateOrigin", "calculated")
            if origin not in {"calculated", "court_specified", "manual"}:
                raise UnitsError(f"date_origin_invalid:{origin}")
            connection.execute(
                """
                INSERT INTO deadlines(deadline_id, matter_id, revision, event_id,
                    event_revision, deadline_json, record_hash, current, manual_override,
                    recorded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (deadline["id"], matter_id, int(deadline["revision"]),
                 deadline["eventId"], int(deadline["eventRevision"]),
                 _canonical(deadline).decode("utf-8"), _digest(deadline),
                 1 if origin == "manual" else 0, _now()),
            )
            for task in derived_tasks:
                _require_fields(task, {"id", "revision", "deadlineId", "deadlineRevision",
                                       "eventId", "eventRevision", "state"},
                                {"id", "revision", "deadlineId", "deadlineRevision",
                                 "eventId", "eventRevision", "state", "dueDate"})
                if task["state"] not in {"proposed", "accepted", "running", "done", "cancelled"}:
                    raise UnitsError(f"task_state_invalid:{task['state']}")
                connection.execute(
                    """
                    INSERT INTO derived_tasks(task_id, matter_id, revision, deadline_id,
                        deadline_revision, event_id, event_revision, state, due_date,
                        task_json, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(matter_id, task_id, revision) DO NOTHING
                    """,
                    (task["id"], matter_id, int(task["revision"]), task["deadlineId"],
                     int(task["deadlineRevision"]), task["eventId"], int(task["eventRevision"]),
                     task["state"], task.get("dueDate"),
                     _canonical(task).decode("utf-8"), _now()),
                )
            for reminder in reminders:
                _require_fields(reminder, {"id", "revision", "taskId", "taskRevision",
                                           "scheduledAt", "channel", "state"},
                                {"id", "revision", "taskId", "taskRevision",
                                 "scheduledAt", "channel", "state", "sentReceiptRef"})
                if reminder["channel"] not in {"desktop", "email", "im"}:
                    raise UnitsError(f"channel_invalid:{reminder['channel']}")
                if reminder["state"] not in {"pending", "sent", "cancelled", "delivery_unknown"}:
                    raise UnitsError(f"reminder_state_invalid:{reminder['state']}")
                connection.execute(
                    """
                    INSERT INTO reminders(reminder_id, matter_id, revision, task_id,
                        task_revision, scheduled_at, channel, state, reminder_json, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(matter_id, reminder_id, revision) DO NOTHING
                    """,
                    (reminder["id"], matter_id, int(reminder["revision"]),
                     reminder["taskId"], int(reminder["taskRevision"]),
                     reminder["scheduledAt"], reminder["channel"], reminder["state"],
                     _canonical(reminder).decode("utf-8"), _now()),
                )
            receipt = self._receipt(connection, scope, [], [ref])
            return {"ref": ref, "revision": int(deadline["revision"]), "accepted": True,
                    "reason": None, "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="deadline_result_recorded",
            audit={"deadlineRef": ref, "tasks": len(derived_tasks),
                   "reminders": len(reminders)},
        )

    def calendar_list(self, scope: dict, from_at: str, to_at: str, after_seq: int) -> dict:
        matter_id, _ = _matter_scope(scope)
        with self.store.transaction() as connection:
            rows = connection.execute(
                """
                SELECT deadline_json FROM deadlines
                WHERE matter_id=? AND current=1 AND json_extract(deadline_json,'$.dueAt')
                      BETWEEN ? AND ?
                ORDER BY recorded_at LIMIT 200
                """,
                (matter_id, from_at, to_at),
            ).fetchall()
            top = connection.execute(
                "SELECT COALESCE(MAX(seq),0) AS seq FROM change_events WHERE matter_id=?",
                (matter_id,),
            ).fetchone()
        items = [json.loads(row["deadline_json"]) for row in rows]
        return {"items": items, "nextSeq": int(top["seq"])}

    def tasks_list(self, scope: dict, cursor: dict | None) -> dict:
        matter_id, _ = _matter_scope(scope)
        if cursor is not None:
            if not isinstance(cursor, dict) or cursor.get("matterId") != matter_id:
                raise UnitsError("cursor_expired")
            offset = int(cursor.get("offset", 0))
        else:
            offset = 0
        with self.store.transaction() as connection:
            derived = connection.execute(
                """
                SELECT task_json FROM derived_tasks WHERE matter_id=?
                ORDER BY recorded_at LIMIT 101 OFFSET ?
                """,
                (matter_id, offset),
            ).fetchall()
        items = [json.loads(row["task_json"]) for row in derived[:100]]
        next_cursor = {"matterId": matter_id, "offset": offset + 100} if len(derived) > 100 else None
        return {"items": items, "nextCursor": next_cursor, "sourceRevision": offset + len(items)}

    def tasks_decide(self, actor_id: str, scope: dict, key: dict, task_ref: dict,
                     decision: dict) -> dict:
        matter_id, _ = _matter_scope(scope)
        _require_fields(decision, {"action", "reasonRef", "receiptRef"},
                        {"action", "reasonRef", "receiptRef"})
        state_map = {"accept": "accepted", "reject": "cancelled",
                     "withdraw": "cancelled", "needs_review": "proposed"}
        if decision["action"] not in state_map:
            raise UnitsError(f"decision_action_invalid:{decision['action']}")
        target_state = state_map[decision["action"]]
        command = {"op": "tasks_decide", "taskId": task_ref["id"]}

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                """
                SELECT revision FROM derived_tasks
                WHERE matter_id=? AND task_id=? ORDER BY revision DESC LIMIT 1
                """,
                (matter_id, task_ref["id"]),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{task_ref['id']}")
            new_revision = int(row["revision"]) + 1
            task = {"id": task_ref["id"], "revision": new_revision, "state": target_state}
            connection.execute(
                """
                INSERT INTO derived_tasks(task_id, matter_id, revision, deadline_id,
                    deadline_revision, event_id, event_revision, state, due_date,
                    task_json, recorded_at)
                SELECT task_id, matter_id, ?, deadline_id, deadline_revision, event_id,
                       event_revision, ?, ?, due_date, ?
                FROM derived_tasks WHERE matter_id=? AND task_id=? AND revision=?
                """,
                (new_revision, target_state, _canonical(task).decode("utf-8"),
                 _canonical(task).decode("utf-8"), _now(), matter_id, task_ref["id"],
                 int(row["revision"])),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"ref": {**task_ref, "version": str(new_revision)},
                    "revision": new_revision,
                    "changeSeq": receipt["changeSeq"], "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="task_decided", audit={"taskId": task_ref["id"],
                                              "state": target_state},
        )

    def events_poll(self, scope: dict, after_seq: int, limit: int) -> dict:
        matter_id, _ = _matter_scope(scope)
        with self.store.transaction() as connection:
            rows = connection.execute(
                "SELECT seq, kind, ref_json FROM change_events WHERE matter_id=? AND seq > ?"
                " ORDER BY seq LIMIT ?",
                (matter_id, int(after_seq), max(1, min(int(limit), 500))),
            ).fetchall()
            top = connection.execute(
                "SELECT COALESCE(MAX(seq),0) AS seq FROM change_events WHERE matter_id=?",
                (matter_id,),
            ).fetchone()
        changes = [
            {"seq": int(row["seq"]), "kind": row["kind"],
             "ref": json.loads(row["ref_json"]) if row["ref_json"] and row["ref_json"] != "null" else None}
            for row in rows
        ]
        return {"changes": changes, "nextSeq": int(top["seq"]),
                "snapshotRequired": False}

    # ------------------------------------------------------------------
    # W25 audit reads (audit.read / audit.verify / audit.export)
    # ------------------------------------------------------------------

    def audit_read(self, scope: dict, after_seq: int, limit: int) -> dict:
        matter_id, _ = _matter_scope(scope)
        stream = f"matter:{matter_id}"
        with self.store.transaction() as connection:
            rows = connection.execute(
                "SELECT entry_hash FROM audit_entries WHERE stream_id=? AND seq > ?"
                " ORDER BY seq LIMIT ?",
                (stream, int(after_seq), max(1, min(int(limit), 500))),
            ).fetchall()
        items = [{"owner": "harness", "kind": "audit-entry", "id": row["entry_hash"],
                  "version": "1", "matterId": matter_id} for row in rows]
        return {"items": items, "nextCursor": None,
                "sourceRevision": int(after_seq) + len(items)}

    def audit_verify(self, scope: dict, expected_head_ref: Any) -> dict:
        matter_id, _ = _matter_scope(scope)
        stream = f"matter:{matter_id}"
        expected_head = None
        if isinstance(expected_head_ref, dict):
            expected_head = expected_head_ref.get("id")
        with self.store.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_entries WHERE stream_id=? ORDER BY seq", (stream,),
            ).fetchall()
        try:
            head = verify_rows(rows, expected_head)
            return {"valid": True, "firstBrokenSeq": None,
                    "headRef": {"owner": "harness", "kind": "audit-head", "id": head,
                                "version": "1", "matterId": matter_id},
                    "checkedRange": {"first": 1, "last": len(rows)}}
        except ValueError as error:
            message = str(error)
            broken = None
            tail = message.rsplit(":", 1)[-1]
            if tail.isdigit():
                broken = int(tail)
            return {"valid": False, "firstBrokenSeq": broken,
                    "headRef": {"owner": "harness", "kind": "audit-head", "id": message,
                                "version": "1", "matterId": matter_id},
                    "checkedRange": {"first": 1, "last": len(rows)}}

    def audit_export(self, scope: dict, through_seq: int, target_dir: Any = None) -> dict:
        matter_id, _ = _matter_scope(scope)
        stream = f"matter:{matter_id}"
        if target_dir is None:
            target_dir = self.store.state_root / "audit"
        target = Path(target_dir) / f"{stream.replace(':', '-')}.md"
        with self.store.transaction() as connection:
            through, head = export_mirror(connection, stream, target)
        return {"markdownRef": {"owner": "harness", "kind": "audit-mirror",
                                "id": str(target), "version": "1", "matterId": matter_id},
                "headRef": {"owner": "harness", "kind": "audit-head", "id": head,
                            "version": "1", "matterId": matter_id}}

    # ------------------------------------------------------------------
    # W14 template registry (templates.register) + settings migration
    # ------------------------------------------------------------------

    def register_template(self, actor_id: str, scope: dict, key: dict, template_ref: dict,
                          template_type: str, field_schema_ref: dict,
                          structural_contract_ref: dict) -> dict:
        _matter_scope(scope)
        if template_type not in {"docxtpl", "legacy-content-control"}:
            raise UnitsError(f"template_type_invalid:{template_type}")
        template_id = f"tpl-{_digest({'template': _ref_text(template_ref)})[:24]}"
        command = {"op": "register_template", "templateId": template_id,
                   "templateType": template_type}

        def _apply(connection: sqlite3.Connection) -> dict:
            top = connection.execute(
                "SELECT MAX(revision) AS rev FROM template_versions WHERE template_id=?",
                (template_id,),
            ).fetchone()
            revision = int(top["rev"] or 0) + 1
            connection.execute(
                "UPDATE template_versions SET active=0 WHERE template_id=?", (template_id,),
            )
            connection.execute(
                """
                INSERT INTO template_versions(template_id, document_type, template_type,
                    template_ref, field_schema_ref, structural_contract_ref, revision,
                    active, registered_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (template_id, template_ref.get("kind", "document"), template_type,
                 _ref_text(template_ref), _ref_text(field_schema_ref),
                 _ref_text(structural_contract_ref), revision, _now()),
            )
            receipt = self._receipt(connection, scope, [], [template_ref])
            return {"ref": {"owner": "harness", "kind": "template-version",
                            "id": template_id, "version": str(revision),
                            "matterId": scope["matterId"]},
                    "revision": revision, "changeSeq": receipt["changeSeq"],
                    "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="template_registered", audit={"templateId": template_id},
        )

    def settings_migrate(self, actor_id: str, scope: dict, key: dict,
                         from_version: str) -> dict:
        """Migrate persisted working-state settings to the current schema version."""
        _matter_scope(scope)
        command = {"op": "settings_migrate", "fromVersion": from_version}

        def _apply(connection: sqlite3.Connection) -> dict:
            rows = connection.execute("SELECT key, value_json FROM settings").fetchall()
            for row in rows:
                connection.execute(
                    "UPDATE settings SET settings_version=?, updated_at=? WHERE key=?",
                    (CURRENT_SETTINGS_VERSION, _now(), row["key"]),
                )
            receipt_digest = _digest({"from": from_version, "rows": len(rows)})
            connection.execute(
                "INSERT OR REPLACE INTO cas_provenance(sha256, provenance, recorded_at)"
                " VALUES (?, 'SETTINGS_MIGRATION_RECEIPT', ?)",
                (receipt_digest, _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"settingsVersion": CURRENT_SETTINGS_VERSION,
                    "migrationReceiptRef": {"owner": "harness",
                                            "kind": "settings-migration-receipt",
                                            "id": receipt_digest, "version": "1",
                                            "matterId": scope["matterId"]},
                    "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="settings_migrated", audit={"fromVersion": from_version},
        )

    # ------------------------------------------------------------------
    # reads / C13-aware render / chronology
    # ------------------------------------------------------------------

    def export_chronology(self, scope: dict, fact_refs: list, output_format: str) -> dict:
        matter_id, _ = _matter_scope(scope)
        if output_format not in {"json", "md", "docx"}:
            raise UnitsError(f"format_invalid:{output_format}")
        wanted = {ref["id"] for ref in fact_refs}
        with self.store.transaction() as connection:
            rows = connection.execute(
                "SELECT fact_json FROM case_facts WHERE matter_id=? ORDER BY revision",
                (matter_id,),
            ).fetchall()
        facts = []
        for row in rows:
            fact = json.loads(row["fact_json"])
            if fact["id"] in wanted:
                facts.append(fact)
        body = _canonical({"facts": facts, "format": output_format})
        digest = hashlib.sha256(body).hexdigest()
        with self.store.transaction() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO cas_provenance(sha256, provenance, recorded_at)"
                " VALUES (?, 'CHRONOLOGY_EXPORT', ?)",
                (digest, _now()),
            )
        coverage = {
            "selectedMaterialIds": sorted({
                loc["materialRef"]["id"] for fact in facts
                for loc in fact.get("sourceLocations", [])
            }),
            "declaredPageCount": None, "availablePageCount": 0, "parsedPageCount": 0,
            "readPageIndexes": [], "missingDeclaredPages": [], "unreadPageIndexes": [],
            "completeness": "unknown" if not facts else "partial",
            "scopeDescription": f"facts:{len(facts)}",
        }
        return {"artifactRef": {"owner": "harness", "kind": "chronology",
                                "id": digest, "version": "1", "matterId": matter_id},
                "coverage": coverage}

    def list_dispatches(self, run_id: str, *, matter_id: str,
                        after_dispatch_id: str | None = None, limit: int = 100) -> dict:
        return _list_dispatches_impl(self.store, run_id, matter_id=matter_id,
                                     after_dispatch_id=after_dispatch_id, limit=limit)

    def save_answers(self, actor_id: str, scope: dict, key: dict, questionnaire_ref: dict,
                     answers_ref: dict) -> dict:
        _matter_scope(scope)
        command = {"op": "save_answers", "questionnaireId": questionnaire_ref.get("id")}

        def _apply(connection: sqlite3.Connection) -> dict:
            schema = load_cas_json(self.store, f"cas://{questionnaire_ref.get('id')}")
            answers = load_cas_json(self.store, f"cas://{answers_ref.get('id')}")
            if not isinstance(schema, dict) or not isinstance(answers, dict):
                raise UnitsError("schema_invalid")
            required = set(schema.get("required", []))
            missing = sorted(required - set(answers))
            fills = _canonical({"answers": answers, "questionnaire": questionnaire_ref.get("id")})
            # the fillsRef is a real cas:// reference — the bytes must land in
            # the CAS here, or every downstream render reads a dangling ref.
            digest = str(self.store.cas.put_bytes(fills)["sha256"])
            connection.execute(
                "INSERT OR REPLACE INTO cas_provenance(sha256, provenance, recorded_at)"
                " VALUES (?, 'TEMPLATE_FILLS', ?)",
                (digest, _now()),
            )
            receipt = self._receipt(connection, scope, [], [])
            return {"fillsRef": {"owner": "harness", "kind": "fills", "id": digest,
                                 "version": "1", "matterId": scope["matterId"]},
                    "missingFields": missing, "receipt": receipt}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="template_answers_saved",
            audit={"questionnaireId": questionnaire_ref.get("id")},
        )

    def render_template(self, actor_id: str, scope: dict, key: dict, document_type: str,
                        document_mode: str, template_ref: dict, field_schema_ref: dict,
                        fills_ref: dict, qc_receipt_refs: list, output_name: str) -> dict:
        """Real render: fills from CAS → python-docx DOCX → CAS staging artifact,
        recorded as a DocumentPreparation. C13: formal/redline documents whose
        citations lack a frozen label are rejected (citation_label_missing)."""
        matter_id, _ = _matter_scope(scope)
        if document_mode not in {"draft", "redline", "formal"}:
            raise UnitsError(f"document_mode_invalid:{document_mode}")
        command = {"op": "render_template", "documentType": document_type,
                   "outputName": output_name, "documentMode": document_mode}

        def _apply(connection: sqlite3.Connection) -> dict:
            row = connection.execute(
                """
                SELECT * FROM template_versions WHERE template_id=? ORDER BY revision DESC
                """,
                (template_ref.get("id"),),
            ).fetchone()
            if row is None:
                raise UnitsError(f"ref_not_found:{template_ref.get('id')}")
            fills = load_cas_json(self.store, f"cas://{fills_ref.get('id')}")
            if not isinstance(fills, dict):
                raise UnitsError("schema_invalid")
            answers = fills.get("answers", fills)
            citations = answers.get("citations", [])
            if document_mode in {"formal", "redline"}:
                for citation in citations:
                    label = citation.get("citationLabel")
                    if label not in C13_LABELS or label == "invalidated":
                        raise UnitsError("citation_label_missing")
            from docx import Document

            document = Document()
            document.add_heading(str(answers.get("title") or output_name), level=1)
            for paragraph in answers.get("paragraphs", []):
                document.add_paragraph(str(paragraph))
            for citation in citations:
                label = citation.get("citationLabel", "unverified_draft")
                if document_mode == "draft" and label not in C13_LABELS:
                    label = "unverified_draft"
                document.add_paragraph(
                    f"[{label}] {citation.get('text', '')} {citation.get('locator', '')}".strip(),
                    style="Intense Quote" if label == "verified" else None,
                )
            import io

            buffer = io.BytesIO()
            document.save(buffer)
            payload = buffer.getvalue()
            digest = self.store.cas.put_bytes(payload)["sha256"]
            staging_ref = {"owner": "harness", "kind": "staging-document",
                           "id": digest, "version": "1", "matterId": matter_id}
            preparation_id = f"prep-{key['requestId'][:24]}"
            preparation = {
                "id": preparation_id, "revision": 1,
                "ref": {"owner": "harness", "kind": "document-preparation",
                        "id": preparation_id, "version": "1", "matterId": matter_id},
                "runId": scope.get("runId") or "", "bindings": {
                    "materialRefs": [], "ruleSelectionRef": None, "calendarRef": None,
                    "templateRef": template_ref, "fieldSchemaRef": field_schema_ref,
                    "fillsRef": fills_ref, "manualRefs": [],
                },
                "documentMode": document_mode,
                "stagingRef": staging_ref,
                "outputDigest": digest,
                "qcReceiptRefs": qc_receipt_refs,
                "state": "prepared",
            }
            connection.execute(
                """
                INSERT INTO object_revisions(object_id, owner, kind, matter_id, revision,
                    state, ref_json, created_at, updated_at)
                VALUES (?, 'harness', 'document-preparation', ?, 1, 'active', ?, ?, ?)
                ON CONFLICT(object_id) DO UPDATE SET
                    ref_json=excluded.ref_json, updated_at=excluded.updated_at
                """,
                (preparation_id, matter_id,
                 _canonical(preparation).decode("utf-8"), _now(), _now()),
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO object_dependencies(
                  dependent_owner, dependent_id, dependent_version,
                  source_owner, source_id, source_version, relation, recorded_at)
                VALUES ('harness', ?, '1', 'harness', ?, ?, 'rendered_from', ?)
                """,
                (preparation_id, template_ref.get("id"), str(template_ref.get("version", "1")),
                 _now()),
            )
            receipt = self._receipt(connection, scope, [], [staging_ref])
            return {**preparation, "receipt": receipt,
                    "changeSeq": receipt["changeSeq"]}

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="template_rendered", audit={"documentType": document_type},
        )

    # ------------------------------------------------------------------
    # B05 law-check snapshot ledger (02 card §02-4)
    # ------------------------------------------------------------------

    def save_law_check_snapshot(self, actor_id: str, scope: dict, key: dict,
                                snapshot: dict) -> dict:
        """Append one immutable law-check snapshot to the case ledger.

        Idempotency belongs to the CommandKey: the same request id with the
        same snapshot content replays the stored result (same Ref, no second
        row), and the same request id with different content is refused rather
        than silently re-described. ``expectedRevision`` guards the append when
        the caller supplies it; a write only ever adds a higher revision, so
        every old snapshot stays readable.
        """
        matter_id, _ = _matter_scope(scope)
        expected_revision = _command_key(key)[2]
        _require_ref_list(key["inputRefs"], "input_refs", matter_id, required=False)
        validated = _validate_law_check_snapshot(snapshot, matter_id)
        body = _canonical(validated)
        snapshot_sha256 = hashlib.sha256(body).hexdigest()
        snapshot_id = _law_check_snapshot_id(matter_id)
        command = {"op": "save_law_check_snapshot", "snapshotId": snapshot_id,
                   "snapshotSha256": snapshot_sha256}

        def _apply(connection: sqlite3.Connection) -> dict:
            head = connection.execute(
                "SELECT MAX(revision) AS revision FROM law_check_snapshots"
                " WHERE matter_id=? AND snapshot_id=?",
                (matter_id, snapshot_id),
            ).fetchone()
            current = int(head["revision"]) if head["revision"] is not None else 0
            if expected_revision is not None and expected_revision != current:
                raise UnitsError(
                    f"revision_conflict:expected={expected_revision},current={current}"
                )
            revision = current + 1
            supersedes = validated["supersedesSnapshotRef"]
            if supersedes is not None:
                previous = connection.execute(
                    "SELECT 1 FROM law_check_snapshots WHERE matter_id=? AND snapshot_id=?"
                    " AND revision=?",
                    (matter_id, supersedes["id"], int(supersedes["version"])),
                ).fetchone()
                if previous is None:
                    raise UnitsError(f"ref_not_found:{supersedes['id']}")
            ref = {"owner": "harness", "kind": LAW_CHECK_SNAPSHOT_KIND, "id": snapshot_id,
                   "version": str(revision), "matterId": matter_id, "digest": None}
            now = _now()
            connection.execute(
                "INSERT INTO law_check_snapshots(matter_id,snapshot_id,revision,"
                "snapshot_sha256,snapshot_json,created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (matter_id, snapshot_id, revision, snapshot_sha256,
                 body.decode("utf-8"), now),
            )
            connection.execute(
                """
                INSERT INTO object_revisions(object_id, owner, kind, matter_id, revision,
                    state, ref_json, created_at, updated_at)
                VALUES (?, 'harness', ?, ?, ?, 'active', ?, ?, ?)
                ON CONFLICT(object_id) DO UPDATE SET
                    revision=excluded.revision, ref_json=excluded.ref_json, updated_at=excluded.updated_at
                """,
                (snapshot_id, LAW_CHECK_SNAPSHOT_KIND, matter_id, revision,
                 _canonical(ref).decode("utf-8"), now, now),
            )
            return {
                "snapshotRef": ref,
                "revision": revision,
                "receiptRef": {"owner": "harness", "kind": "receipt",
                               "id": f"{matter_id}-receipt", "version": str(revision),
                               "matterId": matter_id, "digest": None},
            }

        return self._run(
            actor_id=actor_id, scope=scope, key=key, command=command, apply=_apply,
            event_kind="law_check_snapshot_saved",
            audit={"snapshotId": snapshot_id, "snapshotSha256": snapshot_sha256},
        )

    def read_law_check_snapshot(self, scope: dict, snapshot_ref: dict | None) -> dict:
        """Read the newest snapshot, or one historical revision by its Ref.

        ``freshness`` reports only what this ledger can prove — never a guess
        from dates: ``stale`` once a newer snapshot supersedes it or a tracked
        case-owned source has moved on or left the active state; ``unknown``
        when a case-owned source has no ledger record to check against;
        ``current`` only for the chain head with every checkable source intact.
        """
        matter_id, _ = _matter_scope(scope)
        snapshot_id = _law_check_snapshot_id(matter_id)
        revision = None
        if snapshot_ref is not None:
            _require_ref(snapshot_ref, "snapshotRef", matter_id)
            if snapshot_ref["owner"] != "harness":
                raise UnitsError("law_check_ref_owner_invalid")
            if snapshot_ref["kind"] != LAW_CHECK_SNAPSHOT_KIND:
                raise UnitsError("law_check_ref_kind_invalid")
            snapshot_id = snapshot_ref["id"]
            revision = int(snapshot_ref["version"])
        with self.store.transaction() as connection:
            if revision is None:
                row = connection.execute(
                    "SELECT * FROM law_check_snapshots WHERE matter_id=? AND snapshot_id=?"
                    " ORDER BY revision DESC LIMIT 1",
                    (matter_id, snapshot_id),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM law_check_snapshots WHERE matter_id=? AND snapshot_id=?"
                    " AND revision=?",
                    (matter_id, snapshot_id, revision),
                ).fetchone()
            if row is None:
                raise UnitsError(f"law_check_snapshot_not_found:{snapshot_id}")
            snapshot = json.loads(row["snapshot_json"])
            if _digest(snapshot) != row["snapshot_sha256"]:
                raise UnitsError(f"law_check_snapshot_digest_drift:{row['snapshot_id']}")
            # The freshness walk reads the stored structure, so a row that no
            # longer satisfies the contract is reported, never KeyError'd.
            try:
                _validate_law_check_snapshot(snapshot, matter_id)
            except UnitsError as error:
                raise UnitsError(f"law_check_snapshot_row_invalid:{error}") from error
            head = connection.execute(
                "SELECT MAX(revision) AS revision FROM law_check_snapshots"
                " WHERE matter_id=? AND snapshot_id=?",
                (matter_id, row["snapshot_id"]),
            ).fetchone()
            return {
                "snapshotRef": {"owner": "harness", "kind": LAW_CHECK_SNAPSHOT_KIND,
                                "id": row["snapshot_id"], "version": str(row["revision"]),
                                "matterId": matter_id, "digest": None},
                "snapshot": snapshot,
                "freshness": _law_check_freshness(
                    connection, snapshot, matter_id,
                    revision=int(row["revision"]), head_revision=int(head["revision"]),
                ),
            }


def _law_check_snapshot_id(matter_id: str) -> str:
    return f"{matter_id}-snapshot"


def _law_check_freshness(connection: sqlite3.Connection, snapshot: dict[str, Any],
                         matter_id: str, *, revision: int,
                         head_revision: int) -> str:
    if revision < head_revision:
        return "stale"
    unverifiable = False
    for ref in _snapshot_refs(snapshot):
        if ref["owner"] != "harness":
            # Foreign-owned sources (codices rule versions and the like) are
            # authority the case ledger does not maintain: no in-ledger change
            # evidence, so they neither confirm nor deny currency.
            continue
        source = _CASE_VERSIONED_SOURCES.get(ref["kind"])
        if source is None:
            unverifiable = True
            continue
        table, id_column = source
        top = connection.execute(
            f"SELECT MAX(revision) AS revision FROM {table}"
            f" WHERE matter_id=? AND {id_column}=?",
            (matter_id, ref["id"]),
        ).fetchone()
        if top["revision"] is None:
            unverifiable = True
            continue
        if int(top["revision"]) > int(ref["version"]):
            return "stale"
        # Withdrawal marks the ledger row non-active. That row is keyed by id
        # alone, so a foreign claim is ignored and only an in-case non-active
        # state reports stale: the residual risk is a false "stale", never a
        # false "current".
        lifecycle = connection.execute(
            "SELECT state, matter_id FROM object_revisions WHERE object_id=?",
            (ref["id"],),
        ).fetchone()
        if (lifecycle is not None and lifecycle["matter_id"] == matter_id
                and lifecycle["state"] != "active"):
            return "stale"
    return "unknown" if unverifiable else "current"


CURRENT_SETTINGS_VERSION = "settings/1"

# C13 citation labels (frozen four levels; label vocabulary describes the
# verified scope only — unknown never prints as valid).
C13_LABELS = frozenset({"unverified_draft", "candidate", "verified", "invalidated"})

# UI-only dispatch fields per §3.1.7 — never lease/ticket internals.
_DISPATCH_UI_FIELDS = (
    "dispatch_id", "run_id", "node_id", "role_id", "state",
    "created_at", "updated_at", "expires_at",
)


def _list_dispatches_impl(store: Any, run_id: str, *, matter_id: str,
                          after_dispatch_id: str | None = None,
                          limit: int = 100) -> dict:
    """§3.1.7 public dispatch query: verify run belongs to the matter, stable
    ordering, UI fields only. Stored queries are parameter-bound."""
    with store.transaction() as connection:
        run = connection.execute(
            "SELECT matter_id FROM runs WHERE run_id=?", (run_id,),
        ).fetchone()
        if run is None:
            raise UnitsError(f"ref_not_found:{run_id}")
        if run["matter_id"] != matter_id:
            raise UnitsError("scope_mismatch")
        if after_dispatch_id is not None:
            anchor = connection.execute(
                "SELECT created_at, dispatch_id FROM host_dispatches WHERE dispatch_id=?",
                (after_dispatch_id,),
            ).fetchone()
            if anchor is None:
                raise UnitsError(f"ref_not_found:{after_dispatch_id}")
            rows = connection.execute(
                f"""
                SELECT {', '.join(_DISPATCH_UI_FIELDS)} FROM host_dispatches
                WHERE run_id=? AND (created_at > ?
                   OR (created_at = ? AND dispatch_id > ?))
                ORDER BY created_at, dispatch_id LIMIT ?
                """,
                (run_id, anchor["created_at"], anchor["created_at"],
                 after_dispatch_id, max(1, min(int(limit), 500))),
            ).fetchall()
        else:
            rows = connection.execute(
                f"""
                SELECT {', '.join(_DISPATCH_UI_FIELDS)} FROM host_dispatches
                WHERE run_id=? ORDER BY created_at, dispatch_id LIMIT ?
                """,
                (run_id, max(1, min(int(limit), 500))),
            ).fetchall()
    items = [dict(row) for row in rows]
    next_cursor = rows[-1]["dispatch_id"] if len(items) >= int(limit) else None
    return {"items": items, "nextCursor": next_cursor,
            "sourceRevision": len(items)}
