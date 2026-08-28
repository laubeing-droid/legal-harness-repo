"""Mock Adapter v1: synthetic-only runtime for benchmark/conformance/replay/tests."""

from .adapter import MOCK_ALLOWED_SCOPES, MockAdapter, MockAdapterRejected, build_mock_result, build_mock_success_bundle, mock_canonical

__all__ = [
    "MockAdapter",
    "MockAdapterRejected",
    "MOCK_ALLOWED_SCOPES",
    "build_mock_result",
    "build_mock_success_bundle",
    "mock_canonical",
]
