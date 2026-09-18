"""V4 scenario mapper (0b step 14, H.V4_scenario_mapper).

Maps an 08-side ``lcr.jc-source-packet/4`` into the jc-harness-local/1 inputs:
a structured case bundle plus HarnessIssueQuery-shaped issue queries. Scenario
assumptions (status USER_ASSUMED) are carried as assumptions — they never
become established case facts, and the packet's source bindings are preserved
so JC results stay bound to the exact source versions.
"""

from __future__ import annotations

from typing import Any

PACKET_SCHEMA = "lcr.jc-source-packet/4"
ISSUE_QUERY_FIELDS = ("issue_id", "claim", "profile", "excluded_branch_reasons")


class SourcePacketError(ValueError):
    pass


def map_source_packet(packet: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(packet, dict) or packet.get("schema") != PACKET_SCHEMA:
        raise SourcePacketError(f"source_packet_schema_invalid:{packet.get('schema') if isinstance(packet, dict) else type(packet)}")
    case_id = packet.get("caseId")
    if not isinstance(case_id, str) or not case_id:
        raise SourcePacketError("source_packet_case_id_invalid")

    issue_queries = []
    for query in packet.get("issueQueries", []):
        if not isinstance(query, dict) or not query.get("issue_id"):
            raise SourcePacketError("source_packet_issue_query_invalid")
        issue_queries.append({
            "issue_id": str(query["issue_id"]),
            "claim": str(query.get("claim", "")),
            "profile": str(query.get("profile", "")),
            "excluded_branch_reasons": [],
        })

    sources = []
    for source in packet.get("sources", []):
        sources.append({
            "canonicalDocId": source.get("canonicalDocId"),
            "sourceHash": source.get("sourceHash"),
            "sourceVersion": source.get("sourceVersion"),
            "sourceMonth": source.get("sourceMonth"),
        })

    formal_cards = [
        card for card in packet.get("cards", [])
        if isinstance(card, dict) and card.get("formalFact") is True
    ]

    assumptions = []
    for scenario in packet.get("scenarios", []):
        for change in scenario.get("assumedChanges", []):
            if change.get("status") != "USER_ASSUMED":
                raise SourcePacketError("assumed_change_status_invalid")
            assumptions.append({
                "scenarioId": scenario.get("scenarioId"),
                "atomId": change.get("atomId"),
                "polarity": change.get("polarity"),
            })

    return {
        "caseBundle": {
            "schema_version": "1.0",
            "case_id": case_id,
            "sources": sources,
            "facts": formal_cards,
            "assumptions": assumptions,
            "sourceBindings": dict(packet.get("sourceBindings", {})),
        },
        "issueQueries": issue_queries,
        "assumptionsNeverFacts": True,
    }
