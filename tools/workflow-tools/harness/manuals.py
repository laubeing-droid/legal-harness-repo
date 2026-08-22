"""Human-authored practice manual indexing, search and exact-section reads."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[3]
ROUTING_FIELDS = frozenset({
    "schema_version", "authority", "formal_root", "layers", "business_routes",
    "special_placements", "confirmation", "search",
})
FORBIDDEN_ROUTING_KEYS = frozenset({
    "agent", "agent_id", "client", "matter", "node", "consumer", "legal_conclusion",
})
FORBIDDEN_MANUAL_MARKERS = (
    "---\n", "method_id:", "provider_id:", "node_id:", "agent_id:",
    "status: active", "sha256:", "frontmatter",
)


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _hash(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _safe_relative(value: str) -> Path:
    candidate = Path(value.replace("\\", "/"))
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("manual_path_escape")
    return candidate


def load_manual_routing(root: Path = ROOT) -> dict[str, Any]:
    path = root / "rules/manual-routing.yaml"
    try:
        routing = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("manual_routing_missing_or_invalid") from error
    if not isinstance(routing, dict) or set(routing) != ROUTING_FIELDS:
        raise ValueError("manual_routing_fields_not_closed")
    if routing["schema_version"] != "1.0" or routing["authority"] != "rules/manual-routing.yaml":
        raise ValueError("manual_routing_authority_invalid")
    encoded = json.dumps(routing, ensure_ascii=False).lower()
    if any(f'"{key}"' in encoded for key in FORBIDDEN_ROUTING_KEYS):
        raise ValueError("manual_routing_runtime_dimension_forbidden")
    layers = routing.get("layers")
    expected_l3 = [
        "manuals/10-民事与商事", "manuals/20-刑事", "manuals/30-行政与国家赔偿",
        "manuals/40-商事仲裁与司法审查", "manuals/50-执行",
    ]
    if not isinstance(layers, dict) or layers.get("L3") != expected_l3:
        raise ValueError("manual_routing_l3_not_closed")
    if set(routing.get("business_routes", {}).values()) != set(expected_l3):
        raise ValueError("manual_business_routes_not_closed")
    return routing


def _confirmed_hashes(state_root: Path, routing: dict[str, Any]) -> dict[str, str]:
    ledger = state_root / _safe_relative(routing["confirmation"]["ledger"])
    if not ledger.is_file():
        return {}
    confirmed: dict[str, str] = {}
    for line_number, line in enumerate(ledger.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"manual_confirmation_invalid:{line_number}") from error
        if set(row) != {"path", "sha256", "decision", "user_message_hash", "confirmed_at"}:
            raise ValueError(f"manual_confirmation_fields_not_closed:{line_number}")
        if row["decision"] != routing["confirmation"]["required_decision"]:
            continue
        _safe_relative(row["path"])
        if not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            raise ValueError(f"manual_confirmation_hash_invalid:{line_number}")
        confirmed[row["path"]] = row["sha256"]
    return confirmed


def _sections(path: str, raw: bytes) -> list[dict[str, Any]]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"manual_not_utf8:{path}") from error
    lowered = text.lower()
    if any(marker.lower() in lowered for marker in FORBIDDEN_MANUAL_MARKERS):
        raise ValueError(f"manual_machine_metadata_forbidden:{path}")
    headings: list[tuple[int, str, int]] = []
    lines = text.splitlines(keepends=True)
    offset = 0
    for line in lines:
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line.rstrip("\r\n"))
        if match:
            headings.append((len(match.group(1)), match.group(2).strip(), offset))
        offset += len(line.encode("utf-8"))
    if not headings:
        raise ValueError(f"manual_heading_missing:{path}")
    sections: list[dict[str, Any]] = []
    for index, (level, title, start) in enumerate(headings):
        end = len(raw)
        for next_level, _next_title, next_start in headings[index + 1:]:
            if next_level <= level:
                end = next_start
                break
        section_raw = raw[start:end]
        sections.append({
            "path": path, "title": title, "level": level, "start_byte": start,
            "end_byte": end, "section_sha256": _hash(section_raw),
        })
    return sections


class ManualService:
    def __init__(self, state_root: Path, *, repository_root: Path = ROOT) -> None:
        self.state_root = state_root.resolve()
        self.repository_root = repository_root.resolve()
        self.routing = load_manual_routing(self.repository_root)
        self.formal_root = (self.repository_root / self.routing["formal_root"]).resolve()
        if self.repository_root not in self.formal_root.parents:
            raise ValueError("manual_formal_root_escape")

    @property
    def index_path(self) -> Path:
        return self.state_root / "manuals/index.json"

    def build_index(self) -> dict[str, Any]:
        confirmed = _confirmed_hashes(self.state_root, self.routing)
        paths = sorted(self.formal_root.rglob("*.md")) if self.formal_root.is_dir() else []
        if not paths:
            return self._block("pending_user_authorship")
        documents: list[dict[str, Any]] = []
        for path in paths:
            resolved = path.resolve()
            if self.formal_root not in resolved.parents or path.is_symlink():
                raise ValueError("manual_path_not_regular")
            relative = resolved.relative_to(self.repository_root).as_posix()
            raw = resolved.read_bytes()
            digest = _hash(raw)
            if confirmed.get(relative) != digest:
                return self._block("manual_not_user_confirmed", path=relative)
            documents.append({
                "path": relative, "sha256": digest, "bytes": len(raw),
                "sections": _sections(relative, raw),
            })
        index = {
            "schema_version": "1.0", "routing_sha256": _hash(_canonical(self.routing)),
            "algorithm": self.routing["search"]["algorithm"], "documents": documents,
        }
        index["index_sha256"] = _hash(_canonical(index))
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        self.index_path.write_bytes(json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n")
        return {"status": "PASS", "document_count": len(documents), "index_ref": f"state://manuals/index.json", "index_sha256": index["index_sha256"]}

    def readiness(self) -> dict[str, Any]:
        return self.build_index()

    def search(self, query: str, *, budget: int, business_area: str | None = None) -> dict[str, Any]:
        if not isinstance(query, str) or len(query.strip()) < self.routing["search"]["minimum_query_characters"]:
            raise ValueError("manual_search_query_too_short")
        maximum = self.routing["search"]["maximum_budget"]
        if not isinstance(budget, int) or isinstance(budget, bool) or budget < 1 or budget > maximum:
            raise ValueError("manual_search_budget_invalid")
        ready = self.build_index()
        if ready["status"] != "PASS":
            return ready
        if business_area is not None and business_area not in self.routing["business_routes"]:
            raise ValueError("manual_business_area_unknown")
        index = json.loads(self.index_path.read_text(encoding="utf-8"))
        route_prefix = self.routing["business_routes"].get(business_area) if business_area else None
        query_text = query.strip().lower()
        query_grams = self._grams(query_text)
        ranked: list[tuple[tuple[int, int, str, str], dict[str, Any]]] = []
        for document in index["documents"]:
            if route_prefix and not document["path"].startswith((route_prefix + "/", "manuals/00-业务总则/")):
                continue
            for section in document["sections"]:
                title = section["title"].lower()
                exact = int(query_text in title or title in query_text)
                overlap = len(query_grams & self._grams(title))
                if exact or overlap:
                    locator = {
                        "path": document["path"], "document_sha256": document["sha256"],
                        "title": section["title"], "section_sha256": section["section_sha256"],
                        "start_byte": section["start_byte"], "end_byte": section["end_byte"],
                    }
                    ranked.append(((-exact, -overlap, document["path"], section["title"]), locator))
        candidates = [locator for _key, locator in sorted(ranked, key=lambda item: item[0])[:budget]]
        receipt_base = {"query": query.strip(), "budget": budget, "business_area": business_area, "index_sha256": index["index_sha256"], "candidates": candidates}
        return {"status": "PASS", **receipt_base, "search_receipt_sha256": _hash(_canonical(receipt_base))}

    def read_section(self, locator: dict[str, Any]) -> dict[str, Any]:
        required = {"path", "document_sha256", "title", "section_sha256", "start_byte", "end_byte"}
        if not isinstance(locator, dict) or set(locator) != required:
            raise ValueError("manual_locator_fields_not_closed")
        relative = _safe_relative(locator["path"])
        path = (self.repository_root / relative).resolve()
        if self.formal_root not in path.parents or not path.is_file() or path.is_symlink():
            raise ValueError("manual_locator_path_invalid")
        raw = path.read_bytes()
        if _hash(raw) != locator["document_sha256"]:
            raise ValueError("manual_document_hash_drift")
        start, end = locator["start_byte"], locator["end_byte"]
        if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end <= start or end > len(raw):
            raise ValueError("manual_locator_range_invalid")
        section = raw[start:end]
        if _hash(section) != locator["section_sha256"]:
            raise ValueError("manual_section_hash_drift")
        text = section.decode("utf-8")
        receipt = {"path": locator["path"], "title": locator["title"], "document_sha256": locator["document_sha256"], "section_sha256": locator["section_sha256"]}
        return {"status": "PASS", "text": text, **receipt, "read_receipt_sha256": _hash(_canonical(receipt))}

    @staticmethod
    def _grams(text: str) -> set[str]:
        compact = "".join(text.split())
        if len(compact) < 2:
            return {compact} if compact else set()
        return {compact[index:index + 2] for index in range(len(compact) - 1)}

    @staticmethod
    def _block(reason: str, **detail: Any) -> dict[str, Any]:
        return {"status": "CLOSED_BLOCK", "reason": reason, "production_ready": False, "formal_legal_conclusion": False, **detail}
