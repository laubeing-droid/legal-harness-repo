"""JC consumer adapter for the shared local contract ``jc-harness-local/1``.

Harness side of the two-repo appendix: build the structured case bundle from
this matter's verified materials, rule selection and issue queries, call the
local JC client ONCE, and bring the real result back bound to this matter and
its issues. This adapter never re-implements JC reasoning and never swallows
JC-internal errors to fake progress.

Until the JC side delivers the installable product, this module ships an
explicitly marked TEST DOUBLE that only verifies call shape. The double:
- must be selected explicitly (``LH_JC_TEST_DOUBLE=1``), never by default;
- marks every response ``run_status="TEST_DOUBLE_ONLY_SHAPE_CHECK"`` so it
  can never be presented as a real evaluation;
- is rejected once the real client is importable, so it cannot linger in a
  final configuration (appendix E).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

JC_CONTRACT_VERSION = "jc-harness-local/1"
# New feature-version capability (shared/BRIDGE_CONTRACT.md §4.1): a business
# extension carrier, not a second reasoning service. Only clients that declare
# it receive business_tasks_v1 — and it is never stripped to force a retry.
BUSINESS_CAPABILITY = "jc-business-root/1"
ISSUE_QUERY_FIELDS = frozenset({"issue_id", "claim", "profile", "excluded_branch_reasons"})
# The exact protected artifact names of the current precise profile (§6.1).
BUSINESS_ARTIFACT_NAMES = frozenset({"conditional_principal.txt", "calculation.json"})
VERIFY_RESULT_REQUIRED = frozenset({
    "status", "artifact_content_bindings",
})


class JCPolicyError(ValueError):
    """Raised when local policy forbids the call (never on JC-internal errors)."""


class JCUnavailable(RuntimeError):
    """JC product is not installed/configured; honestly reported, never faked."""


class JCBusinessUnsupported(RuntimeError):
    """The connected JC does not declare ``jc-business-root/1``.

    Carried as a typed error so the caller reports exactly which capability is
    missing. The adapter never removes business fields and retries as a plain
    request (BC10) — that would present an ordinary success as business work.
    """

    def __init__(self, capability: str = BUSINESS_CAPABILITY, detail: str = "") -> None:
        self.capability = capability
        self.detail = detail
        super().__init__(f"jc_business_unsupported:{capability}{':' + detail if detail else ''}")


@dataclass(frozen=True)
class HarnessIssueQuery:
    """Display-issue → kernel-query mapping (appendix B; no second fact input)."""

    issue_id: str
    claim: str
    profile: str
    excluded_branch_reasons: tuple[str, ...] = field(default=())

    def as_dict(self) -> dict[str, Any]:
        return {
            "issue_id": self.issue_id, "claim": self.claim, "profile": self.profile,
            "excluded_branch_reasons": list(self.excluded_branch_reasons),
        }


def _validate_issue_queries(issue_queries: Sequence[HarnessIssueQuery]) -> None:
    if not issue_queries:
        raise JCPolicyError("issue_queries_required")
    seen: set[str] = set()
    for query in issue_queries:
        if not isinstance(query, HarnessIssueQuery):
            raise JCPolicyError("issue_query_type_invalid")
        if not query.issue_id.strip() or not query.claim.strip() or not query.profile.strip():
            raise JCPolicyError("issue_query_fields_invalid")
        if query.issue_id in seen:
            raise JCPolicyError(f"issue_query_duplicate:{query.issue_id}")
        seen.add(query.issue_id)


def _bundle_digest(case_bundle: Any) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(
        case_bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str,
    ).encode("utf-8")).hexdigest()


class JCAdapter:
    """One factory, one complete call (appendix B): ``create_local_client``
    → ``client.evaluate_harness_bundle(case_bundle, case_id, issue_queries)``."""

    def __init__(
        self,
        *,
        state_root: Path | None = None,
        rule_roots: tuple[Path, ...] = (),
        client_factory: Callable[[Path, tuple[Path, ...]], Any] | None = None,
    ) -> None:
        self.state_root = state_root
        self.rule_roots = rule_roots
        self._client_factory = client_factory or self._default_client_factory
        self._client: Any | None = None

    @staticmethod
    def _default_client_factory(state_root: Path, rule_roots: tuple[Path, ...]) -> Any:
        try:
            from compiler_core.client import create_local_client
        except ImportError as error:
            raise JCUnavailable(
                "jc_product_not_installed:create_local_client unavailable",
            ) from error
        return create_local_client(state_root=state_root, rule_roots=rule_roots)

    def client(self) -> Any:
        if self._client is None:
            self._client = self._client_factory(self.state_root or Path.cwd(), self.rule_roots)
        return self._client

    def evaluate(
        self,
        matter_id: str,
        case_bundle: Any,
        issue_queries: Sequence[HarnessIssueQuery],
    ) -> dict[str, Any]:
        if not isinstance(matter_id, str) or not matter_id.strip():
            raise JCPolicyError("matter_id_invalid")
        _validate_issue_queries(issue_queries)
        client = self.client()
        # One call, one evaluation (appendix C): no pre-evaluate(), no rerun.
        result = client.evaluate_harness_bundle(
            case_bundle,
            case_id=matter_id,
            issue_queries=[query.as_dict() for query in issue_queries],
        )
        if not isinstance(result, dict):
            raise JCPolicyError("jc_result_shape_invalid")
        version = result.get("harness_contract_version")
        if version != JC_CONTRACT_VERSION:
            raise JCPolicyError(
                f"jc_contract_version_mismatch:{version}!={JC_CONTRACT_VERSION}",
            )
        if result.get("case_id") != matter_id:
            raise JCPolicyError("jc_result_case_binding_invalid")
        return result

    # ------------------------------------------------------------------
    # jc-business-root/1 consumer surface (route-1 H07/H10)
    # ------------------------------------------------------------------

    def business_capabilities(self) -> dict[str, bool]:
        """Honest capability view of the connected client.

        The probe is the client's own ``business_capabilities()`` when it
        declares one; anything else — including the marked test double and
        today's real JC — reports unsupported. No capability is inferred from
        a successful legacy call.
        """
        try:
            client = self.client()
        except JCUnavailable:
            return {BUSINESS_CAPABILITY: False, "verify_business_delivery": False}
        probe = getattr(client, "business_capabilities", None)
        if callable(probe):
            declared = probe()
            if isinstance(declared, dict):
                return {
                    BUSINESS_CAPABILITY: bool(declared.get(BUSINESS_CAPABILITY)),
                    "verify_business_delivery": bool(
                        declared.get("verify_business_delivery")
                    ),
                }
        return {BUSINESS_CAPABILITY: False, "verify_business_delivery": False}

    def evaluate_business(
        self,
        matter_id: str,
        case_bundle: Any,
        issue_queries: Sequence[HarnessIssueQuery],
        business_tasks: Sequence[Any],
    ) -> dict[str, Any]:
        """One Application evaluation carrying ``business_tasks_v1``.

        ``business_tasks`` are ``BusinessTaskInput`` objects; their wire form
        is submitted verbatim. Same single-call discipline as ``evaluate``.
        """
        from ..business.inputs import BusinessTaskInput, business_tasks_wire

        if not isinstance(matter_id, str) or not matter_id.strip():
            raise JCPolicyError("matter_id_invalid")
        tasks = [
            task if isinstance(task, BusinessTaskInput) else BusinessTaskInput(**task)
            for task in business_tasks
        ]
        wire_tasks = business_tasks_wire(list(tasks))
        if issue_queries:
            _validate_issue_queries(issue_queries)
        elif not wire_tasks:
            raise JCPolicyError("issue_queries_required")
        capabilities = self.business_capabilities()
        if not capabilities.get(BUSINESS_CAPABILITY):
            raise JCBusinessUnsupported()
        client = self.client()
        result = client.evaluate_harness_bundle(
            case_bundle,
            case_id=matter_id,
            issue_queries=[query.as_dict() for query in issue_queries],
            business_tasks=wire_tasks,
        )
        if not isinstance(result, dict):
            raise JCPolicyError("jc_result_shape_invalid")
        version = result.get("harness_contract_version")
        if version != JC_CONTRACT_VERSION:
            raise JCPolicyError(
                f"jc_contract_version_mismatch:{version}!={JC_CONTRACT_VERSION}",
            )
        if result.get("case_id") != matter_id:
            raise JCPolicyError("jc_result_case_binding_invalid")
        business_results = result.get("business_results")
        if not isinstance(business_results, list) or not business_results:
            # A business-capable client that drops the results is a contract
            # violation, not an empty success.
            raise JCPolicyError("business_results_missing")
        returned = {row.get("task_id") for row in business_results}
        missing = sorted({task.task_id for task in tasks} - returned)
        if missing:
            raise JCPolicyError(f"business_results_task_missing:{missing}")
        return result

    def verify_business_delivery(
        self,
        run_identity_ref: str,
        business_task_id: str,
        selected_input_ref: str,
        artifacts: dict[str, bytes],
    ) -> dict[str, Any]:
        """Verify-only delivery check against an already-sealed JC run.

        Zero evaluations: the artifacts are the actual bytes read back from
        staging, not paths, not memory objects, not an expected-value echo.
        """
        if not isinstance(run_identity_ref, str) or not run_identity_ref.strip():
            raise JCPolicyError("jc_run_ref_invalid")
        if not isinstance(business_task_id, str) or not business_task_id.strip():
            raise JCPolicyError("business_task_id_invalid")
        if not isinstance(selected_input_ref, str) or not selected_input_ref.startswith("cas://"):
            raise JCPolicyError("selection_ref_not_cas")
        if not isinstance(artifacts, dict) or not artifacts:
            raise JCPolicyError("business_artifacts_required")
        for name, payload in artifacts.items():
            if name not in BUSINESS_ARTIFACT_NAMES:
                raise JCPolicyError(f"business_artifact_name_not_allowed:{name}")
            if not isinstance(payload, bytes):
                raise JCPolicyError(f"business_artifact_not_bytes:{name}")
        capabilities = self.business_capabilities()
        if not capabilities.get(BUSINESS_CAPABILITY) or not capabilities.get("verify_business_delivery"):
            raise JCBusinessUnsupported(detail="verify_business_delivery")
        client = self.client()
        receipt = client.verify_business_delivery(
            run_identity_ref=run_identity_ref,
            business_task_id=business_task_id,
            selected_input_ref=selected_input_ref,
            artifacts=dict(artifacts),
        )
        if not isinstance(receipt, dict) or not VERIFY_RESULT_REQUIRED <= set(receipt):
            raise JCPolicyError("business_verify_result_shape_invalid")
        return receipt


class JCTestDouble:
    """TEST DOUBLE — call-shape verification only. Not a JC implementation.

    Returns a structurally valid ``jc-harness-local/1`` response in which
    every issue is explicitly incomplete and ``run_status`` names the double,
    so nothing downstream can mistake it for a real evaluation. The real
    adapter refuses to use this class once ``compiler_core`` is importable.
    """

    is_test_double = True

    def __init__(self, *, state_root: Path | None = None, rule_roots: tuple[Path, ...] = ()) -> None:
        self.state_root = state_root
        self.rule_roots = rule_roots
        try:
            from compiler_core.client import create_local_client  # noqa: F401

            raise JCPolicyError(
                "test_double_refused_with_real_contract:create_local_client is installed",
            )
        except ImportError:
            pass

    def business_capabilities(self) -> dict[str, bool]:
        """Explicitly unsupported: the double stays a legacy shape check."""
        return {"jc-business-root/1": False, "verify_business_delivery": False}

    def evaluate_harness_bundle(
        self,
        case_bundle: Any,
        *,
        case_id: str,
        issue_queries: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not isinstance(case_id, str) or not case_id.strip():
            raise JCPolicyError("case_id_invalid")
        for query in issue_queries:
            if not isinstance(query, dict) or set(query) != ISSUE_QUERY_FIELDS:
                raise JCPolicyError("issue_query_shape_invalid")
        return {
            "harness_contract_version": JC_CONTRACT_VERSION,
            "case_id": case_id,
            "run_status": "TEST_DOUBLE_ONLY_SHAPE_CHECK",
            "decision_status": "NOT_EVALUATED_TEST_DOUBLE",
            "completeness": {"overall": "incomplete", "reason": "test_double"},
            "issues": [
                {
                    "issue_id": query["issue_id"],
                    "status": "incomplete",
                    "reason": "test_double_not_a_real_evaluation",
                }
                for query in issue_queries
            ],
            "execution_mode": "TEST-DOUBLE",
            "signature_status": "not_used",
            "test_double": True,
            "bundle_sha256": _bundle_digest(case_bundle),
            "horn": {"mode": "not_run", "fallback_reason": "test_double"},
            "missing_fact_keys": [],
            "admitted_fact_keys": [],
            "assumed_fact_keys": [],
            "procedure_kinds": [],
            "open_obligations": [],
            "assurance_specs": [],
            "artifact_refs": [],
            "audit_manifest_ref": None,
        }


def adapter_from_environment() -> JCAdapter | None:
    """Compose the JC adapter from local configuration.

    ``LH_JC_STATE_ROOT`` / ``LH_JC_RULE_ROOTS`` (``;``-separated) locate the
    JC working record and rule directories. ``LH_JC_TEST_DOUBLE=1`` opts into
    the marked double for call-shape development ONLY — an explicit, visible
    choice, never a silent fallback.
    """
    state_root_value = os.environ.get("LH_JC_STATE_ROOT")
    rule_roots_value = os.environ.get("LH_JC_RULE_ROOTS")
    if not state_root_value and not rule_roots_value and not os.environ.get("LH_JC_TEST_DOUBLE"):
        return None
    state_root = Path(state_root_value).resolve() if state_root_value else None
    rule_roots = tuple(
        Path(part).resolve() for part in rule_roots_value.split(";") if part.strip()
    ) if rule_roots_value else ()
    if os.environ.get("LH_JC_TEST_DOUBLE") == "1":
        return JCAdapter(
            state_root=state_root,
            rule_roots=rule_roots,
            client_factory=lambda _root, _roots: JCTestDouble(
                state_root=_root, rule_roots=_roots,
            ),
        )
    return JCAdapter(state_root=state_root, rule_roots=rule_roots)
