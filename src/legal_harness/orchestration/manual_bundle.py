"""Run-level immutable ManualBundle (unified v3 U8, ADR-0004).

Within one run, manual reads are registered once (locator + document hash +
section hash + byte range + source ref) and reused verbatim. Reads are
hash-bound to the immutable manual corpus, so a summary can never stand in
for the original text, and the bundle content cannot change during a run.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .reuse import _hash


class ManualBundle:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self._reads: dict[str, dict[str, Any]] = {}
        self._frozen = False

    def register_read(self, *, node_id: str, locator: dict[str, Any],
                      document_sha256: str, section_sha256: str,
                      byte_range: tuple[int, int], source_ref: str) -> dict[str, Any]:
        if self._frozen:
            raise ValueError("manual_bundle_frozen")
        key = self._key(locator)
        record = {
            "node_id": node_id,
            "locator": locator,
            "document_sha256": document_sha256,
            "section_sha256": section_sha256,
            "byte_range": [byte_range[0], byte_range[1]],
            "source_ref": source_ref,
        }
        existing = self._reads.get(key)
        if existing is not None:
            content_fields = ("document_sha256", "section_sha256", "byte_range", "source_ref")
            if {k: existing[k] for k in content_fields} != {k: record[k] for k in content_fields}:
                raise ValueError("manual_bundle_read_conflict")
            return {"read": existing, "reused": True}
        self._reads[key] = record
        return {"read": record, "reused": False}

    def get_read(self, locator: dict[str, Any]) -> dict[str, Any] | None:
        return self._reads.get(self._key(locator))

    def freeze(self) -> str:
        """Seal the bundle for the finished run and return its content hash."""
        self._frozen = True
        return self.bundle_hash()

    def bundle_hash(self) -> str:
        return _hash({"run_id": self.run_id, "reads": self.sorted_reads()})

    def sorted_reads(self) -> list[dict[str, Any]]:
        return [self._reads[key] for key in sorted(self._reads)]

    @property
    def frozen(self) -> bool:
        return self._frozen

    @staticmethod
    def _key(locator: dict[str, Any]) -> str:
        return hashlib.sha256(json.dumps(locator, ensure_ascii=False, sort_keys=True,
                                         separators=(",", ":")).encode("utf-8")).hexdigest()
