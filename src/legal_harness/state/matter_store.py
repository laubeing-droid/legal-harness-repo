"""SQLite WAL MatterStore and transactional NodeResult intake."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

from .cas_store import CASStore
from ..business.inputs import BusinessInputError, validate_payload_structure
from ..contracts.contract_validation import validate_contract_payload, validate_node_result
from ..contracts.generated_contracts import ROLE_CONTRACT_HASHES
from ..delivery.projection import DeliveryProjection
from ..integrations.lmm import lmm_main_chain
from ..orchestration.graph_compiler import CompiledGraph, GraphCompiler
from ..orchestration.reuse import ReuseBasis
from ..runtime.protocol import canonical_hash as _hash, canonical_json as _canonical, parse_utc


SCHEMA_VERSION = 12
# Additive v9→v10 migration: the business-root tables only. Existing v9 state
# (matters, CAS, personal adoptions) is preserved in place; legacy roots below
# 9 stay rejected with the documented reset path.
# Additive v10→v11 migration (JusBench full-construction §3.2.2): object/dependency/
# receipt/change-event machinery, IFC-1/2/3 object tables, W05—W15f business
# objects, W25 audit chain, W15f work events and machine decisions. Existing v10
# state is preserved in place; each step only creates new tables and indexes.
# Additive v11→v12 migration (02 card §02-4 B05): the append-only law-check
# snapshot ledger only; existing v11 rows untouched.
SCHEMA_MIGRATIONS: dict[int, str] = {
    10: """\
