"""Thin compatibility shim (unified v3 U5): implementation moved to src/legal_harness; no second business logic."""

import sys

import legal_harness.word_template as _impl

from legal_harness.word_template import *  # noqa: F401,F403
sys.modules[__name__] = _impl
