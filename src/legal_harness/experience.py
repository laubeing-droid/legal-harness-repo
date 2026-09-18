"""Personal experience and persona layer over confirmed practice packs (§6–§7).

The personal layer only ever reads the CONFIRMED version of a personal
practice pack ("就用这一版"). Without a confirmed pack it reports empty and
the system says so honestly — an empty personal layer never claims work was
done "按本人经验".

Selection is on-demand, never a full-manual walk:
- the first task-understanding node gets the personal outline plus the
  methods that declare themselves for its role;
- drafting gets the persona records and the user-approved expression
  examples from the same pack;
- specific experience is pulled by 案由 route key, issue keywords and task
  purpose, from short descriptors — the caller reads full bodies only for
  what it selected (§7).

Record attribute conventions understood here (all optional, plain data from
the pack, never machine-enforced schema): ``applies_to_role`` (list of role
ids), ``purpose`` (``internal_check`` | ``internal_calculation`` |
``pre_review_draft`` | ``external_draft``), ``stage``, ``layer``
(``outline`` marks the personal 总纲), ``route_keys`` (business routes).
"""

from __future__ import annotations

from typing import Any, Callable

from .knowledge_packs import KnowledgePackService

ROLE_METHOD_PURPOSE = {
    "case-conductor": {"pre_review_draft", "external_draft", "internal_check"},
    "intake-evidence-agent": {"internal_check", "internal_calculation"},
    "legal-research-agent": {"internal_check", "pre_review_draft"},
    "drafting-agent": {"external_draft", "pre_review_draft"},
    "adversarial-review-agent": {"internal_check"},
}


class PersonalLayer:
    """Read-side view over the confirmed personal practice pack."""

    def __init__(self, packs: KnowledgePackService) -> None:
        self.packs = packs
        # Optional 06 persona consumption (0b step 15): a reader returning the
        # active persona bundle ({"version": ..., "methods": [...]}) or None
        # when no persona package is installed. Absence never blocks the main
        # chain; when present, persona methods take priority over generic
        # advice but never modify evidence or rule truth.
        self._persona_reader: Callable[[], dict[str, Any] | None] | None = None

    def attach_persona_reader(self, reader: Callable[[], dict[str, Any] | None] | None) -> None:
        self._persona_reader = reader

    def persona_methods_for_role(self, role_id: str, *, route_key: str | None = None) -> list[dict[str, Any]]:
        if self._persona_reader is None:
            return []
        bundle = self._persona_reader()
        if not bundle:
            return []
        selected = []
        for method in bundle.get("methods", []):
            roles = method.get("roles") or []
            if roles and role_id not in roles:
                continue
            route_keys = method.get("routeKeys") or []
            if route_key is not None and route_keys and route_key not in route_keys:
                continue
            selected.append({
                "source": "persona", "personaVersion": bundle.get("version"),
                "methodId": method.get("id"), "title": method.get("title"),
                "purpose": method.get("purpose"), "bodyRef": method.get("bodyRef"),
            })
        return selected
        self.packs = packs

    def _confirmed_records(self) -> list[dict[str, Any]]:
        index = self.packs.packs()["packs"]
        results: list[dict[str, Any]] = []
        for pack_id, entry in index.items():
            if entry.get("kind") != "personal_practice":
                continue
            confirmation = self.packs.confirmed(pack_id)
            if confirmation is None:
                continue
            version = confirmation["version"]
            for record in self.packs._iter_records():
                if record["pack_id"] == pack_id and record["version"] == version:
                    results.append(record)
        return results

    def active(self) -> bool:
        return bool(self._confirmed_records())

    def status(self) -> dict[str, Any]:
        records = self._confirmed_records()
        return {
            "status": "PASS" if records else "EMPTY",
            "confirmed_personal_pack": bool(records),
            "record_count": len(records),
            "note": (
                "confirmed personal pack in use"
                if records
                else "no confirmed personal pack: work proceeds without claiming personal experience"
            ),
        }

    def outline(self) -> dict[str, Any] | None:
        """The personal 总纲: one method record marked ``layer: outline``."""
        matches = [
            record for record in self._confirmed_records()
            if record["kind"] == "method"
            and record.get("attributes", {}).get("layer") == "outline"
        ]
        return matches[0] if len(matches) == 1 else None

    def persona_records(self) -> list[dict[str, Any]]:
        return [
            record for record in self._confirmed_records()
            if record["kind"] == "persona"
        ]

    def example_records(self) -> list[dict[str, Any]]:
        return [
            record for record in self._confirmed_records()
            if record["kind"] == "expression_example"
        ]

    def methods_for_role(
        self,
        role_id: str,
        *,
        route_key: str | None = None,
        keywords: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """Specific experience by 案由/争点/任务 purpose (§6), short descriptors.

        Internal-use methods (内部核验/内部计算) are selectable for internal
        nodes; they are not excluded because their results are externally
        undiscussable — that separation is the caller's drafting concern.
        """
        purposes = ROLE_METHOD_PURPOSE.get(role_id)
        if purposes is None:
            return []
        selected: list[dict[str, Any]] = []
        for record in self._confirmed_records():
            if record["kind"] != "method":
                continue
            attributes = record.get("attributes", {})
            if attributes.get("layer") == "outline":
                continue  # outline reaches the first node via outline()
            applies = attributes.get("applies_to_role")
            if applies is not None and role_id not in applies:
                continue
            route_keys = attributes.get("route_keys") or []
            if route_key is not None and route_keys and route_key not in route_keys:
                continue
            purpose = attributes.get("purpose")
            if purpose is not None and purpose not in purposes:
                continue
            if keywords:
                haystack = " ".join([
                    record["title"],
                    *(str(value) for value in attributes.values()),
                ]).lower()
                if not any(keyword.lower() in haystack for keyword in keywords):
                    continue
            selected.append({
                "pack_id": record["pack_id"], "version": record["version"],
                "record_id": record["id"], "kind": record["kind"],
                "title": record["title"], "body_sha256": record["body_sha256"],
                "route_keys": route_keys, "purpose": purpose,
            })
        return selected

    def inputs_for_node(self, role_id: str, *, route_key: str | None = None, keywords: tuple[str, ...] = ()) -> dict[str, Any]:
        """What the personal layer contributes to one node's inputs.

        Returns a plain descriptor — no bodies — plus an honest note when the
        layer is empty, so a dispatch order never implies personal experience
        that was not loaded.
        """
        if role_id == "case-conductor":
            outline = self.outline()
            return {
                "personal_outline": {
                    "pack_id": outline["pack_id"], "version": outline["version"],
                    "record_id": outline["id"], "title": outline["title"],
                    "body_sha256": outline["body_sha256"],
                } if outline else None,
                "methods": self.methods_for_role(role_id, route_key=route_key, keywords=keywords),
                **self.status(),
            }
        if role_id == "drafting-agent":
            return {
                "persona": [
                    {"pack_id": r["pack_id"], "version": r["version"], "record_id": r["id"],
                     "title": r["title"], "body_sha256": r["body_sha256"]}
                    for r in self.persona_records()
                ],
                "expression_examples": [
                    {"pack_id": r["pack_id"], "version": r["version"], "record_id": r["id"],
                     "title": r["title"], "body_sha256": r["body_sha256"]}
                    for r in self.example_records()
                ],
                "methods": self.methods_for_role(role_id, route_key=route_key, keywords=keywords),
                **self.status(),
            }
        return {
            "methods": self.methods_for_role(role_id, route_key=route_key, keywords=keywords),
            **self.status(),
        }
