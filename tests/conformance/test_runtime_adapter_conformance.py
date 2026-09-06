"""Mock adapter conformance run (unified v3 U3)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT / "src"), str(ROOT / "tools/workflow-tools"), str(ROOT), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.matter_store import MatterStore  # noqa: E402
from legal_harness_adapters.mock_v1 import (  # noqa: E402
    MOCK_ALLOWED_SCOPES,
    MockAdapter,
    MockAdapterRejected,
    build_mock_result,
    build_mock_success_bundle,
    mock_canonical,
)
from tests.conformance.adapter_conformance import RuntimeAdapterConformance  # noqa: E402
from tests.helpers.runtime_fixture import RuntimeFixture  # noqa: E402

MOCK_VERIFY_KEY = b"mock-conformance-verification-key-32b"
MOCK_CORE_SEAL_KEY = b"mock-core-sealing-key-at-least-32b"


def build_mock_env():
    temporary = tempfile.TemporaryDirectory()
    store = MatterStore(Path(temporary.name) / "state")
    store.create_matter("matter-conf-bootstrap", "cas://profile")
    now = datetime.now(UTC) + timedelta(seconds=1)
    clock = lambda: now + timedelta(minutes=1)  # noqa: E731
    adapter = MockAdapter(scope="CONFORMANCE", verify_key=MOCK_VERIFY_KEY, clock=clock)
    fixture = RuntimeFixture(store, now=now)

    def start_run(request):
        return fixture.start(request)

    def build_success(dispatch):
        result = build_mock_result(store, _node_of(store, dispatch))
        transcript_hash = str(store.cas.put_bytes(
            f"mock transcript:{dispatch['dispatch_id']}".encode("utf-8"),
        )["sha256"])
        created_at = datetime.fromisoformat(store.dispatch(str(dispatch["dispatch_id"]))["created_at"])
        base = created_at + timedelta(milliseconds=1)
        bundle = build_mock_success_bundle(
            dispatch, result, MOCK_VERIFY_KEY, transcript_hash=transcript_hash, clock=lambda: base,
        )
        return result, bundle

    def forge_event(event, **changes):
        unsigned = {key: value for key, value in event.items() if key != "mock_signature"}
        unsigned.update(changes)
        import hashlib

        return unsigned | {
            "mock_signature": __import__("hmac").new(
                MOCK_VERIFY_KEY, mock_canonical(unsigned), hashlib.sha256,
            ).hexdigest(),
        }

    env = _Env(
        store=store, adapter=adapter, core_seal_key=MOCK_CORE_SEAL_KEY, clock=clock,
        start_run=start_run, synthetic_interaction_mode="BENCHMARK",
        build_success=build_success, forge_event=forge_event,
    )
    env.cleanup = temporary.cleanup
    return env


def _node_of(store, dispatch):
    return next(
        node for node in store.nodes(dispatch["ticket"]["run_id"])
        if node["node_id"] == dispatch["ticket"]["node_id"]
    )


class _Env:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class MockAdapterConformance(RuntimeAdapterConformance):
    env_builder = staticmethod(build_mock_env)


class MockScopePolicyTests(unittest.TestCase):
    def test_mock_rejects_production_scopes(self) -> None:
        for scope in ("GUIDED", "RUN_TO_COMPLETE", "PRODUCTION", ""):
            with self.assertRaises(MockAdapterRejected):
                MockAdapter(scope=scope, verify_key=MOCK_VERIFY_KEY)

    def test_mock_allowed_scopes_are_synthetic_only(self) -> None:
        self.assertEqual(
            set(MOCK_ALLOWED_SCOPES), {"BENCHMARK", "CONFORMANCE", "REPLAY", "UNIT_TEST"},
        )

def load_tests(loader, tests, pattern):
    """Keep the abstract conformance base out of collection (its cases are
    exercised through each concrete env_builder subclass)."""
    base = RuntimeAdapterConformance
    flat: list[unittest.TestCase] = []
    for group in tests:
        flat.extend(group)  # groups are per-class suites
    return loader.suiteClass(test for test in flat if type(test) is not base)


if __name__ == "__main__":
    unittest.main()
