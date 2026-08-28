"""Thin compatibility shim (unified v3 U5): implementation moved to src/legal_harness; no second business logic."""

import sys

import legal_harness.state.matter_store as _impl

from legal_harness.state.matter_store import *  # noqa: F401,F403
sys.modules[__name__] = _impl
