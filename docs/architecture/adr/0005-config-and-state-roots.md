# ADR-0005: Configuration, state roots and key separation

Status: Accepted (unified v3 U1/U4/U5) · Date: 2026-08-28 · Authority: 三线合一 v3.0 plan §6.9

## Decision

- Core accepts only explicit `ApplicationConfig`; no WorkBuddy path defaults inside Core.
- Precedence: explicit `LH_LEGAL_STATE_ROOT` > WorkBuddy Target legacy default
  `~/.workbuddy/state/legal-harness`. If a canonical and a legacy root both exist and the
  caller did not choose, Core returns `CLOSED_BLOCK / ambiguous_state_roots` — no mtime
  guessing, no auto-merge, no auto-copy. A `--inspect/--dry-run/--execute/--verify/--rollback`
  migration tool may be delivered but never auto-run.
- Sanitization external roots `LH_SANITIZATION_TRUST_ROOT` and `LH_SANITIZED_BUNDLE_ROOT`
  must be safe absolute paths, disjoint from plugin/state/raw-material roots, rejecting
  reparse/symlink/junction escapes. Trust root holds only public keys, revocations, provider
  allowlist and the protocol lock.
- WorkBuddy adapter env: `LH_WORKBUDDY_EXECUTABLE`, `LH_WORKBUDDY_PLUGIN_ROOT`,
  `LH_WORKBUDDY_HOST_PROBE_PATH`, `LH_WORKBUDDY_BROKER_VERIFY_KEY`, `LH_WORKBUDDY_CONFIG_ROOT`,
  `LH_WORKBUDDY_TRANSCRIPT_ROOT`. Legacy `WORKBUDDY_PLUGIN_ROOT` / `LH_HOST_BROKER_VERIFY_KEY`
  are read only by the WorkBuddy Target; conflicting old+new values fail closed; Core never
  reads the legacy names.
- Separate keys, never reused: Core Evidence Seal, WorkBuddy Broker Verify, Adapter
  Attestation, Activation Publisher Verify, Incident Authority Verify, KnowledgeProvider
  Verify, Release Signing. Private/signing keys never enter the Harness.
