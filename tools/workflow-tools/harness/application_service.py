"""Thin WorkBuddy compatibility composition over the Core ApplicationService.

The Core class lives in src/legal_harness/application/service.py and knows
nothing about WorkBuddy. This shim re-attaches the legacy host surface
(probe, broker, importer), so every existing caller keeps its constructor
surface and behavior. No second business logic lives here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from legal_harness.application.service import ApplicationService as _CoreApplicationService

from .host_adapter import (  # noqa: F401  (legacy surface re-exports)
    HostAdapterUnavailable,
    HostDispatchBroker,
    HostEventImporter,
    WorkBuddyHostAdapter,
)


class ApplicationService(_CoreApplicationService):
    def __init__(
        self, state_root: Path, *, host_adapter: WorkBuddyHostAdapter | None = None,
        material_root: Path | None = None,
        knowledge_provider: Any | None = None,
        holiday_calendar: Any | None = None,
        runtime_adapter: Any | None = None,
    ) -> None:
        super().__init__(
            state_root,
            material_root=material_root,
            knowledge_provider=knowledge_provider,
            holiday_calendar=holiday_calendar,
            runtime_adapter=runtime_adapter,
        )
        self.host_adapter = host_adapter or WorkBuddyHostAdapter(state_root)
        self.host_broker = HostDispatchBroker(self.store, self.host_adapter)
        # late binding: callers may swap host_adapter/host_broker after
        # construction (legacy test and tooling surface)
        self._probe_provider = lambda: self.host_adapter.probe()  # noqa: E731
        self._dispatch_broker = (  # noqa: E731
            lambda run_id, node_id, *, input_refs: self.host_broker.prepare(
                run_id, node_id, input_refs=input_refs,
            )
        )

        def _importer() -> HostEventImporter:
            return HostEventImporter(self.store)

        self._event_importer_factory = _importer
