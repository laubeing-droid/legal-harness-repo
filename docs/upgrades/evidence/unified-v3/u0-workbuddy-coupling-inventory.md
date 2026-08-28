# U0 WorkBuddy Coupling Inventory (baseline ac6b044e)

Scope: every place Core-level code currently carries WorkBuddy-host-private semantics that
must move behind the Runtime Adapter Port (U2–U5). This inventory is the migration checklist
source for RA-1…RA-6; it is frozen at baseline and re-verified after each move.

## 1. WorkBuddy-private logic inside Core files

| Location | Coupling | Target (per v3.0 plan) |
|---|---|---|
| `tools/workflow-tools/harness/host_adapter.py:92` `WorkBuddyHostAdapter` | Host probe receipt verification, executable/plugin-tree hashing, WorkBuddy.exe default path, `WORKBUDDY_PLUGIN_ROOT` env read | `src/legal_harness_adapters/workbuddy_v1` (adapter); probe becomes Runtime `probe()` |
| `tools/workflow-tools/harness/host_adapter.py:238` `HostDispatchBroker` | Core-side dispatch/ticket/leaf-policy generation mixed with host vocabulary (`host_dispatch` table) | `src/legal_harness/runtime` `RuntimeDispatchService`; MatterStore gains runtime-neutral aliases |
| `tools/workflow-tools/harness/host_adapter.py:301` `HostEventImporter` | Core evidence sealing + broker HMAC verification in one class | Core `RuntimeEvidenceImporter` + adapter raw→canonical mapping |
| `tools/workflow-tools/harness/host_adapter.py:478` `load_protected_key` | Reads `LH_HOST_BROKER_VERIFY_KEY` and legacy state-root default `~/.workbuddy/state/legal-harness` | key loading stays adapter/Target-side; Core takes explicit `ApplicationConfig` |
| `tools/workflow-tools/harness/host_adapter.py:523` `_default_workbuddy_executable` | `Program Files/WorkBuddy/WorkBuddy.exe` host guess | adapter-only, via `LH_WORKBUDDY_EXECUTABLE` |
| `tools/workflow-tools/harness/host_adapter.py:551` `hash_installer_v1_tree` | byte-compatible with WorkBuddy installer `_safe_extract` | adapter-only |
| `tools/workflow-tools/harness/application_service.py:50` | ApplicationService defaults to `WorkBuddyHostAdapter`; injects `LH_HOST_BROKER_VERIFY_KEY` in `accept_host_result` | ApplicationService must accept injected runtime adapter + deployment profile |
| `tools/workflow-tools/harness/application_service.py:26-39` | `sys.path.insert` of `tools/activation` + import of activation controller | kept for now (governance surface); removed in U5 src move |
| `tools/workflow-tools/harness/public_entry.py:15,45` | `sys.path.insert` + `WORKBUBuddy_PLUGIN_ROOT` read + legacy state root default | becomes thin WorkBuddy Target wrapper (U4) |
| `tools/workflow-tools/harness/application_service.py:294` `_production_readiness` | activation ledger/gate registry — governance, not runtime; stays in Core governance | unchanged boundary |

## 2. Host vocabulary in MatterStore (kept, aliased — never renamed)

- tables: `host_dispatch`, `host_evidence`, host probe receipt path `host/host-probe-receipt.json`
- U2 adds runtime-neutral read/alias APIs in `MatterStore`; physical schema v6 is not rewritten.
- SanitizationBinding (U6) is the only permitted additive schema change.

## 3. Env vars read by Core today (must move to explicit config)

- `LH_LEGAL_STATE_ROOT` (state root; legacy WorkBuddy default remains a Target concern)
- `WORKBUDDY_PLUGIN_ROOT` (legacy alias; U4: `LH_WORKBUDDY_PLUGIN_ROOT` wins, conflict ⇒ fail closed)
- `LH_HOST_BROKER_VERIFY_KEY` (legacy alias of `LH_WORKBUDDY_BROKER_VERIFY_KEY`)
- `LH_CORE_SEAL_KEY`, `LH_ACTIVATION_PUBLISHER_VERIFY_KEY`, `LH_INCIDENT_AUTHORITY_VERIFY_KEY`
- `LH_LEGAL_MATERIAL_ROOT`, `LH_KNOWLEDGE_PROVIDER_ROOT`, `LH_KNOWLEDGE_PROVIDER_VERIFY_KEY`

## 4. Verified non-couplings (checked at baseline)

- `graph_compiler.py`, `qc.py`, `finalization.py`, `providers.py`, `manuals.py`, `matter_store.py`,
  `cas_store.py`, `contracts.py`, `contract_validation.py`, `word_template.py` contain no
  WorkBuddy/DSH imports or host-private paths.
- No Core file imports DSH, juris-calculus or legal-cn-anonymizer code.

Re-verification command after U5: `python -B tools/verify/boundary-verifier.py` (introduced in U1).
