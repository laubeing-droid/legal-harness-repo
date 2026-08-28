"""Thin compatibility shim (unified v3 U5): implementation moved to src/legal_harness; no second business logic."""

import sys

import legal_harness.contracts.contract_validation as _impl

from legal_harness.contracts.contract_validation import *  # noqa: F401,F403
sys.modules[__name__] = _impl
