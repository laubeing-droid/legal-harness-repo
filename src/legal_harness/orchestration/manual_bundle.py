"""Durable run-level manual reads, frozen atomically by finalization."""

from __future__ import annotations

from typing import Any


class ManualBundle:
    def __init__(self, store: Any, run_id: str) -> None:
        self.store = store
        self.run_id = run_id

    def register_read(
        self, *, node_id: str, locator: dict[str, Any], content_ref: str,
    ) -> dict[str, Any]:
        return self.store.register_manual_read(self.run_id, node_id, locator, content_ref)

    def get_read(self, locator: dict[str, Any]) -> dict[str, Any] | None:
        return self.store.manual_read(self.run_id, locator)

    def sorted_reads(self) -> list[dict[str, Any]]:
        return self.store.manual_bundle_state(self.run_id)["reads"]

    def bundle_hash(self) -> str:
        return str(self.store.manual_bundle_state(self.run_id)["bundle_hash"])

    @property
    def frozen(self) -> bool:
        return bool(self.store.manual_bundle_state(self.run_id)["frozen"])