CREATE TABLE IF NOT EXISTS business_input_snapshots (
    snapshot_ref TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    snapshot_sha256 TEXT NOT NULL UNIQUE,
    business_task_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    basis_event TEXT NOT NULL CHECK(basis_event IN ('USER','RUN_TO_COMPLETE')),
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS business_task_selection (
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    business_task_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    snapshot_ref TEXT NOT NULL REFERENCES business_input_snapshots(snapshot_ref),
    run_id TEXT,
    established_by TEXT NOT NULL CHECK(established_by IN ('USER','RUN_TO_COMPLETE')),
    created_at TEXT NOT NULL,
    superseded_at TEXT,
    PRIMARY KEY(matter_id,business_task_id,revision)
) STRICT;
CREATE INDEX IF NOT EXISTS idx_business_selection_current
    ON business_task_selection(matter_id,business_task_id,superseded_at);
CREATE TABLE IF NOT EXISTS business_run_links (
    link_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    business_task_id TEXT NOT NULL,
    selection_ref TEXT NOT NULL,
    selection_revision INTEGER NOT NULL,
    jc_run_ref TEXT,
    checker_profile TEXT,
    result_sha256 TEXT,
    harness_contract_version TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(run_id,business_task_id)
) STRICT;
CREATE TABLE IF NOT EXISTS business_delivery_checks (
    check_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    business_task_id TEXT NOT NULL,
    selection_ref TEXT NOT NULL,
    selection_revision INTEGER NOT NULL,
    jc_run_ref TEXT NOT NULL,
    artifact_bindings_json TEXT NOT NULL,
    verification_ref TEXT,
    status TEXT NOT NULL CHECK(status IN ('PENDING','VERIFIED','STALE','REJECTED','COMPLETED')),
    reasons_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
""",
    # v10→v11: JusBench 全量施工 §3.2.2 增量。只建新表/索引，不动既有行；
    # IF NOT EXISTS 保证中断迁移幂等重跑一致。
    11: """\
CREATE TABLE IF NOT EXISTS object_revisions (
    object_id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    kind TEXT NOT NULL,
    matter_id TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    state TEXT NOT NULL CHECK(state IN ('active','invalidated','withdrawn','superseded')),
    ref_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS object_dependencies (
    dependent_owner TEXT NOT NULL,
    dependent_id TEXT NOT NULL,
    dependent_version TEXT NOT NULL,
    source_owner TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_version TEXT NOT NULL,
    relation TEXT NOT NULL CHECK(relation IN ('uses','quotes','derived_from','rendered_from','approved_against')),
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(dependent_owner,dependent_id,dependent_version,source_owner,source_id,source_version,relation)
) STRICT;
CREATE INDEX IF NOT EXISTS idx_object_dependencies_source
    ON object_dependencies(source_owner,source_id,source_version);
CREATE TABLE IF NOT EXISTS command_receipts (
    actor_id TEXT NOT NULL,
    scope_key TEXT NOT NULL,
    request_id TEXT NOT NULL,
    command_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY(actor_id,scope_key,request_id)
) STRICT;
CREATE TABLE IF NOT EXISTS change_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    matter_id TEXT,
    kind TEXT NOT NULL,
    ref_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS idx_change_events_matter ON change_events(matter_id,seq);
CREATE TABLE IF NOT EXISTS audit_entries (
    stream_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_json TEXT NOT NULL,
    previous_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL,
    PRIMARY KEY(stream_id,seq)
) STRICT;
CREATE TABLE IF NOT EXISTS audit_mirror_state (
    stream_id TEXT PRIMARY KEY,
    requested_seq INTEGER NOT NULL,
    exported_seq INTEGER NOT NULL DEFAULT 0,
    exported_head TEXT
) STRICT;
CREATE TABLE IF NOT EXISTS material_candidates (
    material_id TEXT NOT NULL,
    matter_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    material_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    admission TEXT NOT NULL CHECK(admission IN ('candidate','accepted','rejected','withdrawn')),
    source_manifest_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,material_id,revision)
) STRICT;
CREATE TABLE IF NOT EXISTS material_decisions (
    decision_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    material_id TEXT NOT NULL,
    material_revision INTEGER NOT NULL,
    decision TEXT NOT NULL CHECK(decision IN ('accept','reject','withdraw','needs_review')),
    decision_ref TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS case_facts (
    fact_id TEXT NOT NULL,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    fact_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    establishment TEXT NOT NULL CHECK(establishment IN ('candidate','established','disputed','withdrawn')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,fact_id,revision)
) STRICT;
CREATE TABLE IF NOT EXISTS case_issues (
    issue_id TEXT NOT NULL,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    issue_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,issue_id,revision)
) STRICT;
CREATE TABLE IF NOT EXISTS case_object_links (
    link_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    dependent_ref_json TEXT NOT NULL,
    source_ref_json TEXT NOT NULL,
    relation TEXT NOT NULL CHECK(relation IN ('uses','quotes','derived_from','rendered_from','approved_against')),
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS review_rounds (
    round_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    purpose TEXT NOT NULL,
    material_refs_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('open','closed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS case_notes (
    note_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    round_id TEXT REFERENCES review_rounds(round_id),
    note_ref TEXT NOT NULL,
    source_locations_json TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS procedure_events (
    event_id TEXT NOT NULL,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    event_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    admission TEXT NOT NULL CHECK(admission IN ('candidate','accepted','withdrawn')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,event_id,revision)
) STRICT;
CREATE TABLE IF NOT EXISTS deadlines (
    deadline_id TEXT NOT NULL,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    event_id TEXT NOT NULL,
    event_revision INTEGER NOT NULL,
    deadline_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    current INTEGER NOT NULL DEFAULT 1,
    supersedes_revision INTEGER,
    manual_override INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,deadline_id,revision)
) STRICT;
CREATE TABLE IF NOT EXISTS derived_tasks (
    task_id TEXT NOT NULL,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    deadline_id TEXT NOT NULL,
    deadline_revision INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    event_revision INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('proposed','accepted','running','done','cancelled')),
    due_date TEXT,
    task_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,task_id,revision)
) STRICT;
CREATE TABLE IF NOT EXISTS reminders (
    reminder_id TEXT NOT NULL,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    task_id TEXT NOT NULL,
    task_revision INTEGER NOT NULL,
    scheduled_at TEXT NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('desktop','email','im')),
    state TEXT NOT NULL CHECK(state IN ('pending','sent','cancelled','delivery_unknown')),
    reminder_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,reminder_id,revision)
) STRICT;
CREATE TABLE IF NOT EXISTS matter_lifecycle_events (
    lifecycle_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    transition TEXT NOT NULL,
    source_refs_json TEXT NOT NULL,
    decision_ref TEXT,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS parties (
    party_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS party_aliases (
    alias_id TEXT PRIMARY KEY,
    party_id TEXT NOT NULL REFERENCES parties(party_id) ON DELETE CASCADE,
    alias TEXT NOT NULL,
    normalized_alias TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(party_id,normalized_alias)
) STRICT;
CREATE INDEX IF NOT EXISTS idx_party_aliases_normalized ON party_aliases(normalized_alias);
CREATE TABLE IF NOT EXISTS party_relationships (
    relationship_id TEXT PRIMARY KEY,
    party_id TEXT NOT NULL REFERENCES parties(party_id) ON DELETE CASCADE,
    related_party_id TEXT NOT NULL REFERENCES parties(party_id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS conflict_checks (
    check_id TEXT PRIMARY KEY,
    party_ids_json TEXT NOT NULL,
    search_matter_ids_json TEXT NOT NULL,
    matches_json TEXT NOT NULL,
    checked_matter_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS conflict_decisions (
    check_id TEXT PRIMARY KEY REFERENCES conflict_checks(check_id),
    decision_json TEXT NOT NULL,
    decision_ref TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS workflow_applications (
    application_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    template_record_ref TEXT NOT NULL,
    stage_event_ref TEXT NOT NULL,
    task_plan_ref TEXT NOT NULL,
    proposed_tasks_json TEXT NOT NULL,
    application_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS playbook_selections (
    selection_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    stance TEXT NOT NULL CHECK(stance IN ('plaintiff','defendant','neutral','criminal_defence')),
    record_ref TEXT NOT NULL,
    document_set_ref TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    superseded_at TEXT
) STRICT;
CREATE TABLE IF NOT EXISTS template_versions (
    template_id TEXT PRIMARY KEY,
    document_type TEXT NOT NULL,
    template_type TEXT NOT NULL CHECK(template_type IN ('docxtpl','legacy-content-control')),
    template_ref TEXT NOT NULL,
    field_schema_ref TEXT NOT NULL,
    structural_contract_ref TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    active INTEGER NOT NULL DEFAULT 0,
    registered_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS document_set_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    stance TEXT NOT NULL,
    required_document_types_json TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS improvement_activations (
    activation_id TEXT PRIMARY KEY,
    proposal_id TEXT NOT NULL,
    decision_ref TEXT NOT NULL,
    activated_at TEXT NOT NULL,
    rolled_back_at TEXT,
    rollback_reason_ref TEXT
) STRICT;
CREATE TABLE IF NOT EXISTS contract_findings (
    finding_id TEXT PRIMARY KEY,
    review_id TEXT NOT NULL,
    finding_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('open','applied','rejected','deferred')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS communications (
    communication_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    channel TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    summary_ref TEXT NOT NULL,
    attachment_refs_json TEXT NOT NULL,
    party_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS communication_links (
    link_id TEXT PRIMARY KEY,
    communication_id TEXT NOT NULL REFERENCES communications(communication_id) ON DELETE CASCADE,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('event','task')),
    target_ref TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS execution_items (
    item_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    item_type TEXT NOT NULL CHECK(item_type IN ('asset_lead','investigation_order','disposal','court_event')),
    item_ref TEXT NOT NULL,
    source_refs_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('open','advanced','closed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS execution_transitions (
    transition_id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL REFERENCES execution_items(item_id) ON DELETE CASCADE,
    event_ref TEXT NOT NULL,
    decision_ref TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS archive_versions (
    archive_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    closed_event_ref TEXT NOT NULL,
    catalog_ref TEXT,
    document_refs_json TEXT NOT NULL,
    missing_items_json TEXT NOT NULL,
    retention_policy_ref TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('prepared','committed')),
    created_at TEXT NOT NULL,
    committed_at TEXT
) STRICT;
CREATE TABLE IF NOT EXISTS disposal_authorizations (
    authorization_id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL REFERENCES archive_versions(archive_id),
    target_refs_json TEXT NOT NULL,
    policy_ref TEXT NOT NULL,
    reason_ref TEXT NOT NULL,
    decision_ref TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS advisory_items (
    item_id TEXT PRIMARY KEY,
    client_party_id TEXT NOT NULL,
    contract_ref TEXT NOT NULL,
    obligations_ref TEXT NOT NULL,
    renewal_terms_ref TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('open','notified','closed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS law_change_impacts (
    impact_id TEXT PRIMARY KEY,
    diff_ref TEXT NOT NULL,
    advisory_item_ids_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','decided')),
    decision_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS portfolio_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    report_type TEXT NOT NULL CHECK(report_type IN ('deadline_risk','weekly','billing','advisory')),
    matter_ids_json TEXT NOT NULL,
    from_at TEXT NOT NULL,
    to_at TEXT NOT NULL,
    as_of_revision INTEGER NOT NULL,
    report_ref TEXT NOT NULL,
    coverage_json TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS time_entries (
    entry_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL CHECK(duration_seconds >= 0),
    activity_kind TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    unattributed_seconds INTEGER NOT NULL CHECK(unattributed_seconds >= 0),
    travel_seconds INTEGER NOT NULL DEFAULT 0,
    billable INTEGER NOT NULL DEFAULT 1,
    entry_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS time_allocations (
    entry_id TEXT NOT NULL REFERENCES time_entries(entry_id) ON DELETE CASCADE,
    issue_id TEXT NOT NULL,
    issue_revision INTEGER NOT NULL,
    seconds INTEGER NOT NULL CHECK(seconds > 0),
    PRIMARY KEY(entry_id,issue_id)
) STRICT;
CREATE TABLE IF NOT EXISTS calibration_datasets (
    dataset_id TEXT PRIMARY KEY,
    time_entry_refs_json TEXT NOT NULL,
    feature_refs_json TEXT NOT NULL,
    feature_definition_version TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS calibration_adoptions (
    calibration_id TEXT PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES calibration_datasets(dataset_id),
    calibration_json TEXT NOT NULL,
    decision_ref TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    activated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS quote_versions (
    quote_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    model_version TEXT NOT NULL,
    quote_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS bill_versions (
    bill_id TEXT NOT NULL,
    version TEXT NOT NULL,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    bill_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    decision_ref TEXT NOT NULL,
    supersedes_version TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY(bill_id,version)
) STRICT;
CREATE TABLE IF NOT EXISTS payments (
    payment_id TEXT PRIMARY KEY,
    bill_id TEXT NOT NULL,
    bill_version TEXT NOT NULL,
    paid_minor INTEGER NOT NULL CHECK(paid_minor >= 0),
    occurred_at TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS work_events (
    event_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('human','ai')),
    actor_id TEXT NOT NULL,
    task_id TEXT,
    phase TEXT,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0,
    effort_seconds INTEGER NOT NULL CHECK(effort_seconds >= 0),
    effort_energy TEXT,
    event_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    merged_into TEXT REFERENCES work_events(event_id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS idx_work_events_owner_time
    ON work_events(actor_kind,actor_id,start_at,end_at);
CREATE TABLE IF NOT EXISTS forecasts (
    forecast_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    model_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('open','completed','refit','insufficient_data')),
    actual_seconds INTEGER,
    forecast_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS machine_decisions (
    decision_id TEXT PRIMARY KEY,
    decision_scope TEXT NOT NULL,
    candidate_refs_json TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    decision TEXT NOT NULL CHECK(decision IN ('accept','reject','withdraw','conditional')),
    applicable_conditions TEXT NOT NULL,
    rationale TEXT NOT NULL,
    actor_json TEXT NOT NULL,
    rule_version TEXT,
    receipt_ref TEXT NOT NULL,
    command_json TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS method_adoption_records (
    adoption_id TEXT PRIMARY KEY,
    matter_id TEXT,
    run_id TEXT,
    node_id TEXT,
    method_ref TEXT NOT NULL,
    purpose TEXT NOT NULL,
    output_ref TEXT NOT NULL,
    adopted_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    settings_version TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
""",
    # v11→v12: B05 核对快照账（02 卡 §02-4 / plan-v4.2 运行草案 state_rules.snapshot）。
    # 只建新表，既有行不动；主键使同一案件同一快照链的旧版本无法被覆盖。
    12: """\
CREATE TABLE IF NOT EXISTS law_check_snapshots (
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    snapshot_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    snapshot_sha256 TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,snapshot_id,revision)
) STRICT;
""",
}
NODE_RESULT_FIELDS = frozenset({
    "schema_version", "node_id", "role_id", "role_contract_hash",
    "artifacts", "outputs", "claims", "payload", "open_gaps",
})
FORBIDDEN_AGENT_KEYS = frozenset({"status", "PASS", "HostEvidence", "host_evidence", "FIXED", "fixed", "active"})
OBSERVATION_FIELDS = frozenset({
    "schema_version", "event_id", "matter_id", "run_id", "event_code", "capability",
    "outcome", "metric_name", "metric_value", "observed_at",
})
OBSERVATION_CODES = frozenset({
    "NODE_RETRY", "NO_PROGRESS_STOP", "HOST_REJECTION", "PROVIDER_BLOCK",
    "QC_DEFECT", "USER_FEEDBACK_SIGNAL",
})
OBSERVATION_OUTCOMES = frozenset({"PASS", "CLOSED_BLOCK", "FAIL"})
OBSERVATION_METRICS = frozenset({"attempt_count", "gap_count", "defect_count", "elapsed_seconds"})
TASK_PLAN_DECISION_FIELDS = frozenset({
    "schema_version", "receipt_id", "plan_id", "matter_id", "run_id",
    "plan_revision", "graph_revision", "proposed_tasks_hash", "decision",
    "revised_tasks", "user_message_hash", "user_subject", "nonce",
    "decided_at", "expires_at", "decision_sha256",
})
HUMAN_DECISION_FIELDS = frozenset({
    "schema_version", "receipt_id", "decision_kind", "matter_id", "run_id",
    "defect_id", "decision", "user_message_hash", "nonce", "issued_at",
    "expires_at", "single_use",
})
QC_RECEIPT_FIELDS = frozenset({
    "schema_version", "receipt_id", "matter_id", "run_id", "plane", "output_type",
    "graph_hash", "status", "blocking_defect_ids", "checked_defect_ids", "artifact_refs",
    "qc_basis_hash", "receipt_sha256", "checked_at",
})
DOCUMENT_RECEIPT_FIELDS = frozenset({
    "schema_version", "receipt_id", "run_id", "document_type", "document_contract_ref",
    "document_contract_hash", "template_id", "template_sha256", "output_sha256",
    "render_sha256", "slot_names", "qc_receipt_refs", "privacy_passed",
    "privacy_check_hash", "privacy_checked_value_count", "placeholder_zero", "receipt_sha256",
    "created_at",
})
REQUIRED_QC_PLANES = {
    "fact_inventory": ("runtime_integrity", "substance_qc"),
    "legal_research": ("runtime_integrity", "substance_qc"),
    "material_analysis": ("runtime_integrity", "substance_qc"),
    "formal_document": ("runtime_integrity", "substance_qc", "document_check"),
    "decision_brief": ("runtime_integrity", "substance_qc"),
}
QC_RECEIPT_MAX_FUTURE_SKEW = timedelta(minutes=1)
OUTPUT_CONTRACT_OWNERS = {
    "fact_inventory": "intake-evidence-agent",
    "legal_research": "legal-research-agent",
    "material_analysis": "intake-evidence-agent",
    "formal_document": "drafting-agent",
    "decision_brief": "case-conductor",
}
REUSE_SCOPE_BY_CAPABILITY = {
    "MATERIAL_COVERAGE": "FACTS",
    "LEGAL_RESEARCH": "LAW",
    "ISSUE_FRAME": "STRATEGY",
    "DECISION_STRATEGY": "STRATEGY",
    "DRAFTING": "DOCUMENT",
    "DOCUMENT_CHECK": "DOCUMENT",
    "SUBSTANCE_QC": "QC",
}


class MatterConflictError(ValueError):
    pass


class StoreCorruptionError(ValueError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


# Canonical store schema; byte-identical to the historical in-method literal.
_SCHEMA_DDL = """\nCREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS matters (
    matter_id TEXT PRIMARY KEY,
    profile_ref TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id),
    task_id TEXT NOT NULL,
    parent_run_id TEXT REFERENCES runs(run_id),
    work_mode TEXT NOT NULL,
    output_type TEXT NOT NULL,
    interaction_mode TEXT NOT NULL,
    document_contract_ref TEXT,
    graph_hash TEXT NOT NULL,
    recovery_fingerprint TEXT UNIQUE,
    phase TEXT NOT NULL CHECK(phase IN ('RESEARCH','FINALIZATION','TERMINAL')),
    status TEXT NOT NULL CHECK(status IN ('CREATED','RUNNING','WAITING_USER','PAUSED','STALLED_RECOVERABLE','TERMINAL','CANCELLED')),
    round_number INTEGER NOT NULL DEFAULT 0,
    progress_fingerprint TEXT,
    no_progress_rounds INTEGER NOT NULL DEFAULT 0,
    deadline_at TEXT,
    reserve_minutes INTEGER,
    request_hash TEXT NOT NULL,
    request_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(matter_id,task_id)
) STRICT;
CREATE TABLE IF NOT EXISTS graph_nodes (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    node_type TEXT NOT NULL,
    capability TEXT NOT NULL,
    role_id TEXT NOT NULL,
    role_contract_hash TEXT NOT NULL,
    depends_on_json TEXT NOT NULL,
    issue_ids_json TEXT NOT NULL,
    required_outputs_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('PENDING','DISPATCHED','RESULT_ACCEPTED','CANCELLED','FAILED')),
    accepted_result_hash TEXT,
    PRIMARY KEY(run_id,node_id)
) STRICT;
CREATE TABLE IF NOT EXISTS issues (
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    issue_id TEXT NOT NULL,
    question TEXT NOT NULL,
    impact_axis TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('OPEN','BLOCKED','RESOLVED','DEFERRED')),
    source_refs_json TEXT NOT NULL,
    resolution_ref TEXT,
    record_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,issue_id)
) STRICT;
CREATE TABLE IF NOT EXISTS host_dispatches (
    dispatch_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    role_id TEXT NOT NULL,
    role_contract_hash TEXT NOT NULL,
    ticket_hash TEXT NOT NULL,
    leaf_policy_hash TEXT NOT NULL,
    capability_lease_hash TEXT NOT NULL,
    ticket_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('DISPATCHED','EVIDENCE_READY','ACCEPTED','REJECTED','CANCELLED','TIMED_OUT')),
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(run_id,node_id) REFERENCES graph_nodes(run_id,node_id)
) STRICT;
CREATE TABLE IF NOT EXISTS host_sessions (
    child_session_id TEXT PRIMARY KEY,
    dispatch_id TEXT NOT NULL UNIQUE REFERENCES host_dispatches(dispatch_id),
    role_id TEXT NOT NULL,
    terminal_state TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS host_events (
    event_hash TEXT PRIMARY KEY,
    dispatch_id TEXT NOT NULL REFERENCES host_dispatches(dispatch_id),
    sequence INTEGER NOT NULL CHECK(sequence >= 0),
    event_type TEXT NOT NULL,
    outcome TEXT NOT NULL,
    event_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE(dispatch_id,sequence)
) STRICT;
CREATE TABLE IF NOT EXISTS host_evidence (
    receipt_id TEXT PRIMARY KEY,
    dispatch_id TEXT NOT NULL UNIQUE REFERENCES host_dispatches(dispatch_id),
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    role_id TEXT NOT NULL,
    contract_hash TEXT NOT NULL,
    ticket_hash TEXT NOT NULL,
    result_hash TEXT NOT NULL,
    transcript_hash TEXT NOT NULL,
    child_session_id TEXT NOT NULL UNIQUE,
    receipt_json TEXT NOT NULL,
    receipt_sha256 TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('EVIDENCE_READY','CONSUMED')),
    created_at TEXT NOT NULL,
    FOREIGN KEY(run_id,node_id) REFERENCES graph_nodes(run_id,node_id)
) STRICT;
CREATE TABLE IF NOT EXISTS claims (
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    claim_id TEXT NOT NULL,
    claim_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,claim_id)
) STRICT;
CREATE TABLE IF NOT EXISTS issue_history (
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    issue_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version >= 1),
    issue_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,issue_id,version)
) STRICT;
CREATE TABLE IF NOT EXISTS defects (
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    defect_id TEXT NOT NULL,
    defect_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,defect_id)
) STRICT;
CREATE TABLE IF NOT EXISTS defect_history (
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    defect_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version >= 1),
    defect_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    transition_actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,defect_id,version)
) STRICT;
CREATE TABLE IF NOT EXISTS proposed_tasks (
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    task_id TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status = 'proposed_task'),
    source_node_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(matter_id,task_id)
) STRICT;
CREATE TABLE IF NOT EXISTS task_plans (
    plan_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    plan_kind TEXT NOT NULL CHECK(plan_kind IN ('initial','expansion')),
    source_run_id TEXT REFERENCES runs(run_id),
    request_task_id TEXT,
    request_hash TEXT NOT NULL,
    request_json TEXT NOT NULL,
    plan_revision INTEGER NOT NULL CHECK(plan_revision >= 1),
    graph_revision INTEGER NOT NULL CHECK(graph_revision >= 0),
    proposed_tasks_json TEXT NOT NULL,
    proposed_tasks_hash TEXT NOT NULL,
    source_items_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED','CONSUMED')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(matter_id,request_hash,plan_kind),
    UNIQUE(matter_id,request_task_id,plan_kind)
) STRICT;
CREATE TABLE IF NOT EXISTS task_plan_decisions (
    receipt_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES task_plans(plan_id),
    plan_revision INTEGER NOT NULL,
    nonce TEXT NOT NULL UNIQUE,
    decision_hash TEXT NOT NULL UNIQUE,
    decision_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS human_decision_receipts (
    receipt_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    defect_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK(decision = 'ACCEPTED_GAP'),
    nonce TEXT NOT NULL UNIQUE,
    receipt_hash TEXT NOT NULL UNIQUE,
    receipt_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('READY','CONSUMED')),
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY(matter_id,defect_id) REFERENCES defects(matter_id,defect_id)
) STRICT;
CREATE TABLE IF NOT EXISTS task_plan_history (
    plan_id TEXT NOT NULL REFERENCES task_plans(plan_id),
    plan_revision INTEGER NOT NULL,
    status TEXT NOT NULL,
    proposed_tasks_hash TEXT NOT NULL,
    proposed_tasks_json TEXT NOT NULL,
    decision_receipt_id TEXT,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(plan_id,plan_revision,status)
) STRICT;
CREATE TABLE IF NOT EXISTS graph_revisions (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    graph_hash TEXT NOT NULL,
    nodes_json TEXT NOT NULL,
    task_plan_decision_ref TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id,revision)
) STRICT;
CREATE TABLE IF NOT EXISTS attempt_counts (
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    issue_id TEXT NOT NULL,
    capability TEXT NOT NULL,
    count INTEGER NOT NULL CHECK(count >= 0),
    PRIMARY KEY(matter_id,issue_id,capability)
) STRICT;
CREATE TABLE IF NOT EXISTS node_results (
    result_hash TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    role_id TEXT NOT NULL,
    result_json TEXT NOT NULL,
    acceptance_mode TEXT NOT NULL CHECK(acceptance_mode = 'host_evidence'),
    host_evidence_id TEXT NOT NULL REFERENCES host_evidence(receipt_id),
    accepted_at TEXT NOT NULL,
    UNIQUE(run_id,node_id),
    FOREIGN KEY(run_id,node_id) REFERENCES graph_nodes(run_id,node_id)
) STRICT;
CREATE TABLE IF NOT EXISTS artifact_links (
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    PRIMARY KEY(run_id,node_id,sha256),
    FOREIGN KEY(run_id,node_id) REFERENCES graph_nodes(run_id,node_id)
) STRICT;
CREATE TABLE IF NOT EXISTS node_reuse_bases (
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('FACTS','LAW','STRATEGY','DOCUMENT','QC')),
    basis_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id,node_id),
    FOREIGN KEY(run_id,node_id) REFERENCES graph_nodes(run_id,node_id)
) STRICT;
CREATE TABLE IF NOT EXISTS artifact_reuse_bases (
    sha256 TEXT NOT NULL,
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('FACTS','LAW','STRATEGY','DOCUMENT','QC')),
    basis_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(sha256,run_id,node_id),
    FOREIGN KEY(run_id,node_id) REFERENCES graph_nodes(run_id,node_id)
) STRICT;
CREATE TABLE IF NOT EXISTS delivery_projections (
    run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    decision_basis_sha256 TEXT NOT NULL,
    projection_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(run_id,node_id) REFERENCES graph_nodes(run_id,node_id)
) STRICT;
CREATE TABLE IF NOT EXISTS manual_reads (
    run_id TEXT NOT NULL,
    locator_hash TEXT NOT NULL,
    node_id TEXT NOT NULL,
    locator_json TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id,locator_hash),
    FOREIGN KEY(run_id,node_id) REFERENCES graph_nodes(run_id,node_id)
) STRICT;
CREATE TABLE IF NOT EXISTS manual_bundles (
    run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
    bundle_hash TEXT NOT NULL,
    frozen_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS provider_receipts (
    receipt_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    matter_id TEXT NOT NULL,
    operation TEXT NOT NULL CHECK(operation IN ('MATERIAL_INGEST','KNOWLEDGE_QUERY','CALCULATE_AMOUNT','CALCULATE_STATUTORY_DEADLINE','REGISTER_SANITIZED_BUNDLE')),
    input_hash TEXT NOT NULL,
    artifact_hash TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('PASS','CLOSED_BLOCK')),
    receipt_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(matter_id, task_id)
) STRICT;
CREATE TABLE IF NOT EXISTS cas_provenance (
    sha256 TEXT PRIMARY KEY,
    provenance TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS sanitization_bindings (
    binding_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL,
    binding_hash TEXT NOT NULL,
    binding_json TEXT NOT NULL,
    status TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS sanitization_binding_history (
    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
    binding_id TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS idx_sanitization_bindings_matter
    ON sanitization_bindings(matter_id);
CREATE TABLE IF NOT EXISTS activities (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    matter_id TEXT,
    run_id TEXT,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS observation_events (
    event_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL,
    run_id TEXT,
    event_code TEXT NOT NULL,
    event_hash TEXT NOT NULL UNIQUE,
    event_json TEXT NOT NULL,
    exported_at TEXT,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS improvement_proposals (
    proposal_id TEXT PRIMARY KEY,
    proposal_hash TEXT NOT NULL UNIQUE,
    proposal_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('PENDING_USER_DECISION','ACCEPTED_FOR_ENGINEERING','REJECTED','REDIRECTED')),
    user_message_hash TEXT,
    redirect_note TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
) STRICT;
CREATE TABLE IF NOT EXISTS qc_receipts (
    receipt_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    plane TEXT NOT NULL CHECK(plane IN ('runtime_integrity','substance_qc','document_check')),
    status TEXT NOT NULL CHECK(status IN ('PASS','CLOSED_BLOCK')),
    receipt_hash TEXT NOT NULL UNIQUE,
    receipt_json TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS terminal_results (
    run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id) ON DELETE CASCADE,
    result_hash TEXT NOT NULL UNIQUE,
    result_json TEXT NOT NULL,
    document_receipt_json TEXT,
    created_at TEXT NOT NULL
) STRICT;
"""
# Fresh roots get the business tables in the same canonical script; the
# migration map above stays the single source of their DDL.
# Fresh databases get the full additive chain; migrated databases replay only
# the steps above their stored schema_version inside _initialize(). The dispatch
# listing index lives in the base DDL (not the v11 step) because migration steps
# run before the base tables they index exist on legacy roots.
_SCHEMA_DDL += """\
CREATE INDEX IF NOT EXISTS idx_host_dispatches_run
    ON host_dispatches(run_id,created_at,dispatch_id);
"""
for _version in sorted(SCHEMA_MIGRATIONS):
    _SCHEMA_DDL += SCHEMA_MIGRATIONS[_version]

class MatterStore:
    def __init__(self, state_root: Path, *, busy_timeout_ms: int = 10_000) -> None:
        self.state_root = state_root.resolve()
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.database_path = self.state_root / "core" / "matter-store.sqlite3"
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.cas = CASStore(self.state_root / "artifacts")
        self.busy_timeout_ms = busy_timeout_ms
        self._schema_lock = threading.Lock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
            check_same_thread=False,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            return connection
        except BaseException:
            connection.close()
            raise

    @contextlib.contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._schema_lock:
            connection = self._connect()
            try:
                existing_tables = {
                    row[0] for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    )
                }
                if "metadata" in existing_tables:
                    existing_version = connection.execute(
                        "SELECT value FROM metadata WHERE key='schema_version'"
                    ).fetchone()
                    if existing_version is not None and str(existing_version[0]).isdigit():
                        source_version = int(existing_version[0])
                    else:
                        source_version = None
                    if source_version == SCHEMA_VERSION:
                        pass
                    elif source_version is not None and 0 < source_version < SCHEMA_VERSION \
                            and all(version in SCHEMA_MIGRATIONS
                                    for version in range(source_version + 1, SCHEMA_VERSION + 1)):
                        # Additive migration path (9→10): each step only creates
                        # new tables and indexes; existing rows are untouched.
                        # IF NOT EXISTS keeps an interrupted migration idempotent.
                        for version in range(source_version + 1, SCHEMA_VERSION + 1):
                            connection.executescript(SCHEMA_MIGRATIONS[version])
                        connection.execute("BEGIN IMMEDIATE")
                        connection.execute(
                            "UPDATE metadata SET value=? WHERE key='schema_version'",
                            (str(SCHEMA_VERSION),),
                        )
                        connection.execute("COMMIT")
                    else:
                        # Legacy state roots (schema < 9) are rejected, not migrated:
                        # no release was ever signed or installed against them, so
                        # a one-time reset is the documented recovery path.
                        raise StoreCorruptionError(
                            f"matter_store_schema_unsupported:{existing_version}"
                            " (legacy state root: reset it per docs/installation-guide.md)"
                        )
                elif existing_tables:
                    raise StoreCorruptionError("matter_store_metadata_missing")
                connection.executescript(_SCHEMA_DDL)
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
                if current is None:
                    connection.execute("INSERT INTO metadata(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
                if current is not None and int(current[0]) != SCHEMA_VERSION:
                    raise StoreCorruptionError(f"matter_store_schema_unsupported:{current[0]}")
                missing_revision = connection.execute(
                    "SELECT run_id FROM runs WHERE NOT EXISTS "
                    "(SELECT 1 FROM graph_revisions WHERE graph_revisions.run_id=runs.run_id) LIMIT 1",
                ).fetchone()
                if missing_revision is not None:
                    raise StoreCorruptionError(f"active_graph_revision_missing:{missing_revision['run_id']}")
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.execute("PRAGMA foreign_keys=ON")
                connection.close()

    def create_matter(self, matter_id: str, profile_ref: str) -> dict[str, Any]:
        if not matter_id or not profile_ref:
            raise ValueError("matter_identity_invalid")
        now = _now()
        with self.transaction() as connection:
            existing = connection.execute("SELECT * FROM matters WHERE matter_id=?", (matter_id,)).fetchone()
            if existing:
                if existing["profile_ref"] != profile_ref:
                    raise MatterConflictError("matter_profile_ref_conflict")
                return dict(existing)
            connection.execute(
                "INSERT INTO matters(matter_id,profile_ref,revision,created_at,updated_at) VALUES(?,?,1,?,?)",
                (matter_id, profile_ref, now, now),
            )
            self._activity(connection, matter_id, None, "matter_created", {"profile_ref": profile_ref})
        return self.matter(matter_id)

    def matter(self, matter_id: str) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM matters WHERE matter_id=?", (matter_id,)).fetchone()
            if row is None:
                raise KeyError(f"matter_not_found:{matter_id}")
            return dict(row)

    def add_issue(self, matter_id: str, issue: dict[str, Any]) -> None:
        required = {"issue_id", "question", "impact_axis", "status", "source_refs", "resolution_ref"}
        if set(issue) != required or issue["status"] not in {"OPEN", "BLOCKED", "RESOLVED", "DEFERRED"}:
            raise ValueError("issue_fields_invalid")
        record_hash = _hash(issue)
        with self.transaction() as connection:
            self._upsert_issue(connection, matter_id, issue, record_hash)

    def open_issues(self, matter_id: str) -> list[dict[str, Any]]:
        with contextlib.closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM issues WHERE matter_id=? AND status IN ('OPEN','BLOCKED') ORDER BY issue_id", (matter_id,)
            ).fetchall()
        return [
            {
                "issue_id": row["issue_id"], "question": row["question"], "impact_axis": row["impact_axis"],
                "status": row["status"], "source_refs": json.loads(row["source_refs_json"]),
                "resolution_ref": row["resolution_ref"],
            }
            for row in rows
        ]

    def propose_initial_task_plan(self, request: dict[str, Any]) -> dict[str, Any]:
        matter_id = str(request.get("matter_id", ""))
        objective = str(request.get("objective", "")).strip()
        if not matter_id or not objective:
            raise ValueError("initial_task_plan_request_invalid")
        request_hash = _hash(request)
        proposed_tasks = [objective]
        source_items = [{
            "task_id": str(request["task_id"]), "description": objective,
            "source_node_id": None, "task_kind": "INITIAL_TASK", "issue_id": None,
        }]
        tasks_hash = _hash(source_items)
        plan_id = "plan-" + hashlib.sha256(
            f"initial\0{matter_id}\0{request.get('task_id')}\0{request_hash}".encode("utf-8")
        ).hexdigest()[:24]
        now = _now()
        with self.transaction() as connection:
            if connection.execute("SELECT 1 FROM matters WHERE matter_id=?", (matter_id,)).fetchone() is None:
                raise KeyError(f"matter_not_found:{matter_id}")
            existing = connection.execute(
                "SELECT * FROM task_plans WHERE matter_id=? AND request_task_id=? AND plan_kind='initial'",
                (matter_id, str(request["task_id"])),
            ).fetchone()
            if existing:
                if existing["request_hash"] != request_hash or existing["proposed_tasks_hash"] != tasks_hash:
                    raise MatterConflictError("task_plan_request_conflict")
                return self._task_plan_public(existing)
            connection.execute(
                "INSERT INTO task_plans(plan_id,matter_id,plan_kind,source_run_id,request_task_id,request_hash,request_json,plan_revision,graph_revision,proposed_tasks_json,proposed_tasks_hash,source_items_json,status,created_at,updated_at) VALUES(?,?, 'initial',NULL,?,?,?,?,?,?,?, ?, 'PENDING',?,?)",
                (plan_id, matter_id, str(request["task_id"]), request_hash, _canonical(request).decode("utf-8"), 1,
                 0, _canonical(proposed_tasks).decode("utf-8"), tasks_hash,
                 _canonical(source_items).decode("utf-8"), now, now),
            )
            connection.execute(
                "INSERT INTO task_plan_history(plan_id,plan_revision,status,proposed_tasks_hash,proposed_tasks_json,decision_receipt_id,recorded_at) VALUES(?,1,'PENDING',?,?,NULL,?)",
                (plan_id, tasks_hash, _canonical(proposed_tasks).decode("utf-8"), now),
            )
            self._activity(connection, matter_id, None, "task_plan_proposed", {
                "plan_id": plan_id, "plan_kind": "initial", "proposed_tasks_hash": tasks_hash,
            })
        return self.task_plan(plan_id)

    def propose_expansion_task_plan(self, run_id: str) -> dict[str, Any] | None:
        with self.transaction() as connection:
            return self._propose_expansion_task_plan_tx(connection, run_id)

    def _propose_expansion_task_plan_tx(
        self, connection: sqlite3.Connection, run_id: str,
    ) -> dict[str, Any] | None:
        """Create the confirmation plan and WAITING_USER state in the result transaction."""

        run = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            raise KeyError(f"run_not_found:{run_id}")
        if run["phase"] != "RESEARCH" or run["status"] in {"TERMINAL", "CANCELLED"}:
            return None
        pending = connection.execute(
            "SELECT * FROM task_plans WHERE source_run_id=? AND status='PENDING' ORDER BY created_at LIMIT 1",
            (run_id,),
        ).fetchone()
        if pending:
            return self._task_plan_public(pending)

        planned_ids: set[str] = set()
        for row in connection.execute("SELECT source_items_json FROM task_plans WHERE source_run_id=?", (run_id,)):
            planned_ids.update(str(item["task_id"]) for item in json.loads(row[0]))
        covered_rule_ids: set[str] = set()
        for row in connection.execute(
            "SELECT issue_ids_json FROM graph_nodes WHERE run_id=? AND capability='LEGAL_RESEARCH'", (run_id,),
        ):
            covered_rule_ids.update(str(issue_id) for issue_id in json.loads(row[0]))

        source_by_id: dict[str, dict[str, Any]] = {}
        for row in connection.execute(
            "SELECT result_json FROM node_results WHERE run_id=? ORDER BY accepted_at,result_hash", (run_id,),
        ):
            result = json.loads(row[0])
            source_node_id = str(result["node_id"])
            for task in result["payload"].get("proposed_tasks", []):
                task_id = str(task["task_id"])
                if task_id in planned_ids:
                    continue
                source_by_id.setdefault(task_id, {
                    "task_id": task_id, "description": str(task["description"]),
                    "source_node_id": source_node_id, "task_kind": "PROPOSED_TASK", "issue_id": None,
                })
            for issue in result["payload"].get("issues", []):
                issue_id = str(issue.get("issue_id", ""))
                if (
                    issue.get("impact_axis") != "RULE"
                    or issue.get("status") not in {"OPEN", "BLOCKED"}
                    or not issue_id or issue_id in covered_rule_ids
                ):
                    continue
                task_id = f"rule_issue:{issue_id}"
                if task_id in planned_ids:
                    continue
                source_by_id.setdefault(task_id, {
                    "task_id": task_id,
                    "description": f"Resolve rule issue: {str(issue.get('question', issue_id))}",
                    "source_node_id": source_node_id, "task_kind": "RULE_ISSUE", "issue_id": issue_id,
                })
        source_items = sorted(
            source_by_id.values(), key=lambda item: (str(item["task_id"]), str(item["source_node_id"])),
        )
        if not source_items:
            return None
        proposed_tasks = [str(item["description"]) for item in source_items]
        tasks_hash = _hash(source_items)
        graph_revision = int(connection.execute(
            "SELECT COALESCE(MAX(revision),0) FROM graph_revisions WHERE run_id=?", (run_id,),
        ).fetchone()[0])
        if graph_revision < 1:
            raise StoreCorruptionError("active_graph_revision_missing")
        request_snapshot = {"run_id": run_id, "graph_revision": graph_revision, "source_items": source_items}
        request_hash = _hash(request_snapshot)
        plan_id = "plan-" + hashlib.sha256(
            f"expansion\0{run_id}\0{graph_revision}\0{request_hash}".encode("utf-8")
        ).hexdigest()[:24]
        now = _now()
        connection.execute(
            "INSERT INTO task_plans(plan_id,matter_id,plan_kind,source_run_id,request_task_id,request_hash,request_json,plan_revision,graph_revision,proposed_tasks_json,proposed_tasks_hash,source_items_json,status,created_at,updated_at) VALUES(?,?, 'expansion',?,NULL,?,?,?,?,?,?,?, 'PENDING',?,?)",
            (plan_id, run["matter_id"], run_id, request_hash, _canonical(request_snapshot).decode("utf-8"),
             1, graph_revision, _canonical(proposed_tasks).decode("utf-8"), tasks_hash,
             _canonical(source_items).decode("utf-8"), now, now),
        )
        connection.execute(
            "INSERT INTO task_plan_history(plan_id,plan_revision,status,proposed_tasks_hash,proposed_tasks_json,decision_receipt_id,recorded_at) VALUES(?,1,'PENDING',?,?,NULL,?)",
            (plan_id, tasks_hash, _canonical(proposed_tasks).decode("utf-8"), now),
        )
        connection.execute("UPDATE runs SET status='WAITING_USER',updated_at=? WHERE run_id=?", (now, run_id))
        self._activity(connection, run["matter_id"], run_id, "task_plan_proposed", {
            "plan_id": plan_id, "plan_kind": "expansion", "proposed_tasks_hash": tasks_hash,
        })
        created = connection.execute("SELECT * FROM task_plans WHERE plan_id=?", (plan_id,)).fetchone()
        assert created is not None
        return self._task_plan_public(created)

    def task_plan(self, plan_id: str) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM task_plans WHERE plan_id=?", (plan_id,)).fetchone()
            if row is None:
                raise KeyError(f"task_plan_not_found:{plan_id}")
            return self._task_plan_public(row)

    def task_plan_request(self, plan_id: str) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT request_json FROM task_plans WHERE plan_id=? AND plan_kind='initial'", (plan_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"initial_task_plan_not_found:{plan_id}")
            value = json.loads(row["request_json"])
            if not isinstance(value, dict):
                raise StoreCorruptionError("task_plan_request_corrupt")
            return value

    def pending_task_plan(self, run_id: str) -> dict[str, Any] | None:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM task_plans WHERE source_run_id=? AND status='PENDING' ORDER BY created_at LIMIT 1",
                (run_id,),
            ).fetchone()
            return self._task_plan_public(row) if row is not None else None

    def _replayed_task_plan_response_tx(
        self, connection: sqlite3.Connection, decision: dict[str, Any],
        existing: sqlite3.Row, decision_hash: str,
    ) -> dict[str, Any]:
        """Idempotent replay of an already-recorded decision receipt."""
        if existing["decision_hash"] != decision_hash:
            raise MatterConflictError("task_plan_decision_replay_conflict")
        row = connection.execute("SELECT * FROM task_plans WHERE plan_id=?", (decision["plan_id"],)).fetchone()
        assert row is not None
        recorded_kind = json.loads(existing["decision_json"])["decision"]
        replay_status = {
            "CONFIRM_INITIAL": "CONSUMED" if row["status"] == "CONSUMED" else "APPROVED",
            "ACCEPT": "CONSUMED",
            "REJECT": "REJECTED",
            "REVISE": "NEEDS_TASK_DECISION",
        }[recorded_kind]
        return {"status": replay_status, "replayed": True, "task_plan": self._task_plan_public(row)}

    def _require_decidable_task_plan_tx(
        self, connection: sqlite3.Connection, decision: dict[str, Any], decision_hash: str,
    ) -> sqlite3.Row:
        """Fresh-decision guards: nonce/hash replay, plan state, bindings, kind."""
        replay = connection.execute(
            "SELECT receipt_id FROM task_plan_decisions WHERE nonce=? OR decision_hash=?",
            (decision["nonce"], decision_hash),
        ).fetchone()
        if replay is not None:
            raise MatterConflictError("task_plan_decision_replay_conflict")
        plan = connection.execute("SELECT * FROM task_plans WHERE plan_id=?", (decision["plan_id"],)).fetchone()
        if plan is None:
            raise KeyError(f"task_plan_not_found:{decision['plan_id']}")
        if plan["status"] != "PENDING":
            raise MatterConflictError("task_plan_already_decided")
        bindings = (
            decision["matter_id"], decision["run_id"], decision["plan_revision"],
            decision["graph_revision"], decision["proposed_tasks_hash"],
        )
        expected = (
            plan["matter_id"], plan["source_run_id"], plan["plan_revision"],
            plan["graph_revision"], plan["proposed_tasks_hash"],
        )
        if bindings != expected:
            raise MatterConflictError("task_plan_decision_binding_mismatch")
        revised_tasks = decision["revised_tasks"]
        if decision["decision"] == "REVISE":
            if not revised_tasks:
                raise ValueError("task_plan_revision_empty")
        elif revised_tasks:
            raise ValueError("task_plan_revision_unexpected")
        allowed_decisions = {"CONFIRM_INITIAL", "REJECT", "REVISE"} if plan["plan_kind"] == "initial" else {"ACCEPT", "REJECT", "REVISE"}
        if decision["decision"] not in allowed_decisions:
            raise ValueError("task_plan_decision_kind_mismatch")
        return plan

    def _apply_task_plan_revision_tx(
        self, connection: sqlite3.Connection, decision: dict[str, Any],
        plan: sqlite3.Row, now: str,
    ) -> None:
        """REVISE: rebuild source items and re-open the plan at a new revision."""
        revised_tasks = decision["revised_tasks"]
        source_items = json.loads(plan["source_items_json"])
        if plan["plan_kind"] == "expansion" and len(source_items) != len(revised_tasks):
            raise ValueError("task_plan_revision_cardinality_mismatch")
        if plan["plan_kind"] == "expansion":
            for item, description in zip(source_items, revised_tasks, strict=True):
                item["description"] = description
        else:
            request = json.loads(plan["request_json"])
            source_items = [
                {
                    "task_id": f"{request['task_id']}-r{int(plan['plan_revision']) + 1}-{index + 1}",
                    "description": description,
                    "source_node_id": None,
                    "task_kind": "INITIAL_TASK",
                    "issue_id": None,
                }
                for index, description in enumerate(revised_tasks)
            ]
        request = json.loads(plan["request_json"])
        if plan["plan_kind"] == "initial":
            request["objective"] = "\n".join(revised_tasks)
        else:
            request["source_items"] = source_items
        revision = int(plan["plan_revision"]) + 1
        tasks_hash = _hash(source_items)
        connection.execute(
            "UPDATE task_plans SET request_hash=?,request_json=?,plan_revision=?,proposed_tasks_json=?,proposed_tasks_hash=?,source_items_json=?,status='PENDING',updated_at=? WHERE plan_id=?",
            (_hash(request), _canonical(request).decode("utf-8"), revision,
             _canonical(revised_tasks).decode("utf-8"), tasks_hash,
             _canonical(source_items).decode("utf-8"), now, plan["plan_id"]),
        )
        connection.execute(
            "INSERT INTO task_plan_history(plan_id,plan_revision,status,proposed_tasks_hash,proposed_tasks_json,decision_receipt_id,recorded_at) VALUES(?,?,'PENDING',?,?,?,?)",
            (plan["plan_id"], revision, tasks_hash, _canonical(revised_tasks).decode("utf-8"),
             decision["receipt_id"], now),
        )

    def _apply_task_plan_expansion_tx(
        self, connection: sqlite3.Connection, decision: dict[str, Any],
        plan: sqlite3.Row, now: str,
    ) -> None:
        """ACCEPT: compile the expansion graph, append nodes, bump graph revision."""
        current_revision = int(connection.execute(
            "SELECT COALESCE(MAX(revision),0) FROM graph_revisions WHERE run_id=?", (plan["source_run_id"],),
        ).fetchone()[0])
        if current_revision != plan["graph_revision"]:
            raise MatterConflictError("task_plan_graph_revision_stale")
        existing_nodes = connection.execute(
            "SELECT * FROM graph_nodes WHERE run_id=? ORDER BY rowid", (plan["source_run_id"],),
        ).fetchall()
        graph = GraphCompiler().compile_expansion(
            existing_nodes=[dict(row) for row in existing_nodes],
            approved_tasks=json.loads(plan["source_items_json"]),
            output_type=str(connection.execute(
                "SELECT output_type FROM runs WHERE run_id=?", (plan["source_run_id"],),
            ).fetchone()[0]),
        )
        existing_ids = {row["node_id"] for row in existing_nodes}
        for node in graph.nodes:
            if node.node_id in existing_ids:
                continue
            record = node.as_dict()
            connection.execute(
                "INSERT INTO graph_nodes(run_id,node_id,node_type,capability,role_id,role_contract_hash,depends_on_json,issue_ids_json,required_outputs_json,state) VALUES(?,?,?,?,?,?,?,?,?,'PENDING')",
                (plan["source_run_id"], node.node_id, node.node_type, node.capability, node.role_id,
                 record["role_contract_hash"], json.dumps(record["depends_on"]),
                 json.dumps(record["issue_ids"]), json.dumps(record["required_outputs"])),
            )
        next_revision = int(connection.execute(
            "SELECT COALESCE(MAX(revision),0)+1 FROM graph_revisions WHERE run_id=?", (plan["source_run_id"],),
        ).fetchone()[0])
        connection.execute(
            "INSERT INTO graph_revisions(run_id,revision,graph_hash,nodes_json,task_plan_decision_ref,created_at) VALUES(?,?,?,?,?,?)",
            (plan["source_run_id"], next_revision, graph.graph_hash,
             _canonical([node.as_dict() for node in graph.nodes]).decode("utf-8"),
             f"decision://{decision['receipt_id']}", now),
        )
        connection.execute(
            "UPDATE runs SET graph_hash=?,status='RUNNING',updated_at=? WHERE run_id=?",
            (graph.graph_hash, now, plan["source_run_id"]),
        )
        connection.execute("UPDATE task_plans SET status='CONSUMED',updated_at=? WHERE plan_id=?", (now, plan["plan_id"]))

    def decide_task_plan(self, decision: dict[str, Any]) -> dict[str, Any]:
        self._verify_task_plan_decision(decision)
        decision_hash = _hash({key: value for key, value in decision.items() if key != "decision_sha256"})
        now = _now()
        with self.transaction() as connection:
            existing = connection.execute(
                "SELECT decision_hash,decision_json FROM task_plan_decisions WHERE receipt_id=?", (decision["receipt_id"],),
            ).fetchone()
            if existing:
                return self._replayed_task_plan_response_tx(connection, decision, existing, decision_hash)
            plan = self._require_decidable_task_plan_tx(connection, decision, decision_hash)
            connection.execute(
                "INSERT INTO task_plan_decisions(receipt_id,plan_id,plan_revision,nonce,decision_hash,decision_json,recorded_at) VALUES(?,?,?,?,?,?,?)",
                (decision["receipt_id"], plan["plan_id"], plan["plan_revision"], decision["nonce"],
                 decision_hash, _canonical(decision).decode("utf-8"), now),
            )
            status = "REJECTED"
            if decision["decision"] == "REVISE":
                self._apply_task_plan_revision_tx(connection, decision, plan, now)
                status = "NEEDS_TASK_DECISION"
            elif decision["decision"] == "CONFIRM_INITIAL":
                connection.execute("UPDATE task_plans SET status='APPROVED',updated_at=? WHERE plan_id=?", (now, plan["plan_id"]))
                status = "APPROVED"
            elif decision["decision"] == "ACCEPT":
                self._apply_task_plan_expansion_tx(connection, decision, plan, now)
                status = "CONSUMED"
            else:
                connection.execute("UPDATE task_plans SET status='REJECTED',updated_at=? WHERE plan_id=?", (now, plan["plan_id"]))
                if plan["source_run_id"]:
                    connection.execute("UPDATE runs SET status='RUNNING',updated_at=? WHERE run_id=?", (now, plan["source_run_id"]))
            if decision["decision"] != "REVISE":
                connection.execute(
                    "INSERT INTO task_plan_history(plan_id,plan_revision,status,proposed_tasks_hash,proposed_tasks_json,decision_receipt_id,recorded_at) VALUES(?,?,?,?,?,?,?)",
                    (plan["plan_id"], plan["plan_revision"], status,
                     plan["proposed_tasks_hash"], plan["proposed_tasks_json"], decision["receipt_id"], now),
                )
            self._activity(connection, plan["matter_id"], plan["source_run_id"], "task_plan_decided", {
                "plan_id": plan["plan_id"], "decision": decision["decision"], "status": status,
            })
        return {"status": status, "replayed": False, "task_plan": self.task_plan(decision["plan_id"])}

    def _verify_task_plan_decision(self, decision: dict[str, Any]) -> None:
        if not isinstance(decision, dict) or set(decision) != TASK_PLAN_DECISION_FIELDS:
            raise ValueError("task_plan_decision_fields_not_closed")
        if decision.get("schema_version") != "1.0" or decision.get("decision") not in {"CONFIRM_INITIAL", "ACCEPT", "REJECT", "REVISE"}:
            raise ValueError("task_plan_decision_invalid")
        for field in ("receipt_id", "plan_id", "matter_id"):
            if not isinstance(decision.get(field), str) or not decision[field].strip():
                raise ValueError("task_plan_decision_identity_invalid")
        if decision.get("run_id") is not None and (not isinstance(decision["run_id"], str) or not decision["run_id"]):
            raise ValueError("task_plan_decision_run_invalid")
        if not isinstance(decision.get("plan_revision"), int) or isinstance(decision.get("plan_revision"), bool) or decision["plan_revision"] < 1:
            raise ValueError("task_plan_decision_revision_invalid")
        if not isinstance(decision.get("graph_revision"), int) or isinstance(decision.get("graph_revision"), bool) or decision["graph_revision"] < 0:
            raise ValueError("task_plan_decision_revision_invalid")
        if not isinstance(decision.get("revised_tasks"), list) or any(not isinstance(value, str) or not value.strip() for value in decision["revised_tasks"]):
            raise ValueError("task_plan_decision_revision_invalid")
        if len(set(decision["revised_tasks"])) != len(decision["revised_tasks"]):
            raise ValueError("task_plan_decision_revision_duplicate")
        if not isinstance(decision.get("user_subject"), str) or not decision["user_subject"].strip():
            raise ValueError("task_plan_decision_user_subject_invalid")
        for key in ("proposed_tasks_hash", "user_message_hash", "decision_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", str(decision.get(key, ""))):
                raise ValueError("task_plan_decision_hash_invalid")
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(decision.get("nonce", ""))):
            raise ValueError("task_plan_decision_nonce_invalid")
        try:
            decided_at = parse_utc(decision["decided_at"])
            expires_at = parse_utc(decision["expires_at"])
        except (TypeError, ValueError) as error:
            raise ValueError("task_plan_decision_time_invalid") from error
        now = datetime.now(UTC)
        if (
            decided_at.tzinfo is None or expires_at.tzinfo is None
            or not decided_at <= now < expires_at or expires_at <= decided_at
        ):
            raise ValueError("task_plan_decision_outside_validity")
        # Integrity-by-hash: the decision carries a plain canonical sha256
        # over its own content; no secret key is involved (SPLIT-LOCAL-3 §3.2).
        unsigned = {name: value for name, value in decision.items() if name != "decision_sha256"}
        expected = hashlib.sha256(_canonical(unsigned)).hexdigest()
        if not hmac.compare_digest(expected, decision["decision_sha256"]):
            raise ValueError("task_plan_decision_digest_invalid")

    @staticmethod
    def _task_plan_public(row: sqlite3.Row) -> dict[str, Any]:
        public_status = {
            "PENDING": "proposed_task", "APPROVED": "approved",
            "REJECTED": "rejected", "CONSUMED": "consumed",
        }[row["status"]]
        return {
            "schema_version": "1.0", "plan_id": row["plan_id"], "matter_id": row["matter_id"],
            "plan_kind": row["plan_kind"], "source_run_id": row["source_run_id"],
            "plan_revision": row["plan_revision"], "graph_revision": row["graph_revision"],
            "task_items": json.loads(row["source_items_json"]),
            "proposed_tasks": json.loads(row["proposed_tasks_json"]),
            "proposed_tasks_hash": row["proposed_tasks_hash"], "status": public_status,
            "created_at": row["created_at"],
        }

    def start_run(
        self,
        request: dict[str, Any],
        compiler: GraphCompiler | None = None,
        *,
        approved_plan_id: str | None = None,
    ) -> dict[str, Any]:
        if not approved_plan_id:
            raise ValueError("approved_task_plan_required")
        with contextlib.closing(self._connect()) as connection:
            approved_plan = connection.execute(
                "SELECT * FROM task_plans WHERE plan_id=?", (approved_plan_id,),
            ).fetchone()
            if approved_plan is None or approved_plan["plan_kind"] != "initial":
                raise ValueError("approved_task_plan_unknown")
            if approved_plan["status"] not in {"APPROVED", "CONSUMED"}:
                raise ValueError("task_plan_not_approved")
            if approved_plan["request_hash"] != _hash(request) or json.loads(approved_plan["request_json"]) != request:
                raise MatterConflictError("approved_task_plan_request_mismatch")
        matter_id = str(request["matter_id"])
        compiler = compiler or GraphCompiler()
        parent: dict[str, Any] | None = None
        parent_output: str | None = None
        recovery_fingerprint: str | None = None
        if request["work_mode"] == "RECOVER_RUN":
            parent = self.run(str(request["resume_run_id"]))
            if parent["matter_id"] != matter_id:
                raise MatterConflictError("recover_parent_matter_mismatch")
            parent_output = parent["output_type"]
            if request["output_type"] != parent_output or request["document_contract_ref"] != parent["document_contract_ref"]:
                raise MatterConflictError("recover_output_contract_mismatch")
        self._validate_run_business_refs(request, parent)
        capability_gaps = None
        if request["output_type"] == "decision_brief":
            from ..orchestration.capability_resolver import CapabilityResolver

            resolver = CapabilityResolver()
            capability_gaps = resolver.resolve(
                has_facts=self._matter_has_facts(matter_id),
                has_law=self.knowledge_provider_handle(matter_id) is not None,
                output_type="decision_brief", work_mode=request["work_mode"],
            )
        graph = compiler.compile(
            work_mode=request["work_mode"], output_type=request["output_type"],
            target_kind=(request["target_scope"] or {}).get("kind"),
            open_issues=self.open_issues(matter_id), parent_output_type=parent_output,
            capability_gaps=capability_gaps,
        )
        if parent:
            recovery_fingerprint = self.recovery_fingerprint(
                parent, graph, parent_output_contract_ref=request["parent_output_contract_ref"],
            )
        run_id = str(uuid.uuid4())
        now = _now()
        deadline_at = request.get("deadline_at")
        reserve = request.get("delivery_reserve_minutes")
        request_hash = _hash(request)
        request_json = _canonical(request).decode("utf-8")
        with self.transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM runs WHERE matter_id=? AND task_id=?", (matter_id, request["task_id"])
            ).fetchone()
            if existing:
                if existing["request_hash"] != request_hash:
                    raise MatterConflictError("task_request_conflict")
                return dict(existing)
            if recovery_fingerprint and connection.execute(
                "SELECT 1 FROM runs WHERE recovery_fingerprint=?", (recovery_fingerprint,)
            ).fetchone():
                raise MatterConflictError("duplicate_recovery_fingerprint")
            connection.execute(
                "INSERT INTO runs(run_id,matter_id,task_id,parent_run_id,work_mode,output_type,interaction_mode,document_contract_ref,graph_hash,recovery_fingerprint,phase,status,deadline_at,reserve_minutes,request_hash,request_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,'RESEARCH','CREATED',?,?,?,?,?,?)",
                (run_id, matter_id, request["task_id"], request.get("resume_run_id"), request["work_mode"], request["output_type"], request["interaction_mode"], request.get("document_contract_ref"), graph.graph_hash, recovery_fingerprint, deadline_at, reserve, request_hash, request_json, now, now),
            )
            for node in graph.nodes:
                record = node.as_dict()
                connection.execute(
                    "INSERT INTO graph_nodes(run_id,node_id,node_type,capability,role_id,role_contract_hash,depends_on_json,issue_ids_json,required_outputs_json,state) VALUES(?,?,?,?,?,?,?,?,?, 'PENDING')",
                    (run_id, node.node_id, node.node_type, node.capability, node.role_id, record["role_contract_hash"], json.dumps(record["depends_on"]), json.dumps(record["issue_ids"]), json.dumps(record["required_outputs"])),
                )
            approval = connection.execute(
                "SELECT receipt_id FROM task_plan_decisions WHERE plan_id=? AND decision_json LIKE '%\"decision\":\"CONFIRM_INITIAL\"%' ORDER BY recorded_at DESC LIMIT 1",
                (approved_plan_id,),
            ).fetchone()
            if approval is None:
                raise ValueError("task_plan_approval_receipt_missing")
            connection.execute(
                "INSERT INTO graph_revisions(run_id,revision,graph_hash,nodes_json,task_plan_decision_ref,created_at) VALUES(?,1,?,?,?,?)",
                (run_id, graph.graph_hash, _canonical([node.as_dict() for node in graph.nodes]).decode("utf-8"),
                 f"decision://{approval['receipt_id']}", now),
            )
            connection.execute("UPDATE task_plans SET status='CONSUMED',updated_at=? WHERE plan_id=?", (now, approved_plan_id))
            self._activity(connection, matter_id, run_id, "run_created", {"graph_hash": graph.graph_hash})
        return self.run(run_id)

    def _validate_run_business_refs(
        self, request: dict[str, Any], parent: dict[str, Any] | None,
    ) -> None:
        base_ref = request.get("base_artifact_ref")
        if base_ref is not None:
            self._require_cas_ref(base_ref, "base_artifact")

        document_contract: dict[str, Any] | None = None
        document_ref = request.get("document_contract_ref")
        if document_ref is not None:
            document_contract = self.load_contract_ref(document_ref, "document-contract.schema.json")
            if request["output_type"] != "formal_document":
                raise ValueError("document_contract_nonformal_forbidden")
            for name in ("content_contract_ref", "slot_schema_ref"):
                if document_contract[name] is not None:
                    self._require_cas_ref(document_contract[name], name.removesuffix("_ref"))

        parent_contract_ref = request.get("parent_output_contract_ref")
        if parent_contract_ref is not None:
            if parent is None:
                raise ValueError("parent_output_contract_without_parent")
            output_contract = self.load_contract_ref(parent_contract_ref, "output-contract.schema.json")
            expected = {
                "schema_version": "1.0",
                "output_type": parent["output_type"],
                "terminal_owner": OUTPUT_CONTRACT_OWNERS[parent["output_type"]],
                "document_contract_ref": parent["document_contract_ref"],
                "tool_whitelist_id": None,
            }
            if output_contract != expected:
                raise MatterConflictError("parent_output_contract_binding_mismatch")

        benchmark_ref = request.get("benchmark_execution_ref")
        if benchmark_ref is not None:
            benchmark = self.load_contract_ref(benchmark_ref, "benchmark-execution.schema.json")
            expected_document_type = document_contract["document_type"] if document_contract else None
            manifest_ref = request.get("materials_manifest_ref")
            expected_manifest_hash = manifest_ref[6:] if isinstance(manifest_ref, str) and manifest_ref.startswith("cas://") else None
            if (
                benchmark["work_mode"] != request["work_mode"]
                or benchmark["document_type"] != expected_document_type
                or benchmark["materials_manifest_ref"] != manifest_ref
                or benchmark["materials_manifest_hash"] != expected_manifest_hash
            ):
                raise MatterConflictError("benchmark_execution_binding_mismatch")

    def validate_request_business_refs(self, request: dict[str, Any]) -> None:
        parent: dict[str, Any] | None = None
        if request.get("work_mode") == "RECOVER_RUN":
            parent = self.run(str(request.get("resume_run_id")))
            if parent["matter_id"] != request.get("matter_id"):
                raise MatterConflictError("recover_parent_matter_mismatch")
            if (
                parent["output_type"] != request.get("output_type")
                or parent["document_contract_ref"] != request.get("document_contract_ref")
            ):
                raise MatterConflictError("recover_output_contract_mismatch")
        self._validate_run_business_refs(request, parent)

    def run(self, run_id: str) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(f"run_not_found:{run_id}")
            return dict(row)

    def load_contract_ref(self, reference: str, schema_filename: str, *, connection: sqlite3.Connection | None = None) -> dict[str, Any]:
        sha256 = self._require_cas_ref(reference, schema_filename.removesuffix(".schema.json"))
        # Core acceptance point: a contract ref the Core accepts is case-derived
        # and therefore dispatch-eligible (benchmark inputs are public).
        provenance = "PUBLIC_KNOWLEDGE" if schema_filename == "benchmark-execution.schema.json" else "DERIVED_AGENT_OUTPUT"
        if connection is not None:
            self._record_provenance_conn(connection, sha256, provenance)
        else:
            self.record_provenance(sha256, provenance)
        try:
            value = json.loads(self.cas.read_bytes(sha256).decode("utf-8", errors="strict"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"{schema_filename}:contract_json_invalid") from error
        if not isinstance(value, dict):
            raise ValueError(f"{schema_filename}:contract_object_required")
        validate_contract_payload(schema_filename, value)
        return value

    def _require_cas_ref(self, reference: Any, field: str) -> str:
        if not isinstance(reference, str) or not reference.startswith("cas://"):
            raise ValueError(f"{field}_ref_not_cas")
        sha256 = reference[6:]
        try:
            self.cas.verify(sha256)
        except (ValueError, OSError) as error:
            raise ValueError(f"{field}_ref_not_available") from error
        return sha256

    def nodes(self, run_id: str) -> list[dict[str, Any]]:
        with contextlib.closing(self._connect()) as connection:
            rows = connection.execute("SELECT * FROM graph_nodes WHERE run_id=? ORDER BY rowid", (run_id,)).fetchall()
        return [dict(row) for row in rows]

    def issue_ledger(self, matter_id: str) -> list[dict[str, Any]]:
        with contextlib.closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT issue_id,status,resolution_ref FROM issues WHERE matter_id=? ORDER BY issue_id",
                (matter_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def qc_receipt_hashes(self, run_id: str) -> list[str]:
        with contextlib.closing(self._connect()) as connection:
            return [str(row["receipt_id"]) for row in connection.execute(
                "SELECT receipt_id FROM qc_receipts WHERE run_id=? ORDER BY receipt_id", (run_id,),
            )]

    def _matter_has_facts(self, matter_id: str) -> bool:
        manifest = self._accepted_manifest_record(matter_id)
        return bool(manifest and manifest.get("usable_count", 0) > 0)

    def _accepted_manifest_record(self, matter_id: str) -> dict[str, Any] | None:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT receipt_json FROM provider_receipts WHERE matter_id=? "
                "AND operation IN ('MATERIAL_INGEST','REGISTER_SANITIZED_BUNDLE') "
                "AND outcome='PASS' ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (matter_id,),
            ).fetchone()
        return json.loads(row["receipt_json"]) if row else None

    def artifact_reuse_basis(self, reference: str | None) -> dict[str, str] | None:
        if not isinstance(reference, str) or not re.fullmatch(r"cas://[0-9a-f]{64}", reference):
            return None
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT scope,basis_hash FROM artifact_reuse_bases WHERE sha256=? "
                "ORDER BY created_at DESC,rowid DESC LIMIT 1",
                (reference[6:],),
            ).fetchone()
        return {"scope": row["scope"], "basis_hash": row["basis_hash"]} if row else None

    def record_node_reuse_basis(self, run_id: str, node_id: str, scope: str, basis_hash: str) -> None:
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO node_reuse_bases(run_id,node_id,scope,basis_hash,created_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(run_id,node_id) DO UPDATE SET scope=excluded.scope,basis_hash=excluded.basis_hash,created_at=excluded.created_at",
                (run_id, node_id, scope, basis_hash, _now()),
            )

    def _collect_node_input_facts(
        self, connection: sqlite3.Connection, run_id: str, node_id: str,
    ) -> dict[str, Any]:
        """Read the node row plus every matter-scoped fact the context needs."""
        node = connection.execute(
            "SELECT n.*,r.request_json,r.output_type,r.work_mode,r.interaction_mode,"
            "m.profile_ref,m.revision AS matter_revision,m.matter_id "
            "FROM graph_nodes n JOIN runs r USING(run_id) JOIN matters m ON m.matter_id=r.matter_id "
            "WHERE n.run_id=? AND n.node_id=?",
            (run_id, node_id),
        ).fetchone()
        if node is None:
            raise KeyError(f"node_not_found:{run_id}:{node_id}")
        dependencies = json.loads(node["depends_on_json"])
        dependency_results: list[dict[str, Any]] = []
        dependency_artifacts: list[str] = []
        for dependency in dependencies:
            result_row = connection.execute(
                "SELECT result_json FROM node_results WHERE run_id=? AND node_id=?",
                (run_id, dependency),
            ).fetchone()
            if result_row is not None:
                dependency_results.append(json.loads(result_row["result_json"]))
            dependency_artifacts.extend(
                f"cas://{row['sha256']}" for row in connection.execute(
                    "SELECT sha256 FROM artifact_links WHERE run_id=? AND node_id=? ORDER BY sha256",
                    (run_id, dependency),
                )
            )
        approved_task = None
        for plan_row in connection.execute(
            "SELECT source_items_json FROM task_plans "
            "WHERE source_run_id=? AND plan_kind='expansion' AND status='CONSUMED'",
            (run_id,),
        ):
            for item in json.loads(plan_row["source_items_json"]):
                if node_id.startswith(f"approved_task_{_hash(item)[:16]}_"):
                    approved_task = item
                    break
            if approved_task is not None:
                break
        issues = [dict(row) for row in connection.execute(
            "SELECT issue_id,question,impact_axis,status,source_refs_json,resolution_ref "
            "FROM issues WHERE matter_id=? ORDER BY issue_id", (node["matter_id"],),
        )]
        for issue in issues:
            issue["source_refs"] = json.loads(issue.pop("source_refs_json"))
        claims = [json.loads(row[0]) for row in connection.execute(
            "SELECT claim_json FROM claims WHERE matter_id=? ORDER BY claim_id", (node["matter_id"],),
        )]
        # Slice by the node's own issues (§15): a scoped node sees its issues
        # only. Claims carry no contractual issue binding, so they stay whole
        # — withholding them on a guessed mapping would lose substance.
        node_issue_ids = {str(value) for value in json.loads(node["issue_ids_json"] or "[]")}
        if node_issue_ids:
            issues = [issue for issue in issues if str(issue["issue_id"]) in node_issue_ids]
        defects = [json.loads(row[0]) for row in connection.execute(
            "SELECT defect_json FROM defects WHERE matter_id=? ORDER BY defect_id", (node["matter_id"],),
        )]
        return {
            "node": node, "dependencies": dependencies,
            "dependency_results": dependency_results,
            "dependency_artifacts": dependency_artifacts,
            "approved_task": approved_task, "issues": issues,
            "claims": claims, "defects": defects,
        }

    def _resolve_node_reuse(
        self, node: sqlite3.Row, run_id: str, node_id: str, request: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Compute the capability-scoped reuse basis and record it for the node."""
        scope = REUSE_SCOPE_BY_CAPABILITY.get(str(node["capability"]))
        if scope is None:
            return None
        basis_hash = ReuseBasis(self).compute(str(node["matter_id"]), run_id, scope)
        prior = self.artifact_reuse_basis(request.get("base_artifact_ref"))
        self.record_node_reuse_basis(run_id, node_id, scope, basis_hash)
        return {
            "scope": scope,
            "current_basis_hash": basis_hash,
            "prior_basis_hash": prior and prior["basis_hash"],
            "reusable": bool(prior and prior["scope"] == scope and prior["basis_hash"] == basis_hash),
        }

    def _collect_direct_business_refs(
        self, node: sqlite3.Row, request: dict[str, Any],
    ) -> list[str]:
        """Direct request/profile/contract/manifest references for the ticket."""
        direct_business_refs = [
            node["profile_ref"], request.get("materials_manifest_ref"), request.get("base_artifact_ref"),
            request.get("parent_output_contract_ref"), request.get("document_contract_ref"),
            request.get("benchmark_execution_ref"),
        ]
        document_ref = request.get("document_contract_ref")
        if document_ref is not None:
            document_contract = self.load_contract_ref(document_ref, "document-contract.schema.json")
            direct_business_refs.extend([
                document_contract.get("content_contract_ref"), document_contract.get("slot_schema_ref"),
            ])
        manifest_ref = request.get("materials_manifest_ref")
        if isinstance(manifest_ref, str) and re.fullmatch(r"cas://[0-9a-f]{64}", manifest_ref):
            try:
                manifest = json.loads(self.cas.read_bytes(manifest_ref[6:]).decode("utf-8", errors="strict"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise StoreCorruptionError("materials_manifest_json_invalid") from error
            if isinstance(manifest, dict):
                for segment in manifest.get("segments", []):
                    if isinstance(segment, dict) and segment.get("artifact_ref") is not None:
                        direct_business_refs.append(segment["artifact_ref"])
        return direct_business_refs

    def node_input_refs(self, run_id: str, node_id: str) -> list[str]:
        """Build one CAS-bound business context plus direct dependency outputs."""

        with contextlib.closing(self._connect()) as connection:
            facts = self._collect_node_input_facts(connection, run_id, node_id)
        node = facts["node"]
        dependencies = facts["dependencies"]
        dependency_results = facts["dependency_results"]
        dependency_artifacts = facts["dependency_artifacts"]
        approved_task = facts["approved_task"]
        issues = facts["issues"]
        claims = facts["claims"]
        defects = facts["defects"]

        dependency_result_refs = []
        for result in dependency_results:
            result_sha256 = str(self.cas.put_bytes(_canonical(result))["sha256"])
            self.record_provenance(result_sha256, "DERIVED_AGENT_OUTPUT")
            dependency_result_refs.append(f"cas://{result_sha256}")
        for reference in dependency_artifacts:
            self.cas.verify(reference[6:])
        request = json.loads(node["request_json"])
        self.validate_request_business_refs(request)
        self.verify_material_manifest_ref(request.get("materials_manifest_ref"), str(node["matter_id"]))
        reuse = self._resolve_node_reuse(node, run_id, node_id, request)
        context = {
            "schema_version": "1.0", "kind": "node_input_context",
            "run_id": run_id, "node_id": node_id,
            "run": {
                "work_mode": node["work_mode"], "output_type": node["output_type"],
                "interaction_mode": node["interaction_mode"],
                "request": request,
            },
            "matter": {
                "matter_id": node["matter_id"], "profile_ref": node["profile_ref"],
                "revision": node["matter_revision"], "issues": issues,
                "claims": claims, "defects": defects,
            },
            "node": {
                "node_type": node["node_type"], "capability": node["capability"],
                "issue_ids": json.loads(node["issue_ids_json"]),
                "required_outputs": json.loads(node["required_outputs_json"]),
                "dependencies": dependencies,
            },
            "approved_task": approved_task,
            "reuse": reuse,
            "dependency_result_refs": dependency_result_refs,
            "dependency_artifact_refs": dependency_artifacts,
        }
        context_sha256 = str(self.cas.put_bytes(_canonical(context))["sha256"])
        self.record_provenance(context_sha256, "DERIVED_AGENT_OUTPUT")
        context_ref = f"cas://{context_sha256}"
        direct_business_refs = self._collect_direct_business_refs(node, request)
        return list(dict.fromkeys([
            context_ref, *(reference for reference in direct_business_refs if reference is not None),
            *dependency_result_refs, *dependency_artifacts,
        ]))

    def artifact_refs_for_node_output(
        self, run_id: str, node_type: str, output_kind: str,
    ) -> set[str]:
        with contextlib.closing(self._connect()) as connection:
            return self._node_output_refs_tx(
                connection, run_id, node_type=node_type, output_kind=output_kind,
            )

    def delivery_projection_ref(self, run_id: str) -> str | None:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT projection_sha256 FROM delivery_projections WHERE run_id=?", (run_id,),
            ).fetchone()
        return f"cas://{row['projection_sha256']}" if row else None

    def manual_read(self, run_id: str, locator: dict[str, Any]) -> dict[str, Any] | None:
        locator_hash = _hash(locator)
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT node_id,locator_json,content_sha256 FROM manual_reads WHERE run_id=? AND locator_hash=?",
                (run_id, locator_hash),
            ).fetchone()
        if row is None:
            return None
        return {
            "node_id": row["node_id"], "locator": json.loads(row["locator_json"]),
            "content_ref": f"cas://{row['content_sha256']}",
        }

    def register_manual_read(
        self, run_id: str, node_id: str, locator: dict[str, Any], content_ref: str,
    ) -> dict[str, Any]:
        self._require_cas_ref(content_ref, "manual_content")
        locator_hash = _hash(locator)
        record = {"node_id": node_id, "locator": locator, "content_ref": content_ref}
        with self.transaction() as connection:
            node = connection.execute(
                "SELECT n.state,r.phase FROM graph_nodes n JOIN runs r USING(run_id) "
                "WHERE n.run_id=? AND n.node_id=?", (run_id, node_id),
            ).fetchone()
            if node is None:
                raise ValueError("manual_bundle_node_unknown")
            if node["state"] not in {"PENDING", "DISPATCHED"} or node["phase"] == "TERMINAL":
                raise ValueError("manual_bundle_read_phase_invalid")
            if connection.execute(
                "SELECT 1 FROM manual_bundles WHERE run_id=?", (run_id,),
            ).fetchone() is not None:
                raise ValueError("manual_bundle_frozen")
            existing = connection.execute(
                "SELECT node_id,locator_json,content_sha256 FROM manual_reads WHERE run_id=? AND locator_hash=?",
                (run_id, locator_hash),
            ).fetchone()
            if existing is not None:
                existing_record = {
                    "node_id": existing["node_id"], "locator": json.loads(existing["locator_json"]),
                    "content_ref": f"cas://{existing['content_sha256']}",
                }
                if existing_record["locator"] != locator or existing_record["content_ref"] != content_ref:
                    raise ValueError("manual_bundle_read_conflict")
                return {"read": existing_record, "reused": True}
            connection.execute(
                "INSERT INTO manual_reads(run_id,locator_hash,node_id,locator_json,content_sha256,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (run_id, locator_hash, node_id, _canonical(locator).decode("utf-8"), content_ref[6:], _now()),
            )
        return {"read": record, "reused": False}

    def manual_bundle_state(self, run_id: str) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            frozen = connection.execute(
                "SELECT bundle_hash FROM manual_bundles WHERE run_id=?", (run_id,),
            ).fetchone()
            reads = [
                {
                    "node_id": row["node_id"], "locator": json.loads(row["locator_json"]),
                    "content_ref": f"cas://{row['content_sha256']}",
                }
                for row in connection.execute(
                    "SELECT node_id,locator_json,content_sha256 FROM manual_reads "
                    "WHERE run_id=? ORDER BY locator_hash", (run_id,),
                )
            ]
        bundle_hash = _hash({"run_id": run_id, "reads": reads})
        if frozen is not None and frozen["bundle_hash"] != bundle_hash:
            raise StoreCorruptionError("manual_bundle_hash_mismatch")
        return {"run_id": run_id, "reads": reads, "bundle_hash": bundle_hash, "frozen": frozen is not None}

    @staticmethod
    def _run_ancestor_ids_tx(
        connection: sqlite3.Connection, run_id: str, matter_id: str,
    ) -> set[str]:
        ancestors: set[str] = set()
        current: str | None = run_id
        while current is not None:
            if current in ancestors:
                raise StoreCorruptionError("run_parent_cycle")
            row = connection.execute(
                "SELECT matter_id,parent_run_id FROM runs WHERE run_id=?", (current,),
            ).fetchone()
            if row is None:
                raise StoreCorruptionError(f"run_parent_missing:{current}")
            if row["matter_id"] != matter_id:
                raise StoreCorruptionError("run_parent_matter_mismatch")
            ancestors.add(current)
            current = str(row["parent_run_id"]) if row["parent_run_id"] is not None else None
        return ancestors

    def _defects_for_run_tx(
        self, connection: sqlite3.Connection, run_id: str, matter_id: str,
    ) -> list[tuple[dict[str, Any], str]]:
        ancestors = self._run_ancestor_ids_tx(connection, run_id, matter_id)
        defects: list[tuple[dict[str, Any], str]] = []
        for row in connection.execute(
            "SELECT defect_id,defect_json,record_hash FROM defects WHERE matter_id=? ORDER BY defect_id",
            (matter_id,),
        ):
            defect = json.loads(row["defect_json"])
            source_run_id = defect.get("source_run_id")
            source_node_id = defect.get("source_node_id")
            opened_at = defect.get("opened_at")
            if not all(isinstance(value, str) and value for value in (source_run_id, source_node_id, opened_at)):
                raise StoreCorruptionError(f"defect_origin_missing:{row['defect_id']}")
            try:
                opened = parse_utc(opened_at)
            except ValueError as error:
                raise StoreCorruptionError(f"defect_opened_at_invalid:{row['defect_id']}") from error
            if opened.tzinfo is None or connection.execute(
                "SELECT 1 FROM graph_nodes WHERE run_id=? AND node_id=?",
                (source_run_id, source_node_id),
            ).fetchone() is None:
                raise StoreCorruptionError(f"defect_origin_invalid:{row['defect_id']}")
            if source_run_id in ancestors:
                resolution_field = {
                    "FIXED": "fixed_by_run_id",
                    "ACCEPTED_GAP": "accepted_by_run_id",
                }.get(defect["status"])
                if resolution_field is not None:
                    resolution_run_id = defect.get(resolution_field)
                    if not isinstance(resolution_run_id, str) or not resolution_run_id:
                        raise StoreCorruptionError(f"defect_resolution_origin_missing:{row['defect_id']}")
                    resolution_ancestors = self._run_ancestor_ids_tx(
                        connection, resolution_run_id, matter_id,
                    )
                    if source_run_id not in resolution_ancestors:
                        raise StoreCorruptionError(f"defect_resolution_lineage_invalid:{row['defect_id']}")
                    if resolution_run_id not in ancestors:
                        defect = defect | {"status": "IN_REPAIR"}
                defects.append((defect, str(row["record_hash"])))
        return defects

    def defects_for_run(self, run_id: str) -> list[dict[str, Any]]:
        with contextlib.closing(self._connect()) as connection:
            run = connection.execute(
                "SELECT matter_id FROM runs WHERE run_id=?", (run_id,),
            ).fetchone()
            if run is None:
                raise KeyError(f"run_not_found:{run_id}")
            return [defect for defect, _ in self._defects_for_run_tx(
                connection, run_id, str(run["matter_id"]),
            )]

    @staticmethod
    def _cancelled_node_gaps_tx(
        connection: sqlite3.Connection, run: sqlite3.Row,
    ) -> list[str]:
        cancelled = connection.execute(
            "SELECT node_id,capability FROM graph_nodes WHERE run_id=? AND state='CANCELLED' ORDER BY rowid",
            (run["run_id"],),
        ).fetchall()
        if not cancelled:
            return []
        if run["deadline_at"] is None:
            raise ValueError("terminal_cancelled_node_not_authorized")
        deadline = parse_utc(run["deadline_at"])
        if deadline.tzinfo is None:
            raise StoreCorruptionError("deadline_cancellation_evidence_invalid")
        reserve_minutes = int(run["reserve_minutes"] or 15)
        authorized: set[str] = set()
        for row in connection.execute(
            "SELECT payload_json FROM activities WHERE run_id=? AND event_type='deadline_nodes_cancelled' ORDER BY sequence",
            (run["run_id"],),
        ):
            payload = json.loads(row["payload_json"])
            if not isinstance(payload, dict) or set(payload) != {
                "node_ids", "deadline_at", "reserve_minutes", "triggered_at",
            }:
                raise StoreCorruptionError("deadline_cancellation_evidence_invalid")
            try:
                triggered_at = parse_utc(payload["triggered_at"])
            except ValueError as error:
                raise StoreCorruptionError("deadline_cancellation_evidence_invalid") from error
            node_ids = payload["node_ids"]
            if (
                not isinstance(node_ids, list) or not node_ids
                or any(not isinstance(node_id, str) or not node_id for node_id in node_ids)
                or len(node_ids) != len(set(node_ids))
                or triggered_at.tzinfo is None
                or payload["deadline_at"] != run["deadline_at"]
                or payload["reserve_minutes"] != reserve_minutes
                or triggered_at < deadline - timedelta(minutes=reserve_minutes)
            ):
                raise StoreCorruptionError("deadline_cancellation_evidence_invalid")
            authorized.update(node_ids)
        for node in cancelled:
            if node["capability"] != "LEGAL_RESEARCH" or node["node_id"] not in authorized:
                raise ValueError("terminal_cancelled_node_not_authorized")
        return [f"cancelled_node:{node['node_id']}:deadline_reserve" for node in cancelled]

    def _authoritative_run_open_gaps_tx(
        self, connection: sqlite3.Connection, run: sqlite3.Row,
    ) -> list[str]:
        gaps: list[str] = []
        for row in connection.execute(
            "SELECT node_id,result_json FROM node_results WHERE run_id=? ORDER BY accepted_at,result_hash",
            (run["run_id"],),
        ):
            result = json.loads(row["result_json"])
            gaps.extend(f"{row['node_id']}:{gap}" for gap in result.get("open_gaps", []))
        gaps.extend(self._cancelled_node_gaps_tx(connection, run))
        gaps.extend(
            f"accepted_gap_defect:{defect['defect_id']}"
            for defect, _ in self._defects_for_run_tx(
                connection, str(run["run_id"]), str(run["matter_id"]),
            )
            if defect["status"] == "ACCEPTED_GAP"
        )
        return list(dict.fromkeys(gaps))

    def authoritative_run_open_gaps(self, run_id: str) -> list[str]:
        with contextlib.closing(self._connect()) as connection:
            run = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                raise KeyError(f"run_not_found:{run_id}")
            return self._authoritative_run_open_gaps_tx(connection, run)

    @staticmethod
    def _require_formal_legal_research_tx(
        connection: sqlite3.Connection, run: sqlite3.Row,
    ) -> None:
        if run["output_type"] != "formal_document":
            return
        rows = connection.execute(
            "SELECT n.state,r.result_json FROM graph_nodes n "
            "LEFT JOIN node_results r ON r.run_id=n.run_id AND r.node_id=n.node_id "
            "WHERE n.run_id=? AND n.capability='LEGAL_RESEARCH' ORDER BY n.rowid",
            (run["run_id"],),
        ).fetchall()
        if not rows or any(row["state"] != "RESULT_ACCEPTED" or row["result_json"] is None for row in rows):
            raise ValueError("formal_legal_research_not_accepted")
        if any(json.loads(row["result_json"]).get("open_gaps") for row in rows):
            raise ValueError("formal_legal_research_critical_gap")

    def require_formal_legal_research(self, run_id: str) -> None:
        with contextlib.closing(self._connect()) as connection:
            run = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                raise KeyError(f"run_not_found:{run_id}")
            self._require_formal_legal_research_tx(connection, run)

    def qc_receipts(self, run_id: str) -> list[dict[str, Any]]:
        with contextlib.closing(self._connect()) as connection:
            if connection.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone() is None:
                raise KeyError(f"run_not_found:{run_id}")
            rows = connection.execute(
                "SELECT receipt_json FROM qc_receipts WHERE run_id=? ORDER BY created_at,receipt_id",
                (run_id,),
            ).fetchall()
        return [json.loads(row["receipt_json"]) for row in rows]

    def terminal_result(self, run_id: str) -> dict[str, Any] | None:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT result_hash,result_json,document_receipt_json FROM terminal_results WHERE run_id=?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "result_hash": row["result_hash"], "terminal_result": json.loads(row["result_json"]),
            "document_receipt": json.loads(row["document_receipt_json"]) if row["document_receipt_json"] else None,
        }

    def _validate_node_result_shape(self, result: dict[str, Any], host_evidence_id: str) -> set[str]:
        """Static payload contract plus CAS verification of declared artifacts."""
        if not isinstance(result, dict) or set(result) != NODE_RESULT_FIELDS:
            raise ValueError("node_result_fields_not_closed")
        if FORBIDDEN_AGENT_KEYS & set(result):
            raise ValueError("node_result_authority_field_forbidden")
        if not host_evidence_id:
            raise ValueError("host_evidence_required")
        if result.get("schema_version") != "1.0" or not isinstance(result.get("payload"), dict):
            raise ValueError("node_result_schema_invalid")
        if (
            not isinstance(result.get("artifacts"), list)
            or not isinstance(result.get("outputs"), list)
            or not isinstance(result.get("claims"), list)
            or not isinstance(result.get("open_gaps"), list)
        ):
            raise ValueError("node_result_collection_invalid")
        verified_hashes: set[str] = set()
        for sha256 in result["artifacts"]:
            digest = str(sha256)
            self.cas.verify(digest)
            verified_hashes.add(digest)
        return verified_hashes

    def _require_dispatched_node_tx(
        self, connection: sqlite3.Connection, run_id: str,
        result: dict[str, Any], verified_hashes: set[str],
    ) -> tuple[sqlite3.Row, list[str]]:
        """Fetch the dispatched node and enforce the per-node result contract."""
        node = connection.execute(
            "SELECT n.*,r.matter_id,r.output_type,r.status AS run_status FROM graph_nodes n JOIN runs r USING(run_id) WHERE n.run_id=? AND n.node_id=?",
            (run_id, result["node_id"]),
        ).fetchone()
        if node is None:
            raise ValueError("node_result_unknown_node")
        validate_node_result(str(node["node_type"]), result)
        if node["state"] != "DISPATCHED":
            raise ValueError(f"node_result_state_invalid:{node['state']}")
        if result["role_id"] != node["role_id"] or result["role_contract_hash"] != node["role_contract_hash"]:
            raise ValueError("node_result_role_binding_invalid")
        if result["role_contract_hash"] != ROLE_CONTRACT_HASHES.get(result["role_id"]):
            raise ValueError("node_result_role_hash_invalid")
        required_outputs = json.loads(node["required_outputs_json"])
        declared_outputs = result["outputs"]
        output_kinds = [str(output["output_kind"]) for output in declared_outputs]
        if len(output_kinds) != len(set(output_kinds)) or set(output_kinds) != set(required_outputs):
            raise ValueError("node_result_required_outputs_mismatch")
        output_hashes = [str(output["artifact_sha256"]) for output in declared_outputs]
        for sha256 in output_hashes:
            if sha256 not in verified_hashes:
                self.cas.verify(sha256)
                verified_hashes.add(sha256)
        return node, output_hashes

    def _project_decision_brief(
        self, node: sqlite3.Row, run_id: str, declared_outputs: list[dict[str, Any]],
    ) -> tuple[str | None, str | None]:
        """Project the decision_brief basis; returns (projection, basis) hashes."""
        if not (node["output_type"] == "decision_brief" and node["node_type"] == "decision_strategy"):
            return None, None
        decision_basis_sha256 = next(
            str(output["artifact_sha256"])
            for output in declared_outputs
            if output["output_kind"] == "decision_strategy"
        )
        raw_basis = self.cas.read_bytes(decision_basis_sha256)
        try:
            decision_basis = json.loads(raw_basis.decode("utf-8", errors="strict"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("decision_basis_json_invalid") from error
        if raw_basis != _canonical(decision_basis):
            raise ValueError("decision_basis_not_canonical")
        if decision_basis.get("matter_id") != node["matter_id"] or decision_basis.get("run_id") != run_id:
            raise ValueError("decision_basis_run_binding_mismatch")
        projection = DeliveryProjection(decision_basis).project()
        if projection["projection_defects"]:
            defect_types = ",".join(sorted({
                str(defect["defect_type"]) for defect in projection["projection_defects"]
            }))
            raise ValueError(f"delivery_projection_defects:{defect_types}")
        projection_sha256 = str(self.cas.put_bytes(_canonical(projection))["sha256"])
        return projection_sha256, decision_basis_sha256

    def _require_bound_evidence_tx(
        self, connection: sqlite3.Connection, run_id: str, result: dict[str, Any],
        node: sqlite3.Row, result_hash: str, host_evidence_id: str,
        linked_hashes: list[str], verified_hashes: set[str],
    ) -> None:
        """Enforce host-evidence triangle binding and claim source readability."""
        evidence = connection.execute(
            "SELECT e.*,d.ticket_json FROM host_evidence e "
            "JOIN host_dispatches d ON d.dispatch_id=e.dispatch_id "
            "WHERE e.receipt_id=? AND e.state='EVIDENCE_READY'",
            (host_evidence_id,),
        ).fetchone()
        if evidence is None:
            raise ValueError("host_evidence_not_ready")
        expected = (
            run_id, node["node_id"], node["role_id"], node["role_contract_hash"], result_hash,
        )
        actual = (
            evidence["run_id"], evidence["node_id"], evidence["role_id"],
            evidence["contract_hash"], evidence["result_hash"],
        )
        if actual != expected:
            raise ValueError("host_evidence_binding_mismatch")
        ticket = json.loads(evidence["ticket_json"])
        readable_refs = set(ticket["input_refs"])
        current_result_refs = {
            f"cas://{sha256}" for sha256 in linked_hashes
        }
        for claim in result["claims"]:
            for reference in claim["source_refs"]:
                if (
                    not isinstance(reference, str)
                    or not re.fullmatch(r"cas://[0-9a-f]{64}", reference)
                    or reference not in readable_refs | current_result_refs
                ):
                    raise ValueError("claim_source_ref_not_readable")
                claim_ref_hash = reference[6:]
                if claim_ref_hash not in verified_hashes:
                    self.cas.verify(claim_ref_hash)
                    verified_hashes.add(claim_ref_hash)

    def apply_node_result_to_matter(
        self,
        run_id: str,
        result: dict[str, Any],
        *,
        host_evidence_id: str,
        fault_injector: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        payload = result["payload"]
        verified_hashes = self._validate_node_result_shape(result, host_evidence_id)
        result_hash = _hash(result)
        with self.transaction() as connection:
            node, output_hashes = self._require_dispatched_node_tx(connection, run_id, result, verified_hashes)
            declared_outputs = result["outputs"]
            projection_sha256, decision_basis_sha256 = self._project_decision_brief(
                node, run_id, declared_outputs,
            )
            linked_hashes = list(dict.fromkeys([
                *result["artifacts"], *output_hashes,
                *([projection_sha256] if projection_sha256 is not None else []),
            ]))
            self._require_bound_evidence_tx(
                connection, run_id, result, node, result_hash, host_evidence_id,
                linked_hashes, verified_hashes,
            )
            if fault_injector:
                fault_injector("after_begin")
            matter_id = node["matter_id"]
            for claim in result["claims"]:
                self._apply_claim(connection, matter_id, claim)
            # H-05: the P04 evidence-aggregation invariants are verified over
            # the matter's ACTUAL persisted claim set at the real revision
            # point, and the closed-field result is recorded in the same
            # transaction (no claim content, only counts and mirror names).
            aggregation = lmm_main_chain.check_claim_aggregation(
                [
                    row["claim_id"]
                    for row in connection.execute(
                        "SELECT claim_id FROM claims WHERE matter_id=? ORDER BY rowid",
                        (matter_id,),
                    )
                ]
            )
            if not aggregation["holds"]:
                raise StoreCorruptionError("claim_aggregation_invariant_violated")
            self._activity(connection, matter_id, run_id, "math_contract_check", {
                "check": aggregation["check"],
                "mirrors": aggregation["mirrors"],
                "claim_count": aggregation["claim_count"],
                "holds": True,
            })
            for issue in payload.get("issues", []):
                self._apply_issue(connection, matter_id, issue)
            defect_opened_at = [
                self._apply_defect(connection, matter_id, run_id, str(node["node_id"]), defect)
                for defect in payload.get("defects", [])
            ]
            for task in payload.get("proposed_tasks", []):
                self._apply_proposed_task(connection, matter_id, node["node_id"], task)
            reuse_basis = connection.execute(
                "SELECT scope,basis_hash FROM node_reuse_bases WHERE run_id=? AND node_id=?",
                (run_id, node["node_id"]),
            ).fetchone()
            for sha256 in linked_hashes:
                connection.execute(
                    "INSERT INTO artifact_links(run_id,node_id,sha256) VALUES(?,?,?)",
                    (run_id, node["node_id"], sha256),
                )
                if not connection.execute(
                    "SELECT 1 FROM cas_provenance WHERE sha256=?", (sha256,),
                ).fetchone():
                    connection.execute(
                        "INSERT INTO cas_provenance(sha256,provenance,recorded_at) VALUES(?,?,?)",
                        (sha256, "DERIVED_AGENT_OUTPUT", _now()),
                    )
                if reuse_basis is not None:
                    connection.execute(
                        "INSERT INTO artifact_reuse_bases(sha256,run_id,node_id,scope,basis_hash,created_at) VALUES(?,?,?,?,?,?)",
                        (sha256, run_id, node["node_id"], reuse_basis["scope"], reuse_basis["basis_hash"], _now()),
                    )
            if projection_sha256 is not None and decision_basis_sha256 is not None:
                connection.execute(
                    "INSERT INTO delivery_projections(run_id,node_id,decision_basis_sha256,projection_sha256,created_at) VALUES(?,?,?,?,?)",
                    (run_id, node["node_id"], decision_basis_sha256, projection_sha256, _now()),
                )
            accepted_at = datetime.now(UTC)
            if defect_opened_at:
                latest_opened_at = max(datetime.fromisoformat(value) for value in defect_opened_at)
                if accepted_at <= latest_opened_at:
                    accepted_at = latest_opened_at + timedelta(microseconds=1)
            connection.execute(
                "INSERT INTO node_results(result_hash,run_id,node_id,role_id,result_json,acceptance_mode,host_evidence_id,accepted_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    result_hash, run_id, node["node_id"], node["role_id"],
                    _canonical(result).decode("utf-8"), "host_evidence", host_evidence_id,
                    accepted_at.isoformat(),
                ),
            )
            connection.execute(
                "UPDATE graph_nodes SET state='RESULT_ACCEPTED',accepted_result_hash=? WHERE run_id=? AND node_id=?",
                (result_hash, run_id, node["node_id"]),
            )
            connection.execute("UPDATE host_evidence SET state='CONSUMED' WHERE receipt_id=?", (host_evidence_id,))
            connection.execute(
                "UPDATE host_dispatches SET state='ACCEPTED',updated_at=? WHERE dispatch_id=(SELECT dispatch_id FROM host_evidence WHERE receipt_id=?)",
                (_now(), host_evidence_id),
            )
            connection.execute("UPDATE matters SET revision=revision+1,updated_at=? WHERE matter_id=?", (_now(), matter_id))
            self._activity(connection, matter_id, run_id, "node_result_applied", {"node_id": node["node_id"], "result_hash": result_hash})
            task_plan = self._propose_expansion_task_plan_tx(connection, run_id)
            if fault_injector:
                fault_injector("after_task_plan")
            if fault_injector:
                fault_injector("before_commit")
        response = {
            "schema_version": "1.0", "run_id": run_id, "node_id": result["node_id"],
            "result_hash": result_hash, "accepted": True,
        }
        if task_plan is not None:
            response["task_plan"] = task_plan
        if projection_sha256 is not None:
            response["delivery_projection_ref"] = f"cas://{projection_sha256}"
        return response

    def advance_round(self, run_id: str, *, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("advance_round_time_invalid")
        with self.transaction() as connection:
            run = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                raise KeyError(f"run_not_found:{run_id}")
            if run["status"] in {"TERMINAL", "CANCELLED"}:
                raise ValueError("run_not_active")
            if run["status"] == "WAITING_USER" or connection.execute(
                "SELECT 1 FROM task_plans WHERE source_run_id=? AND status='PENDING' LIMIT 1",
                (run_id,),
            ).fetchone() is not None:
                raise ValueError("task_plan_confirmation_required")
            fingerprint = self._progress_fingerprint(connection, run_id, run["matter_id"])
            no_progress = int(run["no_progress_rounds"]) + 1 if run["progress_fingerprint"] == fingerprint else 0
            phase = run["phase"]
            if run["deadline_at"]:
                deadline = datetime.fromisoformat(run["deadline_at"])
                if deadline.tzinfo is None:
                    raise StoreCorruptionError("run_deadline_timezone_invalid")
                reserve = timedelta(minutes=int(run["reserve_minutes"] or 15))
                if now >= deadline - reserve:
                    phase = "FINALIZATION"
                    cancelled_node_ids = [
                        str(row["node_id"])
                        for row in connection.execute(
                            "SELECT node_id FROM graph_nodes "
                            "WHERE run_id=? AND state='PENDING' AND capability='LEGAL_RESEARCH' ORDER BY rowid",
                            (run_id,),
                        )
                    ]
                    connection.execute(
                        "UPDATE graph_nodes SET state='CANCELLED' WHERE run_id=? AND state='PENDING' AND capability='LEGAL_RESEARCH'",
                        (run_id,),
                    )
                    if cancelled_node_ids:
                        self._activity(connection, run["matter_id"], run_id, "deadline_nodes_cancelled", {
                            "node_ids": cancelled_node_ids,
                            "deadline_at": run["deadline_at"],
                            "reserve_minutes": int(run["reserve_minutes"] or 15),
                            "triggered_at": now.isoformat(),
                        })
            status = run["status"]
            states = [row[0] for row in connection.execute("SELECT state FROM graph_nodes WHERE run_id=?", (run_id,))]
            formal_research_cancelled = run["output_type"] == "formal_document" and connection.execute(
                "SELECT 1 FROM graph_nodes WHERE run_id=? AND capability='LEGAL_RESEARCH' AND state='CANCELLED' LIMIT 1",
                (run_id,),
            ).fetchone() is not None
            if formal_research_cancelled:
                status = "STALLED_RECOVERABLE"
                phase = "FINALIZATION"
            elif states and all(state in {"RESULT_ACCEPTED", "CANCELLED"} for state in states):
                status = "RUNNING"
                phase = "FINALIZATION"
            elif no_progress:
                # Repeated ineffective work is recorded, not punished: the
                # orchestrator sees the counter and decides; no hard stall.
                status = "RUNNING"
                self._activity(connection, run["matter_id"], run_id, "no_progress_round", {
                    "rounds": no_progress, "progress_fingerprint": fingerprint,
                })
            connection.execute(
                "UPDATE runs SET round_number=round_number+1,progress_fingerprint=?,no_progress_rounds=?,phase=?,status=?,updated_at=? WHERE run_id=?",
                (fingerprint, no_progress, phase, status, _now(), run_id),
            )
            self._activity(connection, run["matter_id"], run_id, "round_advanced", {"progress_fingerprint": fingerprint, "phase": phase, "status": status})
        return self.run(run_id)

    def recovery_fingerprint(
        self, parent: dict[str, Any], graph: CompiledGraph,
        *, parent_output_contract_ref: str | None = None,
    ) -> str:
        with contextlib.closing(self._connect()) as connection:
            attempts = [dict(row) for row in connection.execute(
                "SELECT issue_id,capability,count FROM attempt_counts WHERE matter_id=? ORDER BY issue_id,capability",
                (parent["matter_id"],),
            )]
            unresolved = [row[0] for row in connection.execute(
                "SELECT issue_id FROM issues WHERE matter_id=? AND status IN ('OPEN','BLOCKED') ORDER BY issue_id",
                (parent["matter_id"],),
            )]
        return _hash({
            "parent_run_id": parent["run_id"], "parent_graph_hash": parent["graph_hash"],
            "output_type": parent["output_type"], "document_contract_ref": parent["document_contract_ref"],
            "parent_output_contract_ref": parent_output_contract_ref,
            "unresolved_issue_ids": unresolved, "attempt_counts": attempts, "recovery_graph_hash": graph.graph_hash,
        })

    def integrity_check(self) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            rows = [row[0] for row in connection.execute("PRAGMA integrity_check")]
            foreign = [tuple(row) for row in connection.execute("PRAGMA foreign_key_check")]
            journal = connection.execute("PRAGMA journal_mode").fetchone()[0]
        cas = self.cas.audit()
        ok = rows == ["ok"] and not foreign and journal.lower() == "wal" and cas["ok"]
        return {"ok": ok, "integrity": rows, "foreign_key_errors": foreign, "journal_mode": journal, "cas": cas}

    def backup(self, destination: Path) -> dict[str, Any]:
        destination = destination.resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="lh-matter-backup-") as temporary_name:
            temporary = Path(temporary_name)
            snapshot = temporary / "matter-store.sqlite3"
            source = self._connect()
            target = sqlite3.connect(snapshot)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
            with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(snapshot, "matter-store.sqlite3")
                base = self.cas.root / "sha256"
                if base.is_dir():
                    for path in sorted(base.glob("*/*")):
                        if path.is_file():
                            self.cas.verify(path.name)
                            archive.write(path, f"artifacts/sha256/{path.parent.name}/{path.name}")
        return {"path": str(destination), "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(), "integrity": self.integrity_check()}

    @classmethod
    def restore(cls, backup: Path, target_root: Path) -> "MatterStore":
        backup = backup.resolve()
        target_root = target_root.resolve()
        if target_root.exists() and any(target_root.iterdir()):
            raise ValueError("restore_target_not_empty")
        target_root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(backup) as archive:
            for member in archive.infolist():
                resolved = (target_root / member.filename).resolve()
                if target_root != resolved and target_root not in resolved.parents:
                    raise ValueError("backup_path_escape")
            archive.extractall(target_root)
        database = target_root / "matter-store.sqlite3"
        core = target_root / "core"
        core.mkdir(parents=True, exist_ok=True)
        database.replace(core / "matter-store.sqlite3")
        try:
            store = cls(target_root)
            report = store.integrity_check()
        except (OSError, sqlite3.DatabaseError, zipfile.BadZipFile) as error:
            raise StoreCorruptionError("restored_store_corrupt") from error
        if not report["ok"]:
            raise StoreCorruptionError(f"restored_store_corrupt:{report}")
        return store

    def activities(self, *, matter_id: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        parameters: list[str] = []
        if matter_id:
            clauses.append("matter_id=?")
            parameters.append(matter_id)
        if run_id:
            clauses.append("run_id=?")
            parameters.append(run_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with contextlib.closing(self._connect()) as connection:
            rows = connection.execute(f"SELECT * FROM activities{where} ORDER BY sequence", parameters).fetchall()
        return [dict(row) | {"payload": json.loads(row["payload_json"])} for row in rows]

    def record_activity(
        self, event_type: str, payload: dict[str, Any], *,
        matter_id: str | None = None, run_id: str | None = None,
    ) -> None:
        with self.transaction() as connection:
            self._activity(connection, matter_id, run_id, event_type, payload)

    def record_observation(self, event: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(event, dict) or set(event) != OBSERVATION_FIELDS:
            raise ValueError("observation_fields_not_closed")
        if event["schema_version"] != "1.0" or event["event_code"] not in OBSERVATION_CODES:
            raise ValueError("observation_code_invalid")
        if event["outcome"] not in OBSERVATION_OUTCOMES or event["metric_name"] not in OBSERVATION_METRICS:
            raise ValueError("observation_metric_invalid")
        if not isinstance(event["metric_value"], int) or isinstance(event["metric_value"], bool) or event["metric_value"] < 0:
            raise ValueError("observation_metric_value_invalid")
        for field in ("event_id", "matter_id", "capability", "observed_at"):
            if not isinstance(event[field], str) or not event[field].strip():
                raise ValueError(f"observation_{field}_invalid")
        if event["run_id"] is not None and (not isinstance(event["run_id"], str) or not event["run_id"].strip()):
            raise ValueError("observation_run_id_invalid")
        event_hash = _hash(event)
        with self.transaction() as connection:
            existing = connection.execute("SELECT event_hash FROM observation_events WHERE event_id=?", (event["event_id"],)).fetchone()
            if existing:
                if existing[0] != event_hash:
                    raise MatterConflictError("observation_replay_conflict")
                return {"status": "ACCEPTED", "event_id": event["event_id"], "event_hash": event_hash, "replayed": True}
            connection.execute(
                "INSERT INTO observation_events(event_id,matter_id,run_id,event_code,event_hash,event_json,created_at) VALUES(?,?,?,?,?,?,?)",
                (event["event_id"], event["matter_id"], event["run_id"], event["event_code"], event_hash, _canonical(event).decode("utf-8"), _now()),
            )
            self._activity(connection, event["matter_id"], event["run_id"], "observation_recorded", {"event_id": event["event_id"], "event_hash": event_hash, "event_code": event["event_code"]})
        return {"status": "ACCEPTED", "event_id": event["event_id"], "event_hash": event_hash, "replayed": False}

    def export_observations(self) -> dict[str, Any]:
        connection = self._connect()
        try:
            rows = connection.execute("SELECT event_json,event_hash FROM observation_events ORDER BY created_at,event_id").fetchall()
        finally:
            connection.close()
        payload = b"".join(
            json.dumps({"event": json.loads(row["event_json"]), "event_hash": row["event_hash"]}, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n"
            for row in rows
        )
        destination = self.state_root / "observer/inbox/observations.jsonl"
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(".tmp")
        temporary.write_bytes(payload)
        os.replace(temporary, destination)
        exported_at = _now()
        with self.transaction() as connection:
            connection.execute("UPDATE observation_events SET exported_at=? WHERE exported_at IS NULL", (exported_at,))
            self._activity(connection, None, None, "observations_exported", {"count": len(rows), "sha256": hashlib.sha256(payload).hexdigest()})
        return {"status": "PASS", "count": len(rows), "path": str(destination), "sha256": hashlib.sha256(payload).hexdigest()}

    def import_improvement_proposal(self, proposal: dict[str, Any]) -> dict[str, Any]:
        fields = {"schema_version", "proposal_id", "based_on_event_hashes", "suggestion", "status", "created_at"}
        if not isinstance(proposal, dict) or set(proposal) != fields:
            raise ValueError("improvement_proposal_fields_not_closed")
        if proposal["schema_version"] != "1.0" or proposal["status"] != "PENDING_USER_DECISION":
            raise ValueError("improvement_proposal_status_invalid")
        hashes = proposal["based_on_event_hashes"]
        if not isinstance(hashes, list) or not hashes or len(set(hashes)) != len(hashes) or any(not isinstance(value, str) or len(value) != 64 for value in hashes):
            raise ValueError("improvement_proposal_evidence_invalid")
        suggestion = proposal["suggestion"]
        if not isinstance(suggestion, str) or not suggestion.strip() or len(suggestion) > 500:
            raise ValueError("improvement_proposal_suggestion_invalid")
        lowered = suggestion.lower()
        if any(marker in lowered for marker in ("git ", ".py", ".yaml", ".json", "rules/", "tools/", "agents/", "manuals/")):
            raise ValueError("improvement_proposal_repository_target_forbidden")
        proposal_hash = _hash(proposal)
        with self.transaction() as connection:
            placeholders = ",".join("?" for _ in hashes)
            found = connection.execute(f"SELECT COUNT(*) FROM observation_events WHERE event_hash IN ({placeholders})", tuple(hashes)).fetchone()[0]
            if int(found) != len(hashes):
                raise ValueError("improvement_proposal_observation_unknown")
            existing = connection.execute("SELECT proposal_hash FROM improvement_proposals WHERE proposal_id=?", (proposal["proposal_id"],)).fetchone()
            if existing:
                if existing[0] != proposal_hash:
                    raise MatterConflictError("improvement_proposal_replay_conflict")
                return {"status": "PENDING_USER_DECISION", "proposal_id": proposal["proposal_id"], "proposal_hash": proposal_hash, "replayed": True}
            connection.execute(
                "INSERT INTO improvement_proposals(proposal_id,proposal_hash,proposal_json,status,created_at) VALUES(?,?,?,?,?)",
                (proposal["proposal_id"], proposal_hash, _canonical(proposal).decode("utf-8"), "PENDING_USER_DECISION", _now()),
            )
            self._activity(connection, None, None, "improvement_proposal_imported", {"proposal_id": proposal["proposal_id"], "proposal_hash": proposal_hash})
        return {"status": "PENDING_USER_DECISION", "proposal_id": proposal["proposal_id"], "proposal_hash": proposal_hash, "replayed": False}

    def decide_improvement_proposal(self, decision: dict[str, Any]) -> dict[str, Any]:
        fields = {"schema_version", "proposal_id", "decision", "user_message_hash", "decided_at", "redirect_note"}
        if not isinstance(decision, dict) or set(decision) != fields or decision["schema_version"] != "1.0":
            raise ValueError("improvement_decision_fields_not_closed")
        statuses = {"ACCEPT": "ACCEPTED_FOR_ENGINEERING", "REJECT": "REJECTED", "REDIRECT": "REDIRECTED"}
        if decision["decision"] not in statuses or not re.fullmatch(r"[0-9a-f]{64}", str(decision["user_message_hash"])):
            raise ValueError("improvement_decision_invalid")
        if (decision["decision"] == "REDIRECT") != isinstance(decision["redirect_note"], str):
            raise ValueError("improvement_redirect_note_invalid")
        with self.transaction() as connection:
            row = connection.execute("SELECT status FROM improvement_proposals WHERE proposal_id=?", (decision["proposal_id"],)).fetchone()
            if row is None:
                raise KeyError("improvement_proposal_unknown")
            if row["status"] != "PENDING_USER_DECISION":
                raise MatterConflictError("improvement_proposal_already_decided")
            status = statuses[decision["decision"]]
            connection.execute(
                "UPDATE improvement_proposals SET status=?,user_message_hash=?,redirect_note=?,decided_at=? WHERE proposal_id=?",
                (status, decision["user_message_hash"], decision["redirect_note"], decision["decided_at"], decision["proposal_id"]),
            )
            self._activity(connection, None, None, "improvement_proposal_decided", {"proposal_id": decision["proposal_id"], "status": status})
        return {"status": status, "proposal_id": decision["proposal_id"], "behavior_changed": False}

    def record_provider_receipt(
        self, *, task_id: str, matter_id: str, operation: str, input_hash: str,
        artifact_hash: str, outcome: str, receipt: dict[str, Any],
    ) -> dict[str, Any]:
        if not task_id or not matter_id or outcome not in {"PASS", "CLOSED_BLOCK"}:
            raise ValueError("provider_receipt_identity_invalid")
        receipt_id = str(receipt.get("receipt_id") or receipt.get("manifest_id") or receipt.get("snapshot_id") or "")
        if not receipt_id:
            raise ValueError("provider_receipt_id_missing")
        # Core acceptance point for every provider artifact: classify its CAS
        # provenance once (existing records are never overwritten).
        receipt_provenance = {
            "MATERIAL_INGEST": "UNSANITIZED_LOCAL_ONLY",
            "REGISTER_SANITIZED_BUNDLE": "SANITIZED_SOURCE",
        }.get(operation, "PUBLIC_KNOWLEDGE")
        with self.transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM provider_receipts WHERE matter_id=? AND task_id=?",
                (matter_id, task_id),
            ).fetchone()
            if existing:
                if (
                    existing["operation"], existing["input_hash"], existing["artifact_hash"], existing["outcome"],
                ) != (operation, input_hash, artifact_hash, outcome):
                    raise MatterConflictError("provider_task_id_conflict")
                return dict(existing) | {"receipt": json.loads(existing["receipt_json"])}
            connection.execute(
                "INSERT INTO provider_receipts(receipt_id,task_id,matter_id,operation,input_hash,artifact_hash,outcome,receipt_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (receipt_id, task_id, matter_id, operation, input_hash, artifact_hash, outcome, _canonical(receipt).decode("utf-8"), _now()),
            )
            self._record_provenance_conn(connection, artifact_hash, receipt_provenance)
            self._activity(
                connection, matter_id, None, "provider_receipt_recorded",
                {"receipt_id": receipt_id, "task_id": task_id, "operation": operation, "outcome": outcome, "artifact_hash": artifact_hash},
            )
        return self.provider_receipt(matter_id, task_id)

    def provider_receipt(self, matter_id: str, task_id: str) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM provider_receipts WHERE matter_id=? AND task_id=?",
                (matter_id, task_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"provider_receipt_not_found:{matter_id}:{task_id}")
            return dict(row) | {"receipt": json.loads(row["receipt_json"])}

    def provider_receipt_by_artifact(self, artifact_hash: str) -> dict[str, Any]:
        self.cas.verify(artifact_hash)
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM provider_receipts WHERE artifact_hash=?", (artifact_hash,)
            ).fetchone()
            if row is None:
                raise KeyError(f"provider_artifact_not_accepted:{artifact_hash}")
        return dict(row) | {"receipt": json.loads(row["receipt_json"])}

    def knowledge_provider_handle(self, matter_id: str) -> str | None:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT artifact_hash FROM provider_receipts "
                "WHERE matter_id=? AND operation='KNOWLEDGE_QUERY' AND outcome='PASS' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (matter_id,),
            ).fetchone()
        if row is None:
            return None
        self.cas.verify(row["artifact_hash"])
        return f"cas://{row['artifact_hash']}"

    def verify_material_manifest_ref(self, reference: str | None, matter_id: str) -> None:
        if reference is None:
            return
        if not isinstance(reference, str) or not re.fullmatch(r"cas://[0-9a-f]{64}", reference):
            raise ValueError("materials_manifest_ref_not_cas")
        try:
            accepted = self.provider_receipt_by_artifact(reference[6:])
        except KeyError as error:
            raise ValueError("materials_manifest_ref_not_accepted_by_core") from error
        receipt = accepted["receipt"]
        if (
            accepted["operation"] not in {"MATERIAL_INGEST", "REGISTER_SANITIZED_BUNDLE"}
            or accepted["outcome"] != "PASS"
            or receipt.get("coverage_complete") is not True
        ):
            raise ValueError("materials_manifest_not_complete")
        if accepted["matter_id"] != matter_id or receipt.get("matter_id") != matter_id:
            raise ValueError("materials_manifest_matter_mismatch")

    def register_host_dispatch(self, dispatch: dict[str, Any]) -> None:
        required = {
            "dispatch_id", "run_id", "node_id", "role_id", "role_contract_hash", "ticket_hash",
            "leaf_policy_hash", "capability_lease_hash", "ticket", "expires_at",
        }
        if set(dispatch) != required:
            raise ValueError("host_dispatch_fields_not_closed")
        with self.transaction() as connection:
            node = connection.execute(
                "SELECT * FROM graph_nodes WHERE run_id=? AND node_id=?",
                (dispatch["run_id"], dispatch["node_id"]),
            ).fetchone()
            if node is None or node["state"] != "PENDING":
                raise ValueError("host_dispatch_node_not_pending")
            if (node["role_id"], node["role_contract_hash"]) != (
                dispatch["role_id"], dispatch["role_contract_hash"],
            ):
                raise ValueError("host_dispatch_role_binding_invalid")
            run = connection.execute("SELECT * FROM runs WHERE run_id=?", (dispatch["run_id"],)).fetchone()
            if run is None or run["status"] not in {"CREATED", "RUNNING"}:
                raise ValueError("host_dispatch_run_not_dispatchable")
            states = {row["node_id"]: row["state"] for row in connection.execute(
                "SELECT node_id,state FROM graph_nodes WHERE run_id=?", (dispatch["run_id"],)
            )}
            accepted_dependency_states = {"RESULT_ACCEPTED"}
            if run["phase"] == "FINALIZATION" and run["output_type"] != "formal_document":
                accepted_dependency_states.add("CANCELLED")
            if any(states.get(dependency) not in accepted_dependency_states for dependency in json.loads(node["depends_on_json"])):
                raise ValueError("host_dispatch_dependencies_not_ready")
            for issue_id in json.loads(node["issue_ids_json"]):
                # Attempt counts are recorded for reuse/review; there is no
                # arbitrary per-issue attempt cap (SPLIT-LOCAL-3 §3.2).
                connection.execute(
                    "INSERT INTO attempt_counts(matter_id,issue_id,capability,count) VALUES(?,?,?,1) ON CONFLICT(matter_id,issue_id,capability) DO UPDATE SET count=count+1",
                    (run["matter_id"], issue_id, node["capability"]),
                )
            connection.execute(
                "UPDATE graph_nodes SET state='DISPATCHED' WHERE run_id=? AND node_id=?",
                (dispatch["run_id"], dispatch["node_id"]),
            )
            connection.execute("UPDATE runs SET status='RUNNING',updated_at=? WHERE run_id=?", (_now(), dispatch["run_id"]))
            now = _now()
            connection.execute(
                "INSERT INTO host_dispatches(dispatch_id,run_id,node_id,role_id,role_contract_hash,ticket_hash,leaf_policy_hash,capability_lease_hash,ticket_json,state,expires_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?, 'DISPATCHED',?,?,?)",
                (
                    dispatch["dispatch_id"], dispatch["run_id"], dispatch["node_id"], dispatch["role_id"],
                    dispatch["role_contract_hash"], dispatch["ticket_hash"], dispatch["leaf_policy_hash"], dispatch["capability_lease_hash"],
                    _canonical(dispatch["ticket"]).decode("utf-8"), dispatch["expires_at"], now, now,
                ),
            )
            self._activity(connection, run["matter_id"], dispatch["run_id"], "host_dispatch_registered", {"dispatch_id": dispatch["dispatch_id"], "node_id": dispatch["node_id"]})

    def host_dispatch(self, dispatch_id: str) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM host_dispatches WHERE dispatch_id=?", (dispatch_id,)).fetchone()
            if row is None:
                raise KeyError(f"host_dispatch_not_found:{dispatch_id}")
            return dict(row) | {"ticket": json.loads(row["ticket_json"])}

    def host_evidence_for_dispatch(self, dispatch_id: str) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM host_evidence WHERE dispatch_id=? AND state='EVIDENCE_READY'",
                (dispatch_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"host_evidence_not_found:{dispatch_id}")
            return dict(row) | {"receipt": json.loads(row["receipt_json"])}

    def record_host_terminal(
        self, dispatch_id: str, events: list[tuple[str, dict[str, Any]]], *,
        terminal_state: str, child_session_id: str | None,
    ) -> dict[str, Any]:
        if terminal_state not in {"REJECTED", "CANCELLED", "TIMED_OUT"}:
            raise ValueError("host_terminal_state_invalid")
        with self.transaction() as connection:
            dispatch = connection.execute("SELECT * FROM host_dispatches WHERE dispatch_id=?", (dispatch_id,)).fetchone()
            if dispatch is None:
                raise ValueError("host_dispatch_terminal_state_invalid")
            if dispatch["state"] in {"REJECTED", "CANCELLED", "TIMED_OUT"}:
                if dispatch["state"] != terminal_state:
                    raise ValueError("host_dispatch_terminal_replay_conflict")
                recorded = connection.execute(
                    "SELECT event_hash FROM host_events WHERE dispatch_id=? ORDER BY sequence", (dispatch_id,),
                ).fetchall()
                if [row["event_hash"] for row in recorded] != [event_hash for event_hash, _ in events]:
                    raise ValueError("host_dispatch_terminal_replay_conflict")
                session = connection.execute(
                    "SELECT child_session_id,terminal_state FROM host_sessions WHERE dispatch_id=?", (dispatch_id,),
                ).fetchone()
                expected_session = (child_session_id, terminal_state) if child_session_id else None
                actual_session = (session["child_session_id"], session["terminal_state"]) if session else None
                if actual_session != expected_session:
                    raise ValueError("host_dispatch_terminal_replay_conflict")
                return {"node_state": "PENDING" if terminal_state in {"CANCELLED", "TIMED_OUT"} else "FAILED"}
            if dispatch["state"] != "DISPATCHED":
                raise ValueError("host_dispatch_terminal_state_invalid")
            self._insert_host_events(connection, dispatch_id, events)
            if child_session_id:
                connection.execute(
                    "INSERT INTO host_sessions(child_session_id,dispatch_id,role_id,terminal_state,recorded_at) VALUES(?,?,?,?,?)",
                    (child_session_id, dispatch_id, dispatch["role_id"], terminal_state, _now()),
                )
            connection.execute(
                "UPDATE host_dispatches SET state=?,updated_at=? WHERE dispatch_id=?",
                (terminal_state, _now(), dispatch_id),
            )
            attempts = int(connection.execute(
                "SELECT COUNT(*) FROM host_dispatches WHERE run_id=? AND node_id=?",
                (dispatch["run_id"], dispatch["node_id"]),
            ).fetchone()[0])
            retryable = terminal_state in {"CANCELLED", "TIMED_OUT"}
            node_state = "PENDING" if retryable else "FAILED"
            run_status = "RUNNING" if retryable else "STALLED_RECOVERABLE"
            updated = connection.execute(
                "UPDATE graph_nodes SET state=? WHERE run_id=? AND node_id=? AND state='DISPATCHED'",
                (node_state, dispatch["run_id"], dispatch["node_id"]),
            )
            if updated.rowcount != 1:
                raise StoreCorruptionError("host_terminal_node_transition_conflict")
            connection.execute(
                "UPDATE runs SET status=?,updated_at=? WHERE run_id=?",
                (run_status, _now(), dispatch["run_id"]),
            )
            run = connection.execute("SELECT matter_id FROM runs WHERE run_id=?", (dispatch["run_id"],)).fetchone()
            self._activity(connection, run["matter_id"], dispatch["run_id"], "host_dispatch_terminal", {
                "dispatch_id": dispatch_id, "node_id": dispatch["node_id"], "terminal_state": terminal_state,
                "node_state": node_state, "attempt": attempts,
            })
            return {"node_state": node_state, "run_status": run_status, "attempt": attempts}

    def seal_host_evidence(
        self, dispatch_id: str, events: list[tuple[str, dict[str, Any]]], receipt: dict[str, Any],
    ) -> None:
        with self.transaction() as connection:
            dispatch = connection.execute("SELECT * FROM host_dispatches WHERE dispatch_id=?", (dispatch_id,)).fetchone()
            if dispatch is None or dispatch["state"] != "DISPATCHED":
                raise ValueError("host_dispatch_evidence_state_invalid")
            self._insert_host_events(connection, dispatch_id, events)
            connection.execute(
                "INSERT INTO host_sessions(child_session_id,dispatch_id,role_id,terminal_state,recorded_at) VALUES(?,?,?,'EVIDENCE_READY',?)",
                (receipt["child_session_id"], dispatch_id, receipt["role_id"], _now()),
            )
            connection.execute(
                # Integrity-by-hash: the receipt's own canonical sha256 —
                # the same basis as every other local receipt.
                "INSERT INTO host_evidence(receipt_id,dispatch_id,run_id,node_id,role_id,contract_hash,ticket_hash,result_hash,transcript_hash,child_session_id,receipt_json,receipt_sha256,state,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'EVIDENCE_READY',?)",
                (
                    receipt["receipt_id"], dispatch_id, receipt["run_id"], receipt["node_id"], receipt["role_id"],
                    receipt["contract_hash"], receipt["ticket_hash"], receipt["result_hash"], receipt["transcript_hash"],
                    receipt["child_session_id"], _canonical(receipt).decode("utf-8"), _hash(receipt), _now(),
                ),
            )
            connection.execute(
                "UPDATE host_dispatches SET state='EVIDENCE_READY',updated_at=? WHERE dispatch_id=?",
                (_now(), dispatch_id),
            )

    @staticmethod
    def _insert_host_events(
        connection: sqlite3.Connection, dispatch_id: str, events: list[tuple[str, dict[str, Any]]],
    ) -> None:
        for event_hash, event in events:
            connection.execute(
                "INSERT INTO host_events(event_hash,dispatch_id,sequence,event_type,outcome,event_json,recorded_at) VALUES(?,?,?,?,?,?,?)",
                (event_hash, dispatch_id, event["sequence"], event["event_type"], event["outcome"], _canonical(event).decode("utf-8"), _now()),
            )

    @staticmethod
    def _activity(connection: sqlite3.Connection, matter_id: str | None, run_id: str | None, event_type: str, payload: dict[str, Any]) -> None:
        connection.execute(
            "INSERT INTO activities(matter_id,run_id,event_type,payload_json,created_at) VALUES(?,?,?,?,?)",
            (matter_id, run_id, event_type, _canonical(payload).decode("utf-8"), _now()),
        )

    @staticmethod
    def _insert_immutable_record(
        connection: sqlite3.Connection, table: str, matter_id: str, id_field: str,
        identifier: str, record_hash: str, statement: str, parameters: tuple[Any, ...],
    ) -> None:
        existing = connection.execute(
            f"SELECT record_hash FROM {table} WHERE matter_id=? AND {id_field}=?", (matter_id, identifier)
        ).fetchone()
        if existing:
            if existing[0] != record_hash:
                raise MatterConflictError(f"{table}_record_conflict:{identifier}")
            return
        connection.execute(statement, parameters)

    def _apply_claim(self, connection: sqlite3.Connection, matter_id: str, claim: dict[str, Any]) -> None:
        if not isinstance(claim, dict) or claim.get("schema_version") != "1.0" or not claim.get("claim_id"):
            raise ValueError("claim_invalid")
        record_hash = _hash(claim)
        self._insert_immutable_record(
            connection, "claims", matter_id, "claim_id", claim["claim_id"], record_hash,
            "INSERT INTO claims(matter_id,claim_id,claim_json,record_hash,updated_at) VALUES(?,?,?,?,?)",
            (matter_id, claim["claim_id"], _canonical(claim).decode("utf-8"), record_hash, _now()),
        )

    def _apply_issue(self, connection: sqlite3.Connection, matter_id: str, issue: dict[str, Any]) -> None:
        if not isinstance(issue, dict) or issue.get("schema_version") != "1.0" or issue.get("status") not in {"OPEN", "BLOCKED", "RESOLVED", "DEFERRED"}:
            raise ValueError("issue_invalid")
        normalized = {key: issue[key] for key in ("issue_id", "question", "impact_axis", "status", "source_refs", "resolution_ref")}
        record_hash = _hash(normalized)
        self._upsert_issue(connection, matter_id, normalized, record_hash)

    @staticmethod
    def _upsert_issue(
        connection: sqlite3.Connection, matter_id: str, issue: dict[str, Any], record_hash: str,
    ) -> None:
        existing = connection.execute(
            "SELECT status,record_hash FROM issues WHERE matter_id=? AND issue_id=?",
            (matter_id, issue["issue_id"]),
        ).fetchone()
        if existing and existing["record_hash"] == record_hash:
            return
        if existing and existing["status"] in {"RESOLVED", "DEFERRED"}:
            raise MatterConflictError(f"issue_terminal_transition_forbidden:{issue['issue_id']}")
        now = _now()
        if existing:
            connection.execute(
                "UPDATE issues SET question=?,impact_axis=?,status=?,source_refs_json=?,resolution_ref=?,record_hash=?,updated_at=? WHERE matter_id=? AND issue_id=?",
                (issue["question"], issue["impact_axis"], issue["status"], json.dumps(issue["source_refs"]), issue["resolution_ref"], record_hash, now, matter_id, issue["issue_id"]),
            )
            version = int(connection.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM issue_history WHERE matter_id=? AND issue_id=?",
                (matter_id, issue["issue_id"]),
            ).fetchone()[0])
        else:
            connection.execute(
                "INSERT INTO issues(matter_id,issue_id,question,impact_axis,status,source_refs_json,resolution_ref,record_hash,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (matter_id, issue["issue_id"], issue["question"], issue["impact_axis"], issue["status"], json.dumps(issue["source_refs"]), issue["resolution_ref"], record_hash, now),
            )
            version = 1
        connection.execute(
            "INSERT INTO issue_history(matter_id,issue_id,version,issue_json,record_hash,created_at) VALUES(?,?,?,?,?,?)",
            (matter_id, issue["issue_id"], version, _canonical(issue).decode("utf-8"), record_hash, now),
        )

    def _apply_defect(
        self,
        connection: sqlite3.Connection,
        matter_id: str,
        source_run_id: str,
        source_node_id: str,
        defect: dict[str, Any],
    ) -> str:
        if not isinstance(defect, dict) or defect.get("schema_version") != "1.0" or defect.get("status") != "OPEN":
            raise ValueError("agent_defect_must_be_open")
        opened_at = _now()
        authoritative_defect = defect | {
            "source_run_id": source_run_id,
            "source_node_id": source_node_id,
            "opened_at": opened_at,
        }
        record_hash = _hash(authoritative_defect)
        self._insert_immutable_record(
            connection, "defects", matter_id, "defect_id", defect["defect_id"], record_hash,
            "INSERT INTO defects(matter_id,defect_id,defect_json,record_hash,updated_at) VALUES(?,?,?,?,?)",
            (
                matter_id, defect["defect_id"], _canonical(authoritative_defect).decode("utf-8"),
                record_hash, opened_at,
            ),
        )
        connection.execute(
            "INSERT INTO defect_history(matter_id,defect_id,version,defect_json,record_hash,transition_actor,created_at) VALUES(?,?,?,?,?,'agent_open',?)",
            (
                matter_id, defect["defect_id"], 1,
                _canonical(authoritative_defect).decode("utf-8"), record_hash, opened_at,
            ),
        )
        return opened_at

    def defects(self, matter_id: str) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            return [
                json.loads(row[0])
                for row in connection.execute(
                    "SELECT defect_json FROM defects WHERE matter_id=? ORDER BY defect_id",
                    (matter_id,),
                )
            ]
        finally:
            connection.close()

    def _require_defect_run_lineage_tx(
        self,
        connection: sqlite3.Connection,
        defect: dict[str, Any],
        *,
        matter_id: str,
        run_id: str,
    ) -> None:
        source_run_id = defect.get("source_run_id")
        source_node_id = defect.get("source_node_id")
        opened_at = defect.get("opened_at")
        if not all(isinstance(value, str) and value for value in (source_run_id, source_node_id, opened_at)):
            raise StoreCorruptionError(f"defect_origin_missing:{defect.get('defect_id', 'unknown')}")
        if source_run_id not in self._run_ancestor_ids_tx(connection, run_id, matter_id):
            raise ValueError("defect_run_lineage_invalid")
        if connection.execute(
            "SELECT 1 FROM graph_nodes WHERE run_id=? AND node_id=?",
            (source_run_id, source_node_id),
        ).fetchone() is None:
            raise StoreCorruptionError(f"defect_origin_invalid:{defect.get('defect_id', 'unknown')}")

    def _verify_human_decision(self, receipt: dict[str, Any]) -> datetime:
        if not isinstance(receipt, dict) or set(receipt) != HUMAN_DECISION_FIELDS:
            raise ValueError("human_decision_fields_not_closed")
        validate_contract_payload("human-decision-receipt.schema.json", receipt)
        try:
            issued_at = parse_utc(receipt["issued_at"])
            expires_at = parse_utc(receipt["expires_at"])
        except (TypeError, ValueError) as error:
            raise ValueError("human_decision_time_invalid") from error
        now = datetime.now(UTC)
        if (
            issued_at.tzinfo is None or expires_at.tzinfo is None
            or not issued_at <= now < expires_at
            or expires_at <= issued_at
        ):
            raise ValueError("human_decision_outside_validity")
        return expires_at

    # ------------------------------------------------------------------
    # Sanitization binding + CAS provenance authority (unified v3 U6).
    # MatterStore is the single authority for bindings and provenance;
    # raw values, mappings, original paths and original filenames cannot be
    # represented in these closed records.
    # ------------------------------------------------------------------

    CAS_PROVENANCE_CLASSES = (
        "SANITIZED_SOURCE", "SANITIZED_STRUCTURED_OBJECT", "DERIVED_AGENT_OUTPUT",
        "PUBLIC_KNOWLEDGE", "PERSONAL_PACK", "QC_RECEIPT", "PRIVATE_FORBIDDEN", "UNSANITIZED_LOCAL_ONLY",
        "UNKNOWN",
    )

    # ------------------------------------------------------------------
    # Object revisions, dependency graph and recursive invalidation (§3.2.5)
    # ------------------------------------------------------------------

    def bump_object_revision(
        self, *, object_id: str, owner: str, kind: str, matter_id: str | None = None,
    ) -> int:
        """Create or advance the authoritative revision for a business object."""
        now = _now()
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT revision FROM object_revisions WHERE object_id=?", (object_id,),
            ).fetchone()
            if row is None:
                connection.execute(
                    """
                    INSERT INTO object_revisions(object_id, owner, kind, matter_id,
                        revision, state, ref_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 1, 'active', '{}', ?, ?)
                    """,
                    (object_id, owner, kind, matter_id, now, now),
                )
                return 1
            connection.execute(
                "UPDATE object_revisions SET revision=revision+1, updated_at=? WHERE object_id=?",
                (now, object_id),
            )
            return int(row["revision"]) + 1

    def object_revision(self, object_id: str) -> dict[str, Any] | None:
        row = self._query(
            "SELECT * FROM object_revisions WHERE object_id=?", (object_id,),
        )
        return None if row is None else dict(row)

    def record_dependency(
        self, *, dependent_ref: dict[str, Any], source_ref: dict[str, Any], relation: str,
    ) -> None:
        if relation not in {"uses", "quotes", "derived_from", "rendered_from", "approved_against"}:
            raise ValueError(f"dependency_relation_invalid:{relation}")
        with self.transaction() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO object_dependencies(
                  dependent_owner, dependent_id, dependent_version,
                  source_owner, source_id, source_version, relation, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (dependent_ref["owner"], dependent_ref["id"], str(dependent_ref["version"]),
                 source_ref["owner"], source_ref["id"], str(source_ref["version"]),
                 relation, _now()),
            )

    _INVALIDATION_CTE = """
        WITH RECURSIVE affected(owner, object_id, version) AS (
          SELECT dependent_owner, dependent_id, dependent_version
          FROM object_dependencies
          WHERE source_owner=? AND source_id=? AND source_version=?

          UNION

          SELECT d.dependent_owner, d.dependent_id, d.dependent_version
          FROM object_dependencies AS d
          JOIN affected AS a
            ON d.source_owner=a.owner
           AND d.source_id=a.object_id
           AND d.source_version=a.version
        )
        SELECT owner, object_id, version FROM affected
    """

    def invalidation_closure(
        self, *, source_owner: str, source_id: str, source_version: str,
    ) -> list[dict[str, Any]]:
        """Transitive dependents of a withdrawn object version (recursive CTE)."""
        with self.transaction() as connection:
            rows = connection.execute(
                self._INVALIDATION_CTE, (source_owner, source_id, str(source_version)),
            ).fetchall()
        return [dict(row) for row in rows]

    def invalidate_closure(
        self, *, source_ref: dict[str, Any], decision_ref: str,
    ) -> dict[str, Any]:
        connection = self._connect()
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("BEGIN IMMEDIATE")
            result = self.invalidate_closure_tx(
                connection, source_ref=source_ref, decision_ref=decision_ref,
            )
            connection.execute("COMMIT")
            return result
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def invalidate_closure_tx(
        self, connection: sqlite3.Connection, *, source_ref: dict[str, Any],
        decision_ref: str,
    ) -> dict[str, Any]:
        """Withdrawal closure (§3.2.5) inside a caller-owned transaction: mark
        dependents invalidated, keep bytes and history, open recheck tasks,
        cancel unsent derived reminders. Never deletes unrelated indexes,
        other facts, actual time, old bills or historical formal deliveries."""
        now = _now()
        affected: list[dict[str, Any]] = []
        rechecks: list[str] = []
        cancelled_reminders = 0
        if True:  # body operates on the caller-owned connection
            rows = connection.execute(
                self._INVALIDATION_CTE,
                (source_ref["owner"], source_ref["id"], str(source_ref["version"])),
            ).fetchall()
            for row in rows:
                affected.append(dict(row))
                connection.execute(
                    """
                    UPDATE object_revisions SET state='invalidated', updated_at=?
                    WHERE owner=? AND object_id=? AND revision=?
                    """,
                    (now, row["owner"], row["object_id"], int(row["version"])),
                )
                owner_row = connection.execute(
                    "SELECT matter_id FROM object_revisions WHERE object_id=?",
                    (row["object_id"],),
                ).fetchone()
                matter_of_object = owner_row["matter_id"] if owner_row else None
                if matter_of_object and connection.execute(
                    "SELECT 1 FROM matters WHERE matter_id=?", (matter_of_object,),
                ).fetchone() is not None:
                    task_id = f"recheck-{row['object_id']}-v{row['version']}"
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO proposed_tasks(
                          matter_id, task_id, description, status, source_node_id, created_at)
                        VALUES (?, ?, ?, 'proposed_task', 'invalidation', ?)
                        """,
                        (matter_of_object, task_id,
                         f"重核：来源 {source_ref['id']} v{source_ref['version']} 撤回后失效", now),
                    )
                    rechecks.append(task_id)
            affected_ids = [row["object_id"] for row in rows]
            if affected_ids:
                placeholders = ",".join("?" for _ in affected_ids)
                cursor = connection.execute(
                    f"""
                    UPDATE reminders SET state='cancelled', reminder_json=json_set(
                        reminder_json, '$.cancelReason', 'source_withdrawn')
                    WHERE state='pending' AND task_id IN ({placeholders})
                    """,
                    affected_ids,
                )
                cancelled_reminders = cursor.rowcount
            connection.execute(
                "INSERT INTO change_events(matter_id, kind, ref_json, recorded_at)"
                " VALUES (?, 'dependency_closure_invalidated', ?, ?)",
                (source_ref.get("matterId"),
                 json.dumps({"sourceRef": source_ref, "decisionRef": decision_ref,
                             "affected": affected}, ensure_ascii=False),
                 now),
            )
        return {
            "invalidated": affected,
            "recheckTasks": rechecks,
            "cancelledReminders": cancelled_reminders,
        }

    def require_dependencies_active(
        self, *, dependent_owner: str, dependent_id: str, dependent_version: str,
    ) -> None:
        """Re-consumption guard: a formal/derived object may not be committed
        while any of its recorded source dependencies is invalidated."""
        row = self._query(
            """
            SELECT o.object_id, o.state FROM object_dependencies d
            JOIN object_revisions o
              ON o.owner=d.source_owner AND o.object_id=d.source_id
             AND o.revision=CAST(d.source_version AS INTEGER)
            WHERE d.dependent_owner=? AND d.dependent_id=? AND d.dependent_version=?
              AND o.state='invalidated'
            """,
            (dependent_owner, dependent_id, str(dependent_version)),
        )
        if row is not None:
            raise MatterConflictError(
                f"dependency_invalidated:{row['object_id']}"
            )

    def record_provenance(self, sha256: str, provenance: str) -> None:
        if provenance not in self.CAS_PROVENANCE_CLASSES:
            raise ValueError(f"cas_provenance_invalid:{provenance}")
        if len(sha256) != 64 or any(ch not in "0123456789abcdef" for ch in sha256):
            raise ValueError("cas_sha256_invalid")
        with self.transaction() as connection:
            self._record_provenance_conn(connection, sha256, provenance)

    def _record_provenance_conn(self, connection: sqlite3.Connection, sha256: str, provenance: str) -> None:
        connection.execute(
            "INSERT INTO cas_provenance(sha256,provenance,recorded_at) VALUES(?,?,?) "
            "ON CONFLICT(sha256) DO NOTHING",
            (sha256, provenance, _now()),
        )

    def provenance_of(self, reference: str) -> str | None:
        """Resolve CAS provenance for a cas://<64hex> ref; None for opaque handles."""
        if not reference.startswith("cas://"):
            return None
        digest = reference[len("cas://"):].lower()
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            return None
        row = self._query(
            "SELECT provenance FROM cas_provenance WHERE sha256=?", (digest,),
        )
        return str(row["provenance"]) if row else "UNKNOWN"

    def register_sanitization_binding(self, record: dict[str, Any]) -> dict[str, Any]:
        required = {
            "schema_version", "binding_id", "matter_id", "receipt_id", "provider_id",
            "provider_version", "provider_build_digest", "signer_key_id", "profile_id",
            "scope", "sanitized_bundle_hash", "materials_manifest_ref", "matter_profile_ref",
            "structured_object_refs", "review_status", "invariant_hash", "registered_at",
            "expires_at", "status",
        }
        if set(record) != required:
            raise MatterConflictError("sanitization_binding_fields_not_closed")
        binding_hash = _hash(record)
        now = _now()
        with self.transaction() as connection:
            existing = connection.execute(
                "SELECT binding_hash,status FROM sanitization_bindings WHERE binding_id=?",
                (record["binding_id"],),
            ).fetchone()
            if existing is not None:
                if existing["binding_hash"] != binding_hash:
                    raise MatterConflictError("sanitization_binding_replay_conflict")
                if existing["status"] == "REVOKED":
                    raise MatterConflictError("sanitization_binding_revoked")
                return {"status": existing["status"], "binding_id": record["binding_id"], "replayed": True}
            connection.execute(
                "INSERT INTO sanitization_bindings(binding_id,matter_id,binding_hash,binding_json,status,registered_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                (record["binding_id"], record["matter_id"], binding_hash,
                 _canonical(record).decode("utf-8"), record["status"], now, now),
            )
            connection.execute(
                "INSERT INTO sanitization_binding_history(binding_id,status,reason,recorded_at) VALUES(?,?,?,?)",
                (record["binding_id"], record["status"], "registered", now),
            )
        return {"status": record["status"], "binding_id": record["binding_id"], "replayed": False}

    def sanitization_binding(self, binding_id: str) -> dict[str, Any]:
        row = self._query(
            "SELECT binding_json,status FROM sanitization_bindings WHERE binding_id=?", (binding_id,),
        )
        if row is None:
            raise KeyError(f"sanitization_binding_missing:{binding_id}")
        return json.loads(str(row["binding_json"]))

    def active_sanitization_binding(self, matter_id: str) -> dict[str, Any] | None:
        row = self._query(
            "SELECT binding_json FROM sanitization_bindings WHERE matter_id=? AND status='ACTIVE' "
            "ORDER BY registered_at DESC LIMIT 1", (matter_id,),
        )
        return json.loads(str(row["binding_json"])) if row else None

    def revoke_sanitization_binding(self, binding_id: str, reason: str) -> dict[str, Any]:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT status FROM sanitization_bindings WHERE binding_id=?", (binding_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"sanitization_binding_missing:{binding_id}")
            if row["status"] == "REVOKED":
                return {"status": "REVOKED", "binding_id": binding_id, "replayed": True}
            now = _now()
            connection.execute(
                "UPDATE sanitization_bindings SET status='REVOKED',updated_at=? WHERE binding_id=?",
                (now, binding_id),
            )
            connection.execute(
                "INSERT INTO sanitization_binding_history(binding_id,status,reason,recorded_at) VALUES(?,?,?,?)",
                (binding_id, "REVOKED", reason, now),
            )
        return {"status": "REVOKED", "binding_id": binding_id, "replayed": False}

    # ------------------------------------------------------------------
    # Runtime-neutral aliases (unified v3 U2). Physical tables stay unchanged;
    # these names let the LHRP Core read/write the single state authority
    # without host vocabulary. They are direct delegates, not a second store.
    # ------------------------------------------------------------------

    def _query(self, sql: str, parameters: tuple) -> Any:
        with self.transaction() as connection:
            return connection.execute(sql, parameters).fetchone()

    def register_dispatch(self, dispatch: dict[str, Any]) -> dict[str, Any]:
        return self.register_host_dispatch(dispatch)

    def dispatch(self, dispatch_id: str) -> dict[str, Any]:
        return self.host_dispatch(dispatch_id)

    def evidence_for_dispatch(self, dispatch_id: str) -> dict[str, Any]:
        return self.host_evidence_for_dispatch(dispatch_id)

    def seal_evidence(
        self, dispatch_id: str, events: list[tuple[str, dict[str, Any]]], receipt: dict[str, Any],
    ) -> None:
        self.seal_host_evidence(dispatch_id, events, receipt)

    def record_terminal(
        self, dispatch_id: str, events: list[tuple[str, dict[str, Any]]], *,
        terminal_state: str, child_session_id: str | None,
    ) -> dict[str, Any]:
        return self.record_host_terminal(
            dispatch_id, events, terminal_state=terminal_state, child_session_id=child_session_id,
        )

    def apply_node_result(
        self, run_id: str, result: dict[str, Any], *, host_evidence_id: str,
    ) -> dict[str, Any]:
        return self.apply_node_result_to_matter(run_id, result, host_evidence_id=host_evidence_id)

    def record_human_decision(self, receipt: dict[str, Any]) -> dict[str, Any]:
        """Accept one authenticated host receipt into the authoritative decision queue."""

        expires_at = self._verify_human_decision(receipt)
        receipt_hash = _hash(receipt)
        now = _now()
        with self.transaction() as connection:
            existing = connection.execute(
                "SELECT receipt_hash,state FROM human_decision_receipts WHERE receipt_id=?",
                (receipt["receipt_id"],),
            ).fetchone()
            if existing is not None:
                if existing["receipt_hash"] != receipt_hash:
                    raise MatterConflictError("human_decision_receipt_replay_conflict")
                if existing["state"] == "CONSUMED":
                    raise MatterConflictError("human_decision_already_consumed")
                return {
                    "status": "ACCEPTED", "decision_ref": f"decision://{receipt['receipt_id']}",
                    "replayed": True,
                }
            replay = connection.execute(
                "SELECT receipt_id FROM human_decision_receipts WHERE nonce=? OR receipt_hash=?",
                (receipt["nonce"], receipt_hash),
            ).fetchone()
            if replay is not None:
                raise MatterConflictError("human_decision_receipt_replay_conflict")
            run = connection.execute(
                "SELECT matter_id,status FROM runs WHERE run_id=?", (receipt["run_id"],),
            ).fetchone()
            if run is None or run["matter_id"] != receipt["matter_id"]:
                raise ValueError("human_decision_run_binding_invalid")
            if run["status"] in {"TERMINAL", "CANCELLED"}:
                raise ValueError("human_decision_run_terminal")
            defect_row = connection.execute(
                "SELECT defect_json FROM defects WHERE matter_id=? AND defect_id=?",
                (receipt["matter_id"], receipt["defect_id"]),
            ).fetchone()
            if defect_row is None:
                raise ValueError("human_decision_defect_binding_invalid")
            defect = json.loads(defect_row["defect_json"])
            if defect.get("severity") != "NOTE" or defect.get("status") not in {"OPEN", "IN_REPAIR"}:
                raise ValueError("human_decision_defect_not_eligible")
            self._require_defect_run_lineage_tx(
                connection, defect, matter_id=receipt["matter_id"], run_id=receipt["run_id"],
            )
            connection.execute(
                "INSERT INTO human_decision_receipts(receipt_id,matter_id,run_id,defect_id,decision,nonce,receipt_hash,receipt_json,state,expires_at,consumed_at,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,'READY',?,NULL,?)",
                (
                    receipt["receipt_id"], receipt["matter_id"], receipt["run_id"],
                    receipt["defect_id"], receipt["decision"], receipt["nonce"], receipt_hash,
                    _canonical(receipt).decode("utf-8"), expires_at.isoformat(), now,
                ),
            )
            self._activity(connection, receipt["matter_id"], receipt["run_id"], "human_decision_recorded", {
                "receipt_id": receipt["receipt_id"], "defect_id": receipt["defect_id"],
                "decision": receipt["decision"], "receipt_hash": receipt_hash,
            })
        return {
            "status": "ACCEPTED", "decision_ref": f"decision://{receipt['receipt_id']}",
            "replayed": False,
        }

    def _consume_human_decision_tx(
        self,
        connection: sqlite3.Connection,
        *,
        decision_ref: str,
        matter_id: str,
        run_id: str,
        defect_id: str,
        decision: str,
    ) -> dict[str, Any]:
        if not isinstance(decision_ref, str) or not decision_ref.startswith("decision://"):
            raise ValueError("accepted_gap_decision_required")
        receipt_id = decision_ref.removeprefix("decision://")
        if not receipt_id:
            raise ValueError("accepted_gap_decision_required")
        row = connection.execute(
            "SELECT * FROM human_decision_receipts WHERE receipt_id=?", (receipt_id,),
        ).fetchone()
        if row is None:
            raise ValueError("human_decision_receipt_unknown")
        if row["state"] != "READY":
            raise MatterConflictError("human_decision_already_consumed")
        receipt = json.loads(row["receipt_json"])
        if row["receipt_hash"] != _hash(receipt):
            raise StoreCorruptionError("human_decision_receipt_hash_mismatch")
        self._verify_human_decision(receipt)
        if (
            receipt["matter_id"], receipt["run_id"], receipt["defect_id"], receipt["decision"]
        ) != (matter_id, run_id, defect_id, decision):
            raise ValueError("human_decision_binding_mismatch")
        defect_row = connection.execute(
            "SELECT defect_json FROM defects WHERE matter_id=? AND defect_id=?",
            (matter_id, defect_id),
        ).fetchone()
        if defect_row is None:
            raise ValueError("human_decision_defect_binding_invalid")
        self._require_defect_run_lineage_tx(
            connection, json.loads(defect_row["defect_json"]), matter_id=matter_id, run_id=run_id,
        )
        updated = connection.execute(
            "UPDATE human_decision_receipts SET state='CONSUMED',consumed_at=? "
            "WHERE receipt_id=? AND state='READY'",
            (_now(), receipt_id),
        )
        if updated.rowcount != 1:
            raise MatterConflictError("human_decision_already_consumed")
        return receipt

    def transition_defect(
        self,
        matter_id: str,
        defect_id: str,
        target_status: str,
        *,
        actor: str,
        fix_artifact_ref: str | None = None,
        evidence_refs: list[str] | None = None,
        run_id: str | None = None,
        decision_ref: str | None = None,
    ) -> dict[str, Any]:
        """Core-only defect transition with immutable history and proof for FIXED."""

        if target_status not in {"IN_REPAIR", "FIXED", "ACCEPTED_GAP"}:
            raise ValueError("defect_target_status_invalid")
        if not actor:
            raise ValueError("defect_transition_actor_required")
        evidence_refs = evidence_refs or []
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT defect_json FROM defects WHERE matter_id=? AND defect_id=?",
                (matter_id, defect_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"defect_not_found:{defect_id}")
            defect = json.loads(row[0])
            allowed = {
                "OPEN": {"IN_REPAIR", "ACCEPTED_GAP"},
                "IN_REPAIR": {"FIXED", "ACCEPTED_GAP"},
                "FIXED": set(),
                "ACCEPTED_GAP": set(),
            }
            if target_status not in allowed.get(defect["status"], set()):
                raise MatterConflictError(
                    f"defect_transition_forbidden:{defect['status']}->{target_status}"
                )
            if target_status == "ACCEPTED_GAP" and defect["severity"] != "NOTE":
                raise ValueError("hard_defect_accepted_gap_forbidden")
            if target_status == "ACCEPTED_GAP":
                if not run_id or not decision_ref:
                    raise ValueError("accepted_gap_decision_required")
                self._consume_human_decision_tx(
                    connection,
                    decision_ref=decision_ref,
                    matter_id=matter_id,
                    run_id=run_id,
                    defect_id=defect_id,
                    decision="ACCEPTED_GAP",
                )
                defect["accepted_by_run_id"] = run_id
                defect["accepted_at"] = _now()
            elif decision_ref is not None:
                raise ValueError("defect_decision_unexpected")
            if target_status == "FIXED":
                self._apply_defect_fix_tx(
                    connection, matter_id=matter_id, defect_id=defect_id, defect=defect,
                    run_id=run_id, fix_artifact_ref=fix_artifact_ref,
                    evidence_refs=evidence_refs,
                )
            elif target_status == "IN_REPAIR" and run_id is not None:
                raise ValueError("defect_repair_run_unexpected")
            defect["status"] = target_status
            record_hash = _hash(defect)
            now = _now()
            connection.execute(
                "UPDATE defects SET defect_json=?,record_hash=?,updated_at=? WHERE matter_id=? AND defect_id=?",
                (_canonical(defect).decode("utf-8"), record_hash, now, matter_id, defect_id),
            )
            version = int(connection.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM defect_history WHERE matter_id=? AND defect_id=?",
                (matter_id, defect_id),
            ).fetchone()[0])
            connection.execute(
                "INSERT INTO defect_history(matter_id,defect_id,version,defect_json,record_hash,transition_actor,created_at) VALUES(?,?,?,?,?,?,?)",
                (matter_id, defect_id, version, _canonical(defect).decode("utf-8"), record_hash, actor, now),
            )
            self._activity(connection, matter_id, run_id, "defect_transitioned", {
                "defect_id": defect_id, "status": target_status, "record_hash": record_hash,
            })
        return defect

    def _apply_defect_fix_tx(
        self,
        connection: sqlite3.Connection,
        *,
        matter_id: str,
        defect_id: str,
        defect: dict[str, Any],
        run_id: str | None,
        fix_artifact_ref: str | None,
        evidence_refs: list[str] | None,
    ) -> None:
        """FIXED branch: run binding, lineage, proof-of-fix and causal evidence."""
        if not run_id:
            raise ValueError("defect_fix_run_required")
        run = connection.execute(
            "SELECT matter_id,status FROM runs WHERE run_id=?", (run_id,),
        ).fetchone()
        if run is None or run["matter_id"] != matter_id or run["status"] in {"TERMINAL", "CANCELLED"}:
            raise ValueError("defect_fix_run_binding_invalid")
        self._require_defect_run_lineage_tx(
            connection, defect, matter_id=matter_id, run_id=run_id,
        )
        final_evidence_refs = list(dict.fromkeys([*defect.get("evidence_refs", []), *evidence_refs]))
        if (
            not fix_artifact_ref or not fix_artifact_ref.startswith("cas://")
            or fix_artifact_ref == defect.get("target_ref")
            or not evidence_refs or len(evidence_refs) != len(set(evidence_refs))
            or fix_artifact_ref not in evidence_refs
            or not final_evidence_refs
            or any(not isinstance(reference, str) or not reference.startswith("cas://") for reference in final_evidence_refs)
        ):
            raise ValueError("defect_fix_proof_required")
        self.cas.verify(fix_artifact_ref[6:])
        for reference in final_evidence_refs:
            self.cas.verify(reference[6:])
        try:
            opened_at = parse_utc(defect["opened_at"])
        except (KeyError, ValueError) as error:
            raise StoreCorruptionError(f"defect_opened_at_invalid:{defect_id}") from error
        if opened_at.tzinfo is None:
            raise StoreCorruptionError(f"defect_opened_at_invalid:{defect_id}")
        accepted_output_times: dict[str, datetime] = {}
        for result_row in connection.execute(
            "SELECT result_json,accepted_at FROM node_results WHERE run_id=? ORDER BY accepted_at,result_hash",
            (run_id,),
        ):
            accepted_at = parse_utc(result_row["accepted_at"])
            if accepted_at.tzinfo is None:
                raise StoreCorruptionError("node_result_accepted_at_invalid")
            result = json.loads(result_row["result_json"])
            for output in result.get("outputs", []):
                reference = f"cas://{output['artifact_sha256']}"
                accepted_output_times[reference] = max(
                    accepted_at, accepted_output_times.get(reference, accepted_at),
                )
        if any(
            reference not in accepted_output_times
            or accepted_output_times[reference] <= opened_at
            for reference in evidence_refs
        ):
            raise ValueError("defect_fix_evidence_not_causal_run_output")
        defect["fix_artifact_ref"] = fix_artifact_ref
        defect["evidence_refs"] = final_evidence_refs
        defect["fixed_by_run_id"] = run_id
        defect["fixed_at"] = _now()

    def _runtime_integrity_snapshot(self) -> dict[str, Any]:
        result = self.integrity_check()
        return {
            "ok": result["ok"],
            "integrity": result["integrity"],
            "foreign_key_errors": result["foreign_key_errors"],
            "journal_mode": result["journal_mode"],
            "cas_ok": result["cas"]["ok"],
            "cas_errors": result["cas"]["errors"],
        }

    @staticmethod
    def _node_output_refs_tx(
        connection: sqlite3.Connection,
        run_id: str,
        *,
        node_type: str | None = None,
        output_kind: str | None = None,
    ) -> set[str]:
        query = (
            "SELECT n.node_type,r.result_json FROM node_results r "
            "JOIN graph_nodes n ON n.run_id=r.run_id AND n.node_id=r.node_id WHERE r.run_id=?"
        )
        references: set[str] = set()
        for row in connection.execute(query, (run_id,)):
            if node_type is not None and row["node_type"] != node_type:
                continue
            result = json.loads(row["result_json"])
            for output in result.get("outputs", []):
                if output_kind is None or output.get("output_kind") == output_kind:
                    references.add(f"cas://{output['artifact_sha256']}")
        return references

    def _qc_assessment_tx(
        self,
        connection: sqlite3.Connection,
        run: sqlite3.Row,
        plane: str,
        artifact_refs: list[str],
        integrity_snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        required_planes = REQUIRED_QC_PLANES.get(str(run["output_type"]))
        if required_planes is None or plane not in required_planes:
            raise ValueError("qc_plane_not_applicable")
        linked = {
            f"cas://{row['sha256']}" for row in connection.execute(
                "SELECT DISTINCT sha256 FROM artifact_links WHERE run_id=?", (run["run_id"],),
            )
        }
        if any(reference not in linked for reference in artifact_refs):
            raise ValueError("qc_artifact_not_linked_to_run")
        defects_with_hashes = [
            (defect, record_hash)
            for defect, record_hash in self._defects_for_run_tx(
                connection, str(run["run_id"]), str(run["matter_id"]),
            )
            if defect["plane"] == plane
        ]
        blocking = [
            str(defect["defect_id"])
            for defect, _ in defects_with_hashes
            if defect["status"] in {"OPEN", "IN_REPAIR"}
            and defect["severity"] in {"BLOCKER", "REPAIR", "NOTE"}
        ]
        if not artifact_refs:
            blocking.append(f"{plane}:artifact_missing")
        if plane == "substance_qc" and run["output_type"] == "decision_brief":
            authoritative_artifacts = {
                f"cas://{row['projection_sha256']}" for row in connection.execute(
                    "SELECT projection_sha256 FROM delivery_projections WHERE run_id=?", (run["run_id"],),
                )
            }
            if set(artifact_refs) != authoritative_artifacts:
                blocking.append(f"{plane}:authoritative_artifact_set_mismatch")
        else:
            plane_contract = {
                "substance_qc": ("substance_qc", "defects"),
                "document_check": ("document_check_and_delivery", "template_fills"),
            }.get(plane)
            if plane_contract is None:
                authoritative_artifacts = self._node_output_refs_tx(
                    connection, str(run["run_id"]),
                )
                if not integrity_snapshot["ok"]:
                    blocking.append("runtime_integrity:store_integrity_failed")
            else:
                node_type, output_kind = plane_contract
                authoritative_artifacts = self._node_output_refs_tx(
                    connection, str(run["run_id"]), node_type=node_type, output_kind=output_kind,
                )
                if set(artifact_refs) != authoritative_artifacts:
                    blocking.append(f"{plane}:authoritative_artifact_set_mismatch")
                plane_nodes = connection.execute(
                    "SELECT state FROM graph_nodes WHERE run_id=? AND node_type=?",
                    (run["run_id"], node_type),
                ).fetchall()
                if not plane_nodes or any(row["state"] != "RESULT_ACCEPTED" for row in plane_nodes):
                    blocking.append(f"{plane}:agent_node_not_accepted")
        node_basis = [
            {
                "node_id": str(row["node_id"]),
                "node_type": str(row["node_type"]),
                "state": str(row["state"]),
                "accepted_result_hash": row["accepted_result_hash"],
            }
            for row in connection.execute(
                "SELECT node_id,node_type,state,accepted_result_hash FROM graph_nodes "
                "WHERE run_id=? ORDER BY rowid",
                (run["run_id"],),
            )
        ]
        basis = {
            "schema_version": "1.0",
            "matter_id": str(run["matter_id"]),
            "run_id": str(run["run_id"]),
            "plane": plane,
            "output_type": str(run["output_type"]),
            "graph_hash": str(run["graph_hash"]),
            "defects": [
                {
                    "defect_id": str(defect["defect_id"]),
                    "record_hash": record_hash,
                    "status": str(defect["status"]),
                }
                for defect, record_hash in defects_with_hashes
            ],
            "nodes": node_basis,
            "authoritative_artifact_refs": sorted(authoritative_artifacts),
            "checked_artifact_refs": sorted(artifact_refs),
            "runtime_integrity_snapshot": integrity_snapshot if plane == "runtime_integrity" else None,
        }
        return {
            "status": "CLOSED_BLOCK" if blocking else "PASS",
            "blocking_defect_ids": sorted(set(blocking)),
            "checked_defect_ids": sorted(str(defect["defect_id"]) for defect, _ in defects_with_hashes),
            "qc_basis_hash": _hash(basis),
        }

    def evaluate_qc_state(
        self, run_id: str, plane: str, artifact_refs: list[str],
    ) -> dict[str, Any]:
        if (
            not isinstance(artifact_refs, list)
            or len(artifact_refs) != len(set(artifact_refs))
            or any(not isinstance(reference, str) or not reference.startswith("cas://") for reference in artifact_refs)
        ):
            raise ValueError("qc_artifact_refs_invalid")
        for reference in artifact_refs:
            self.cas.verify(reference[6:])
        integrity_snapshot = self._runtime_integrity_snapshot()
        with contextlib.closing(self._connect()) as connection:
            run = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                raise KeyError(f"run_not_found:{run_id}")
            if run["phase"] != "FINALIZATION" or run["status"] != "RUNNING":
                raise ValueError("qc_run_not_in_finalization")
            return self._qc_assessment_tx(
                connection, run, plane, artifact_refs, integrity_snapshot,
            )

    def _verify_qc_receipt_tx(
        self,
        connection: sqlite3.Connection,
        run: sqlite3.Row,
        receipt: dict[str, Any],
        *,
        enforce_issuance_time: bool,
        integrity_snapshot: dict[str, Any] | None = None,
    ) -> datetime:
        if not isinstance(receipt, dict) or set(receipt) != QC_RECEIPT_FIELDS:
            raise ValueError("qc_receipt_fields_invalid")
        if run["phase"] != "FINALIZATION" or run["status"] != "RUNNING":
            raise ValueError("qc_run_not_in_finalization")
        validate_contract_payload("qc-receipt.schema.json", receipt)
        try:
            checked_at = parse_utc(receipt["checked_at"])
        except ValueError as error:
            raise ValueError("qc_receipt_time_invalid") from error
        if checked_at.tzinfo is None or checked_at > datetime.now(UTC) + QC_RECEIPT_MAX_FUTURE_SKEW:
            raise ValueError("qc_receipt_time_invalid")
        if enforce_issuance_time:
            latest_node_at = connection.execute(
                "SELECT MAX(accepted_at) FROM node_results WHERE run_id=?", (run["run_id"],),
            ).fetchone()[0]
            latest_cancel_at = connection.execute(
                "SELECT MAX(created_at) FROM activities "
                "WHERE run_id=? AND event_type='deadline_nodes_cancelled'",
                (run["run_id"],),
            ).fetchone()[0]
            not_before = max(
                (
                    parse_utc(value)
                    for value in (latest_node_at, latest_cancel_at) if value is not None
                ),
                default=datetime.min.replace(tzinfo=UTC),
            )
            if checked_at < not_before:
                raise ValueError("qc_receipt_time_invalid")
        # Integrity-by-hash: the receipt carries a plain canonical sha256 over
        # its own content; no secret key is involved (SPLIT-LOCAL-3 §3.2).
        expected_digest = hashlib.sha256(
            _canonical(receipt | {"receipt_sha256": ""}),
        ).hexdigest()
        if not hmac.compare_digest(expected_digest, str(receipt["receipt_sha256"])):
            raise ValueError("qc_receipt_digest_invalid")
        if (
            receipt["matter_id"], receipt["run_id"], receipt["output_type"], receipt["graph_hash"]
        ) != (run["matter_id"], run["run_id"], run["output_type"], run["graph_hash"]):
            raise ValueError("qc_run_binding_invalid")
        artifact_refs = receipt["artifact_refs"]
        if any(not isinstance(reference, str) or not reference.startswith("cas://") for reference in artifact_refs):
            raise ValueError("qc_artifact_refs_invalid")
        for reference in artifact_refs:
            self.cas.verify(reference[6:])
        assessment = self._qc_assessment_tx(
            connection, run, str(receipt["plane"]), artifact_refs,
            integrity_snapshot if integrity_snapshot is not None else self._runtime_integrity_snapshot(),
        )
        if any(receipt[name] != assessment[name] for name in (
            "status", "blocking_defect_ids", "checked_defect_ids", "qc_basis_hash",
        )):
            raise ValueError("qc_receipt_authoritative_state_mismatch")
        return checked_at

    def record_qc_receipt(self, receipt: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(receipt, dict):
            raise ValueError("qc_receipt_fields_invalid")
        receipt_hash = _hash(receipt)
        with self.transaction() as connection:
            run = connection.execute(
                "SELECT * FROM runs WHERE run_id=?", (receipt.get("run_id"),),
            ).fetchone()
            if run is None:
                raise ValueError("qc_run_binding_invalid")
            self._verify_qc_receipt_tx(
                connection, run, receipt, enforce_issuance_time=True,
            )
            connection.execute(
                "INSERT INTO qc_receipts(receipt_id,matter_id,run_id,plane,status,receipt_hash,receipt_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    receipt["receipt_id"], receipt["matter_id"], receipt["run_id"], receipt["plane"],
                    receipt["status"], receipt_hash, _canonical(receipt).decode("utf-8"), _now(),
                ),
            )
            self._activity(connection, receipt["matter_id"], receipt["run_id"], "qc_recorded", {
                "plane": receipt["plane"], "status": receipt["status"],
                "receipt_id": receipt["receipt_id"], "qc_basis_hash": receipt["qc_basis_hash"],
            })
        return receipt | {"receipt_hash": receipt_hash}

    def _verify_document_receipt_tx(
        self,
        connection: sqlite3.Connection,
        run: sqlite3.Row,
        receipt: dict[str, Any],
        *,
        output_ref: str,
        expected_qc_refs: set[str],
        latest_qc_at: datetime,
        terminal_at: datetime,
    ) -> None:
        if not isinstance(receipt, dict) or set(receipt) != DOCUMENT_RECEIPT_FIELDS:
            raise ValueError("terminal_document_receipt_fields_invalid")
        validate_contract_payload("document-receipt.schema.json", receipt)
        try:
            created_at = parse_utc(receipt["created_at"])
        except ValueError as error:
            raise ValueError("terminal_document_receipt_time_invalid") from error
        if (
            created_at.tzinfo is None
            or created_at < latest_qc_at
            or created_at > terminal_at
            or created_at > datetime.now(UTC) + QC_RECEIPT_MAX_FUTURE_SKEW
        ):
            raise ValueError("terminal_document_receipt_time_invalid")
        # Integrity-by-hash, same as QC receipts; no secret key involved.
        expected_digest = hashlib.sha256(
            _canonical(receipt | {"receipt_sha256": ""}),
        ).hexdigest()
        if not hmac.compare_digest(expected_digest, str(receipt["receipt_sha256"])):
            raise ValueError("terminal_document_receipt_digest_invalid")
        if set(receipt["qc_receipt_refs"]) != expected_qc_refs:
            raise ValueError("terminal_document_qc_receipt_binding_invalid")
        document_contract_ref = str(run["document_contract_ref"])
        try:
            document_contract = self.load_contract_ref(
                document_contract_ref, "document-contract.schema.json", connection=connection,
            )
        except (OSError, ValueError) as error:
            raise ValueError("terminal_document_contract_invalid") from error
        if (
            receipt["receipt_id"] != f"document-{run['run_id']}"
            or receipt["run_id"] != run["run_id"]
            or receipt["document_contract_ref"] != document_contract_ref
            or receipt["document_contract_hash"] != document_contract_ref.removeprefix("cas://")
            or receipt["document_type"] != document_contract["document_type"]
            or receipt["output_sha256"] != output_ref.removeprefix("cas://")
            # SPLIT-LOCAL-3: a default-style delivery has no user template; the
            # contract template_id binds only when a template was actually used.
            or (receipt["template_id"] is not None and receipt["template_id"] != document_contract["template_id"])
        ):
            raise ValueError("terminal_document_artifact_binding_invalid")

    def _validate_terminal_result(self, terminal_result: dict[str, Any]) -> datetime:
        """Static terminal-result contract; returns the parsed terminal_at."""
        expected = {"schema_version", "run_id", "release_status", "output_artifact_refs", "open_gaps", "terminal_at"}
        if set(terminal_result) != expected or terminal_result.get("schema_version") != "1.0":
            raise ValueError("terminal_result_fields_invalid")
        if terminal_result["release_status"] not in {"DRAFT_READY", "DRAFT_READY_WITH_RESERVATIONS"}:
            raise ValueError("terminal_release_status_invalid")
        if (
            not isinstance(terminal_result["output_artifact_refs"], list)
            or not terminal_result["output_artifact_refs"]
            or len(terminal_result["output_artifact_refs"]) != len(set(terminal_result["output_artifact_refs"]))
            or not isinstance(terminal_result["open_gaps"], list)
            or any(not isinstance(gap, str) or not gap.strip() for gap in terminal_result["open_gaps"])
        ):
            raise ValueError("terminal_result_values_invalid")
        if bool(terminal_result["open_gaps"]) != (terminal_result["release_status"] == "DRAFT_READY_WITH_RESERVATIONS"):
            raise ValueError("terminal_release_gap_mismatch")
        try:
            terminal_at = datetime.fromisoformat(terminal_result["terminal_at"])
        except (TypeError, ValueError) as error:
            raise ValueError("terminal_at_invalid") from error
        now = datetime.now(UTC)
        if (
            terminal_at.tzinfo is None
            or terminal_at > now + QC_RECEIPT_MAX_FUTURE_SKEW
        ):
            raise ValueError("terminal_at_invalid")
        for reference in terminal_result["output_artifact_refs"]:
            if not isinstance(reference, str) or not reference.startswith("cas://"):
                raise ValueError("terminal_artifact_not_cas")
            self.cas.verify(reference[6:])
        return terminal_at

    def _require_terminalizable_run_tx(
        self, connection: sqlite3.Connection, terminal_result: dict[str, Any],
        terminal_at: datetime,
    ) -> sqlite3.Row:
        """Run-state guards: phase, research, pending plans, nodes, gaps, time."""
        run = connection.execute("SELECT * FROM runs WHERE run_id=?", (terminal_result["run_id"],)).fetchone()
        if run is None:
            raise KeyError(f"run_not_found:{terminal_result['run_id']}")
        if run["phase"] != "FINALIZATION" or run["status"] != "RUNNING":
            raise ValueError("terminal_run_not_in_finalization")
        self._require_formal_legal_research_tx(connection, run)
        if connection.execute(
            "SELECT 1 FROM task_plans WHERE source_run_id=? AND status='PENDING' LIMIT 1",
            (run["run_id"],),
        ).fetchone() is not None:
            raise ValueError("terminal_task_plan_pending")
        states = [
            row[0] for row in connection.execute(
                "SELECT state FROM graph_nodes WHERE run_id=?", (run["run_id"],),
            )
        ]
        if not states or any(state not in {"RESULT_ACCEPTED", "CANCELLED"} for state in states):
            raise ValueError("terminal_nodes_incomplete")
        authoritative_gaps = set(self._authoritative_run_open_gaps_tx(connection, run))
        if not authoritative_gaps.issubset(set(terminal_result["open_gaps"])):
            raise ValueError("terminal_authoritative_open_gaps_omitted")
        latest_node_values = [
            row[0] for row in connection.execute(
                "SELECT accepted_at FROM node_results WHERE run_id=?", (run["run_id"],),
            )
        ]
        latest_node_values.extend(
            row[0] for row in connection.execute(
                "SELECT created_at FROM activities "
                "WHERE run_id=? AND event_type='deadline_nodes_cancelled'",
                (run["run_id"],),
            )
        )
        if latest_node_values and terminal_at < max(
            parse_utc(value)
            for value in latest_node_values
        ):
            raise ValueError("terminal_at_precedes_authoritative_state")
        return run

    def _require_passed_qc_tx(
        self, connection: sqlite3.Connection, run: sqlite3.Row,
        terminal_result: dict[str, Any], terminal_at: datetime,
        document_receipt: dict[str, Any] | None,
    ) -> datetime:
        """Verify every required plane's PASS receipt; returns latest_qc_at."""
        required_planes = REQUIRED_QC_PLANES.get(str(run["output_type"]))
        if required_planes is None:
            raise ValueError("terminal_output_type_invalid")
        rows = connection.execute(
            "SELECT plane,status,receipt_id,receipt_hash,receipt_json FROM qc_receipts "
            "WHERE run_id=? ORDER BY created_at,receipt_id",
            (run["run_id"],),
        ).fetchall()
        qc = {
            row["plane"]: row
            for row in rows
        }
        qc_checked_at: dict[str, datetime] = {}
        finalize_integrity = self._runtime_integrity_snapshot()
        for plane in required_planes:
            row = qc.get(plane)
            if row is None or row["status"] != "PASS":
                raise ValueError("terminal_qc_not_passed")
            receipt = json.loads(row["receipt_json"])
            if row["receipt_hash"] != _hash(receipt):
                raise StoreCorruptionError("qc_receipt_hash_mismatch")
            try:
                qc_checked_at[plane] = self._verify_qc_receipt_tx(
                    connection, run, receipt, enforce_issuance_time=False,
                    integrity_snapshot=finalize_integrity,
                )
            except ValueError as error:
                raise ValueError(f"terminal_qc_invalid:{plane}:{error}") from error
        latest_qc_at = max(qc_checked_at.values())
        if terminal_at < latest_qc_at:
            raise ValueError("terminal_at_precedes_qc")
        if run["output_type"] == "formal_document" and document_receipt is None:
            raise ValueError("terminal_document_receipt_required")
        if run["output_type"] != "formal_document" and document_receipt is not None:
            raise ValueError("terminal_document_receipt_unexpected")
        if document_receipt is not None:
            if len(terminal_result["output_artifact_refs"]) != 1:
                raise ValueError("terminal_formal_output_not_exact")
            expected_qc_refs = {
                f"qc://{qc[plane]['receipt_id']}" for plane in required_planes
            }
            self._verify_document_receipt_tx(
                connection,
                run,
                document_receipt,
                output_ref=terminal_result["output_artifact_refs"][0],
                expected_qc_refs=expected_qc_refs,
                latest_qc_at=latest_qc_at,
                terminal_at=terminal_at,
            )
        else:
            linked = {
                f"cas://{row['sha256']}" for row in connection.execute(
                    "SELECT DISTINCT sha256 FROM artifact_links WHERE run_id=?", (run["run_id"],),
                )
            }
            if not set(terminal_result["output_artifact_refs"]).issubset(linked):
                raise ValueError("terminal_artifact_not_linked_to_run")
        return latest_qc_at

    def finalize_run_atomic(
        self,
        terminal_result: dict[str, Any],
        *,
        document_receipt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Commit terminal result and run terminal state in one transaction."""

        terminal_at = self._validate_terminal_result(terminal_result)
        with self.transaction() as connection:
            run = self._require_terminalizable_run_tx(connection, terminal_result, terminal_at)
            self._require_passed_qc_tx(connection, run, terminal_result, terminal_at, document_receipt)
            manual_reads = [
                {
                    "node_id": row["node_id"], "locator": json.loads(row["locator_json"]),
                    "content_ref": f"cas://{row['content_sha256']}",
                }
                for row in connection.execute(
                    "SELECT node_id,locator_json,content_sha256 FROM manual_reads "
                    "WHERE run_id=? ORDER BY locator_hash", (run["run_id"],),
                )
            ]
            connection.execute(
                "INSERT INTO manual_bundles(run_id,bundle_hash,frozen_at) VALUES(?,?,?)",
                (run["run_id"], _hash({"run_id": run["run_id"], "reads": manual_reads}), _now()),
            )
            result_hash = _hash(terminal_result)
            connection.execute(
                "INSERT INTO terminal_results(run_id,matter_id,result_hash,result_json,document_receipt_json,created_at) VALUES(?,?,?,?,?,?)",
                (run["run_id"], run["matter_id"], result_hash, _canonical(terminal_result).decode("utf-8"), _canonical(document_receipt).decode("utf-8") if document_receipt else None, _now()),
            )
            connection.execute(
                "UPDATE runs SET phase='TERMINAL',status='TERMINAL',updated_at=? WHERE run_id=?",
                (_now(), run["run_id"]),
            )
            self._activity(connection, run["matter_id"], run["run_id"], "run_finalized", {
                "result_hash": result_hash, "release_status": terminal_result["release_status"],
            })
        return {"terminal_result": terminal_result, "result_hash": result_hash, "committed": True}

    # ------------------------------------------------------------------
    # Business input custody (route-1 H01/H10/H11)
    #
    # I0 snapshots, selection pointers, JC run links and delivery checks live
    # in these Core-only tables. NodeResult intake can never reach them: the
    # only writers are these methods, reachable solely through
    # ApplicationService, so an agent cannot rewrite an expected input, a
    # selection pointer or a verification outcome.
    # ------------------------------------------------------------------

    BUSINESS_SNAPSHOT_FIELDS = frozenset({
        "snapshot_ref", "matter_id", "business_task_id", "payload_sha256",
        "basis_event", "created_at",
    })
    BUSINESS_SELECTION_FIELDS = frozenset({
        "matter_id", "business_task_id", "revision", "snapshot_ref",
        "run_id", "established_by", "created_at", "superseded_at",
    })
    BUSINESS_RUN_LINK_FIELDS = frozenset({
        "link_id", "matter_id", "run_id", "business_task_id", "selection_ref",
        "selection_revision", "jc_run_ref", "checker_profile", "result_sha256",
        "harness_contract_version", "created_at", "updated_at",
    })
    BUSINESS_DELIVERY_CHECK_FIELDS = frozenset({
        "check_id", "matter_id", "run_id", "business_task_id", "selection_ref",
        "selection_revision", "jc_run_ref", "artifact_bindings",
        "verification_ref", "status", "reasons", "created_at", "updated_at",
    })

    def record_business_input_snapshot(
        self,
        matter_id: str,
        business_task_id: str,
        payload: dict[str, Any],
        *,
        established_by: str,
    ) -> dict[str, Any]:
        """Persist one immutable I0 snapshot in CAS and the snapshot table.

        Idempotent on content: the same payload for the same matter/task maps
        to the same snapshot_ref. There is no update or delete path — a new
        input is a new snapshot and a new selection revision.
        """
        if not isinstance(matter_id, str) or not matter_id.strip():
            raise ValueError("matter_identity_invalid")
        if not isinstance(business_task_id, str) or not business_task_id.strip():
            raise ValueError("business_task_identity_invalid")
        if established_by not in {"USER", "RUN_TO_COMPLETE"}:
            raise ValueError("business_snapshot_basis_invalid")
        try:
            validate_payload_structure(payload)
        except BusinessInputError as error:
            raise ValueError(str(error)) from error
        payload_bytes = _canonical(payload)
        payload_sha256 = hashlib.sha256(payload_bytes).hexdigest()
        self.cas.put_bytes(payload_bytes)
        record = {
            "matter_id": matter_id, "business_task_id": business_task_id,
            "payload_sha256": payload_sha256, "basis_event": established_by,
        }
        record_bytes = _canonical(record)
        snapshot_sha256 = hashlib.sha256(record_bytes).hexdigest()
        self.cas.put_bytes(record_bytes)
        snapshot_ref = f"cas://{snapshot_sha256}"
        with self.transaction() as connection:
            if connection.execute(
                "SELECT 1 FROM matters WHERE matter_id=?", (matter_id,),
            ).fetchone() is None:
                raise KeyError(f"matter_not_found:{matter_id}")
            existing = connection.execute(
                "SELECT snapshot_ref FROM business_input_snapshots WHERE snapshot_sha256=?",
                (snapshot_sha256,),
            ).fetchone()
            if existing is None:
                connection.execute(
                    "INSERT INTO business_input_snapshots(snapshot_ref,matter_id,snapshot_sha256,"
                    "business_task_id,payload_json,payload_sha256,basis_event,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (snapshot_ref, matter_id, snapshot_sha256, business_task_id,
                     payload_bytes.decode("utf-8"), payload_sha256, established_by, _now()),
                )
                self._activity(connection, matter_id, None, "business_input_snapshot_recorded", {
                    "business_task_id": business_task_id, "snapshot_ref": snapshot_ref,
                    "basis_event": established_by,
                })
        return {
            "snapshot_ref": snapshot_ref, "matter_id": matter_id,
            "business_task_id": business_task_id, "payload_sha256": payload_sha256,
            "basis_event": established_by, "created_at": self._business_snapshot_created_at(snapshot_ref),
        }

    def _business_snapshot_created_at(self, snapshot_ref: str) -> str:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT created_at FROM business_input_snapshots WHERE snapshot_ref=?",
                (snapshot_ref,),
            ).fetchone()
        return str(row["created_at"])

    def business_snapshot(self, snapshot_ref: str, *, matter_id: str | None = None) -> dict[str, Any]:
        """Recover a snapshot payload; cross-matter reads are refused (H13)."""
        if not isinstance(snapshot_ref, str) or not snapshot_ref.startswith("cas://"):
            raise ValueError("business_snapshot_ref_not_cas")
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM business_input_snapshots WHERE snapshot_ref=?",
                (snapshot_ref,),
            ).fetchone()
        if row is None:
            raise KeyError(f"business_snapshot_not_found:{snapshot_ref}")
        if matter_id is not None and row["matter_id"] != matter_id:
            raise MatterConflictError("business_snapshot_matter_mismatch")
        payload = json.loads(row["payload_json"])
        # CAS is the equality basis: re-verify the stored bytes really hash to
        # the recorded payload digest before returning them.
        if hashlib.sha256(_canonical(payload)).hexdigest() != row["payload_sha256"]:
            raise StoreCorruptionError(f"business_snapshot_payload_drift:{snapshot_ref}")
        self.cas.verify(str(row["payload_sha256"]))
        return {
            "snapshot_ref": snapshot_ref, "matter_id": row["matter_id"],
            "business_task_id": row["business_task_id"],
            "payload_sha256": row["payload_sha256"],
            "basis_event": row["basis_event"], "payload": payload,
        }

    def select_business_input(
        self,
        matter_id: str,
        business_task_id: str,
        snapshot_ref: str,
        *,
        expected_current_revision: int,
        established_by: str,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """Advance the selection pointer with an optimistic revision check.

        ``expected_current_revision`` must equal the live revision (0 before
        the first selection). A stale expectation is a conflict, never a
        blind overwrite; superseded revisions stay readable history and any
        non-COMPLETED delivery checks for this task go STALE (BC27).
        """
        if established_by not in {"USER", "RUN_TO_COMPLETE"}:
            raise ValueError("business_selection_basis_invalid")
        if not isinstance(expected_current_revision, int) or expected_current_revision < 0:
            raise ValueError("business_selection_expectation_invalid")
        snapshot = self.business_snapshot(snapshot_ref, matter_id=matter_id)
        if snapshot["business_task_id"] != business_task_id:
            raise MatterConflictError("business_selection_task_mismatch")
        if run_id is not None:
            run = self.run(run_id)
            if run["matter_id"] != matter_id:
                raise MatterConflictError("business_selection_run_matter_mismatch")
        now = _now()
        with self.transaction() as connection:
            current = connection.execute(
                "SELECT MAX(revision) FROM business_task_selection "
                "WHERE matter_id=? AND business_task_id=?",
                (matter_id, business_task_id),
            ).fetchone()[0] or 0
            if current != expected_current_revision:
                raise MatterConflictError(
                    f"business_selection_revision_conflict:expected={expected_current_revision},current={current}"
                )
            revision = current + 1
            connection.execute(
                "INSERT INTO business_task_selection(matter_id,business_task_id,revision,"
                "snapshot_ref,run_id,established_by,created_at) VALUES(?,?,?,?,?,?,?)",
                (matter_id, business_task_id, revision, snapshot_ref, run_id,
                 established_by, now),
            )
            connection.execute(
                "UPDATE business_task_selection SET superseded_at=? "
                "WHERE matter_id=? AND business_task_id=? AND revision<? AND superseded_at IS NULL",
                (now, matter_id, business_task_id, revision),
            )
            connection.execute(
                "UPDATE business_delivery_checks SET status='STALE',reasons_json=?,updated_at=? "
                "WHERE matter_id=? AND business_task_id=? AND status IN ('PENDING','VERIFIED')",
                (_canonical({"reason": "selection_superseded"}).decode("utf-8"), now,
                 matter_id, business_task_id),
            )
            self._activity(connection, matter_id, run_id, "business_input_selected", {
                "business_task_id": business_task_id, "revision": revision,
                "snapshot_ref": snapshot_ref, "established_by": established_by,
            })
        return self.current_business_selection(matter_id, business_task_id)  # type: ignore[return-value]

    def current_business_selection(self, matter_id: str, business_task_id: str) -> dict[str, Any] | None:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM business_task_selection "
                "WHERE matter_id=? AND business_task_id=? AND superseded_at IS NULL",
                (matter_id, business_task_id),
            ).fetchone()
        return self._business_selection_row(row) if row else None

    def business_selections(self, matter_id: str) -> list[dict[str, Any]]:
        """Every current (non-superseded) selection of the matter."""
        with contextlib.closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM business_task_selection "
                "WHERE matter_id=? AND superseded_at IS NULL ORDER BY business_task_id",
                (matter_id,),
            ).fetchall()
        return [self._business_selection_row(row) for row in rows]

    def business_selection_history(self, matter_id: str, business_task_id: str) -> list[dict[str, Any]]:
        with contextlib.closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM business_task_selection "
                "WHERE matter_id=? AND business_task_id=? ORDER BY revision",
                (matter_id, business_task_id),
            ).fetchall()
        return [self._business_selection_row(row) for row in rows]

    @staticmethod
    def _business_selection_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "matter_id": row["matter_id"], "business_task_id": row["business_task_id"],
            "revision": row["revision"], "snapshot_ref": row["snapshot_ref"],
            "run_id": row["run_id"], "established_by": row["established_by"],
            "created_at": row["created_at"], "superseded_at": row["superseded_at"],
        }

    def link_business_run(
        self,
        matter_id: str,
        run_id: str,
        business_task_id: str,
        *,
        harness_contract_version: str,
    ) -> dict[str, Any]:
        """Bind one run+task to the CURRENT selection before the single call."""
        run = self.run(run_id)
        if run["matter_id"] != matter_id:
            raise MatterConflictError("business_link_run_matter_mismatch")
        selection = self.current_business_selection(matter_id, business_task_id)
        if selection is None:
            raise ValueError("business_selection_required_before_dispatch")
        link_id = f"blink-{_hash({'matter_id': matter_id, 'run_id': run_id, 'business_task_id': business_task_id})}"
        now = _now()
        with self.transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM business_run_links WHERE link_id=?", (link_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["selection_ref"] != selection["snapshot_ref"]
                    or existing["selection_revision"] != selection["revision"]
                ):
                    raise MatterConflictError("business_link_selection_changed")
                return self._business_run_link_row(existing)
            connection.execute(
                "INSERT INTO business_run_links(link_id,matter_id,run_id,business_task_id,"
                "selection_ref,selection_revision,harness_contract_version,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (link_id, matter_id, run_id, business_task_id, selection["snapshot_ref"],
                 selection["revision"], harness_contract_version, now, now),
            )
            self._activity(connection, matter_id, run_id, "business_run_linked", {
                "business_task_id": business_task_id, "link_id": link_id,
                "selection_revision": selection["revision"],
            })
            row = connection.execute(
                "SELECT * FROM business_run_links WHERE link_id=?", (link_id,),
            ).fetchone()
        return self._business_run_link_row(row)

    def attach_business_run_result(
        self,
        link_id: str,
        *,
        jc_run_ref: str,
        checker_profile: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """Seal the single evaluation's structured result against the link.

        The result bytes go to CAS once; a later attach with different content
        is a conflict, never a silent replacement (BC28: sealed runs stay).
        """
        if not isinstance(jc_run_ref, str) or not jc_run_ref.strip():
            raise ValueError("business_jc_run_ref_invalid")
        if not isinstance(checker_profile, str) or not checker_profile.strip():
            raise ValueError("business_checker_profile_invalid")
        result_bytes = _canonical(result)
        result_sha256 = hashlib.sha256(result_bytes).hexdigest()
        self.cas.put_bytes(result_bytes)
        # Closed provenance vocabulary: the JC structure result is a derived
        # structured output; its run binding lives on the link row itself.
        self.record_provenance(result_sha256, "DERIVED_AGENT_OUTPUT")
        now = _now()
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM business_run_links WHERE link_id=?", (link_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"business_run_link_not_found:{link_id}")
            if row["jc_run_ref"] is not None:
                if row["jc_run_ref"] != jc_run_ref or row["result_sha256"] != result_sha256:
                    raise MatterConflictError("business_run_result_sealed")
                return self._business_run_link_row(row)
            connection.execute(
                "UPDATE business_run_links SET jc_run_ref=?,checker_profile=?,result_sha256=?,updated_at=? "
                "WHERE link_id=?",
                (jc_run_ref, checker_profile, result_sha256, now, link_id),
            )
            self._activity(connection, row["matter_id"], row["run_id"], "business_run_result_attached", {
                "business_task_id": row["business_task_id"], "jc_run_ref": jc_run_ref,
            })
            row = connection.execute(
                "SELECT * FROM business_run_links WHERE link_id=?", (link_id,),
            ).fetchone()
        return self._business_run_link_row(row)

    def business_run_link(
        self, run_id: str, business_task_id: str, *, matter_id: str | None = None,
    ) -> dict[str, Any] | None:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM business_run_links WHERE run_id=? AND business_task_id=?",
                (run_id, business_task_id),
            ).fetchone()
        if row is None:
            return None
        if matter_id is not None and row["matter_id"] != matter_id:
            raise MatterConflictError("business_link_matter_mismatch")
        return self._business_run_link_row(row)

    @staticmethod
    def _business_run_link_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "link_id": row["link_id"], "matter_id": row["matter_id"],
            "run_id": row["run_id"], "business_task_id": row["business_task_id"],
            "selection_ref": row["selection_ref"],
            "selection_revision": row["selection_revision"],
            "jc_run_ref": row["jc_run_ref"], "checker_profile": row["checker_profile"],
            "result_sha256": row["result_sha256"],
            "harness_contract_version": row["harness_contract_version"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    def business_run_result(self, link_id: str, *, matter_id: str | None = None) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM business_run_links WHERE link_id=?", (link_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"business_run_link_not_found:{link_id}")
        if matter_id is not None and row["matter_id"] != matter_id:
            raise MatterConflictError("business_link_matter_mismatch")
        if row["result_sha256"] is None:
            raise ValueError("business_run_result_not_attached")
        return json.loads(self.cas.read_bytes(str(row["result_sha256"])))

    def record_business_delivery_check(
        self,
        matter_id: str,
        run_id: str,
        business_task_id: str,
        *,
        jc_run_ref: str,
        artifact_bindings: dict[str, dict[str, Any]],
        status: str = "PENDING",
        verification_ref: str | None = None,
        reasons: list[str] | None = None,
    ) -> dict[str, Any]:
        """Open one delivery-check record bound to the CURRENT selection."""
        if status not in {"PENDING", "VERIFIED", "REJECTED"}:
            raise ValueError("business_delivery_status_invalid")
        selection = self.current_business_selection(matter_id, business_task_id)
        if selection is None:
            raise ValueError("business_selection_required_for_delivery_check")
        self._validate_artifact_bindings(artifact_bindings)
        link = self.business_run_link(run_id, business_task_id, matter_id=matter_id)
        if link is None or link["jc_run_ref"] != jc_run_ref:
            raise MatterConflictError("business_delivery_run_link_invalid")
        check_id = f"bcheck-{_hash({
            'matter_id': matter_id, 'run_id': run_id,
            'business_task_id': business_task_id,
            'selection_revision': selection['revision'], 'artifact_bindings': artifact_bindings,
        })}"
        now = _now()
        with self.transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM business_delivery_checks WHERE check_id=?", (check_id,),
            ).fetchone()
            if existing is not None:
                return self._business_delivery_check_row(existing)
            connection.execute(
                "INSERT INTO business_delivery_checks(check_id,matter_id,run_id,business_task_id,"
                "selection_ref,selection_revision,jc_run_ref,artifact_bindings_json,verification_ref,"
                "status,reasons_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (check_id, matter_id, run_id, business_task_id, selection["snapshot_ref"],
                 selection["revision"], jc_run_ref,
                 _canonical(artifact_bindings).decode("utf-8"), verification_ref, status,
                 _canonical(reasons or []).decode("utf-8"), now, now),
            )
            self._activity(connection, matter_id, run_id, "business_delivery_check_recorded", {
                "business_task_id": business_task_id, "check_id": check_id, "status": status,
            })
            row = connection.execute(
                "SELECT * FROM business_delivery_checks WHERE check_id=?", (check_id,),
            ).fetchone()
        return self._business_delivery_check_row(row)

    def update_business_delivery_check(
        self,
        check_id: str,
        *,
        status: str,
        verification_ref: str | None = None,
        reasons: list[str] | None = None,
    ) -> dict[str, Any]:
        if status not in {"VERIFIED", "REJECTED", "STALE"}:
            raise ValueError("business_delivery_status_invalid")
        now = _now()
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM business_delivery_checks WHERE check_id=?", (check_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"business_delivery_check_not_found:{check_id}")
            if row["status"] == "COMPLETED":
                raise MatterConflictError("business_delivery_completed_immutable")
            connection.execute(
                "UPDATE business_delivery_checks SET status=?,verification_ref=COALESCE(?,verification_ref),"
                "reasons_json=?,updated_at=? WHERE check_id=?",
                (status, verification_ref, _canonical(reasons or []).decode("utf-8"), now, check_id),
            )
            row = connection.execute(
                "SELECT * FROM business_delivery_checks WHERE check_id=?", (check_id,),
            ).fetchone()
        return self._business_delivery_check_row(row)

    def business_delivery_check(self, check_id: str, *, matter_id: str | None = None) -> dict[str, Any]:
        with contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM business_delivery_checks WHERE check_id=?", (check_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"business_delivery_check_not_found:{check_id}")
        if matter_id is not None and row["matter_id"] != matter_id:
            raise MatterConflictError("business_delivery_check_matter_mismatch")
        return self._business_delivery_check_row(row)

    def business_delivery_checks_for_run(self, run_id: str, *, matter_id: str | None = None) -> list[dict[str, Any]]:
        with contextlib.closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM business_delivery_checks WHERE run_id=? ORDER BY created_at,check_id",
                (run_id,),
            ).fetchall()
        checks = [self._business_delivery_check_row(row) for row in rows]
        if matter_id is not None:
            for check in checks:
                if check["matter_id"] != matter_id:
                    raise MatterConflictError("business_delivery_check_matter_mismatch")
        return checks

    @staticmethod
    def _business_delivery_check_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "check_id": row["check_id"], "matter_id": row["matter_id"],
            "run_id": row["run_id"], "business_task_id": row["business_task_id"],
            "selection_ref": row["selection_ref"],
            "selection_revision": row["selection_revision"],
            "jc_run_ref": row["jc_run_ref"],
            "artifact_bindings": json.loads(row["artifact_bindings_json"]),
            "verification_ref": row["verification_ref"], "status": row["status"],
            "reasons": json.loads(row["reasons_json"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    @staticmethod
    def _validate_artifact_bindings(artifact_bindings: Any) -> None:
        if not isinstance(artifact_bindings, dict) or not artifact_bindings:
            raise ValueError("business_artifact_bindings_invalid")
        for name, binding in artifact_bindings.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("business_artifact_name_invalid")
            if not isinstance(binding, dict) or set(binding) != {"sha256", "length"}:
                raise ValueError("business_artifact_binding_invalid")
            if (
                not isinstance(binding["sha256"], str) or len(binding["sha256"]) != 64
                or any(ch not in "0123456789abcdef" for ch in binding["sha256"])
                or not isinstance(binding["length"], int) or binding["length"] < 0
            ):
                raise ValueError("business_artifact_binding_invalid")

    def finalize_business_delivery(
        self,
        check_id: str,
        *,
        expected_selection_revision: int,
        artifact_bindings: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Atomic business completion (H11/BC27): the whole chain re-checked.

        Inside ONE transaction: the delivery check is VERIFIED, the current
        selection revision still equals the expected one, and the artifact
        bindings are byte-identical to what was verified. Any mismatch marks
        the check STALE and refuses — an old verification never lands on new
        input or new bytes.
        """
        self._validate_artifact_bindings(artifact_bindings)
        if not isinstance(expected_selection_revision, int) or expected_selection_revision < 1:
            raise ValueError("business_delivery_expectation_invalid")
        stale_reason: str | None = None
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM business_delivery_checks WHERE check_id=?", (check_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"business_delivery_check_not_found:{check_id}")
            if row["status"] == "COMPLETED":
                return self._business_delivery_check_row(row)
            if row["status"] != "VERIFIED":
                raise MatterConflictError(f"business_delivery_not_verified:{row['status']}")
            current = connection.execute(
                "SELECT MAX(revision) FROM business_task_selection "
                "WHERE matter_id=? AND business_task_id=?",
                (row["matter_id"], row["business_task_id"]),
            ).fetchone()[0] or 0
            if current != expected_selection_revision or current != row["selection_revision"]:
                stale_reason = "selection_changed_after_verification"
            elif json.loads(row["artifact_bindings_json"]) != artifact_bindings:
                stale_reason = "artifact_bytes_changed_after_verification"
            else:
                connection.execute(
                    "UPDATE business_delivery_checks SET status='COMPLETED',updated_at=? WHERE check_id=?",
                    (_now(), check_id),
                )
                self._activity(connection, row["matter_id"], row["run_id"], "business_delivery_completed", {
                    "business_task_id": row["business_task_id"], "check_id": check_id,
                })
                row = connection.execute(
                    "SELECT * FROM business_delivery_checks WHERE check_id=?", (check_id,),
                ).fetchone()
                return self._business_delivery_check_row(row)
        # Stale marking commits in its own transaction: the failed attempt
        # above rolls back, but the verdict must survive it (BC27).
        self.update_business_delivery_check(
            check_id, status="STALE", reasons=[stale_reason],
        )
        raise MatterConflictError(f"business_delivery_stale:{stale_reason}")

    @staticmethod
    def _apply_proposed_task(connection: sqlite3.Connection, matter_id: str, node_id: str, task: dict[str, Any]) -> None:
        if not isinstance(task, dict) or set(task) != {"task_id", "description"} or not all(task.values()):
            raise ValueError("proposed_task_invalid")
        connection.execute(
            "INSERT INTO proposed_tasks(matter_id,task_id,description,status,source_node_id,created_at) VALUES(?,?,?,'proposed_task',?,?)",
            (matter_id, task["task_id"], task["description"], node_id, _now()),
        )

    @staticmethod
    def _progress_fingerprint(connection: sqlite3.Connection, run_id: str, matter_id: str) -> str:
        payload = {
            "issues": [tuple(row) for row in connection.execute("SELECT issue_id,status,resolution_ref,record_hash FROM issues WHERE matter_id=? ORDER BY issue_id", (matter_id,))],
            "claims": [tuple(row) for row in connection.execute("SELECT claim_id,record_hash FROM claims WHERE matter_id=? ORDER BY claim_id", (matter_id,))],
            "defects": [tuple(row) for row in connection.execute("SELECT defect_id,record_hash FROM defects WHERE matter_id=? ORDER BY defect_id", (matter_id,))],
            "nodes": [tuple(row) for row in connection.execute("SELECT node_id,state,accepted_result_hash FROM graph_nodes WHERE run_id=? ORDER BY rowid", (run_id,))],
            "artifacts": [tuple(row) for row in connection.execute("SELECT node_id,sha256 FROM artifact_links WHERE run_id=? ORDER BY node_id,sha256", (run_id,))],
        }
        return _hash(payload)
