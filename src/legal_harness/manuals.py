"""Production practice manual indexing, search and exact-section reads."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .runtime.protocol import canonical_json as _canonical


ROOT = Path(__file__).resolve().parents[2]
ROUTING_FIELDS = frozenset({
    "schema_version", "authority", "formal_root", "layers", "business_routes",
    "special_placements", "search",
})
FORBIDDEN_ROUTING_KEYS = frozenset({
    "agent", "agent_id", "client", "matter", "node", "consumer", "legal_conclusion",
})
FORBIDDEN_MACHINE_PATTERN = re.compile(
    r"(?im)(?:^---\s*$|\b(?:method|candidate|agent|node|provider|tool|gate)_?id\s*:|"
    r"\b(?:status|sha256|frontmatter)\s*:|"
    r"(?:agent|node|provider|tool|gate|skill|workflow|playbook|methodids?|trackbevidence|"
    r"crosscaseevidence|gap-log|roottemplates|legalhold|signoff|capability|tavily|mcp|"
    r"(?:send|receive)模式|step-\d+|标记为review|active规则))"
)
PLACEHOLDER_PATTERN = re.compile(
    r"(?i)\b(?:TODO|FIXME)\b|\{\{.*?\}\}|\{[A-Z][A-Z0-9_-]*\}|"
    r"\[(?:SME|VERIFY|待补)[^]]*\]|待用户|占位符"
)
LOCAL_PATH_PATTERN = re.compile(r"(?i)(?:[A-Z]:\\|/Users/|/home/|\\\\[^\\\s]+\\)")
PRIVACY_PATTERN = re.compile(
    r"(?:[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)|"
    r"(?<!\d)\d{17}[\dXx](?!\d)|\b(?:10|127|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){1,2}\b)"
)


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


def _sections(path: str, raw: bytes) -> list[dict[str, Any]]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"manual_not_utf8:{path}") from error
    if FORBIDDEN_MACHINE_PATTERN.search(text):
        raise ValueError(f"manual_machine_metadata_forbidden:{path}")
    if PLACEHOLDER_PATTERN.search(text):
        raise ValueError(f"manual_placeholder_forbidden:{path}")
    if LOCAL_PATH_PATTERN.search(text):
        raise ValueError(f"manual_local_path_forbidden:{path}")
    if PRIVACY_PATTERN.search(text):
        raise ValueError(f"manual_privacy_forbidden:{path}")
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
    body = re.sub(r"(?m)^#{1,6}\s+.*$", "", text).strip()
    if len(body) < 12:
        raise ValueError(f"manual_substantive_body_missing:{path}")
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
        self._routing_sha256 = _hash(_canonical(self.routing))

    @property
    def index_path(self) -> Path:
        return self.state_root / "manuals/index.json"

    def _index_identity(self) -> str | None:
        """Quick change probe over the manual file manifest (plan v2.3 §17.1).

        Path + size + mtime_ns per file plus the routing hash; any stat error,
        symlink or missing tree returns None to force a full rebuild that
        recomputes the formal content hashes. Content hashes stay the only
        formal identity; an immutable installed tree simply keeps this probe
        stable so the same package identity reuses the index.
        """
        entries: list[Any] = []
        try:
            paths = sorted(self.formal_root.rglob("*.md")) if self.formal_root.is_dir() else []
            for path in paths:
                if path.is_symlink():
                    return None
                stat = path.stat()
                entries.append([
                    path.resolve().relative_to(self.repository_root).as_posix(),
                    stat.st_size, stat.st_mtime_ns,
                ])
        except OSError:
            return None
        return _hash(_canonical({
            "routing_sha256": self._routing_sha256,
            "formal_root": self.formal_root.as_posix(), "files": entries,
        }))

    def _reusable_index(self, identity: str | None) -> dict[str, Any] | None:
        """Return the cached readiness summary only when nothing changed."""
        if identity is None or not self.index_path.is_file():
            return None
        try:
            stored = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(stored, dict) or set(stored) != {
            "schema_version", "routing_sha256", "identity_sha256", "algorithm",
            "documents", "index_sha256",
        }:
            return None
        if stored["schema_version"] != "1.0" or stored["routing_sha256"] != self._routing_sha256:
            return None
        if stored["identity_sha256"] != identity:
            return None
        documents = stored["documents"]
        if not isinstance(documents, list) or not documents:
            return None
        body = {key: stored[key] for key in stored if key != "index_sha256"}
        if _hash(_canonical(body)) != stored["index_sha256"]:
            return None
        return {"status": "PASS", "document_count": len(documents),
                "index_ref": "state://manuals/index.json",
                "index_sha256": stored["index_sha256"]}

    def build_index(self) -> dict[str, Any]:
        identity = self._index_identity()
        reusable = self._reusable_index(identity)
        if reusable is not None:
            return reusable
        paths = sorted(self.formal_root.rglob("*.md")) if self.formal_root.is_dir() else []
        if not paths:
            return self._block("manuals_missing")
        allowed_files = {self.routing["layers"]["L1"]}
        allowed_prefixes = [
            self.routing["layers"]["L2"], *self.routing["layers"]["L3"],
            self.routing["layers"]["conditional_annex"],
        ]
        documents: list[dict[str, Any]] = []
        for path in paths:
            resolved = path.resolve()
            if self.formal_root not in resolved.parents or path.is_symlink():
                raise ValueError("manual_path_not_regular")
            relative = resolved.relative_to(self.repository_root).as_posix()
            if relative not in allowed_files and not any(relative.startswith(prefix + "/") for prefix in allowed_prefixes):
                raise ValueError(f"manual_route_not_closed:{relative}")
            raw = resolved.read_bytes()
            digest = _hash(raw)
            documents.append({
                "path": relative, "sha256": digest, "bytes": len(raw),
                "sections": _sections(relative, raw),
            })
        index = {
            "schema_version": "1.0", "routing_sha256": self._routing_sha256,
            "identity_sha256": identity,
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
                        "schema_version": "1.0", "path": document["path"], "document_sha256": document["sha256"],
                        "title": section["title"], "section_sha256": section["section_sha256"],
                        "start_byte": section["start_byte"], "end_byte": section["end_byte"],
                    }
                    ranked.append(((-exact, -overlap, document["path"], section["title"]), locator))
        candidates = [locator for _key, locator in sorted(ranked, key=lambda item: item[0])[:budget]]
        receipt_base = {"query": query.strip(), "budget": budget, "business_area": business_area, "index_sha256": index["index_sha256"], "candidates": candidates}
        return {"status": "PASS", **receipt_base, "search_receipt_sha256": _hash(_canonical(receipt_base))}

    def read_section(self, locator: dict[str, Any]) -> dict[str, Any]:
        required = {"schema_version", "path", "document_sha256", "title", "section_sha256", "start_byte", "end_byte"}
        if not isinstance(locator, dict) or set(locator) != required:
            raise ValueError("manual_locator_fields_not_closed")
        if locator["schema_version"] != "1.0":
            raise ValueError("manual_locator_version_invalid")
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
        heading = re.match(r"^#{1,6}\s+(.+?)\s*(?:\r?\n|$)", text)
        if heading is None or heading.group(1) != locator["title"]:
            raise ValueError("manual_locator_title_drift")
        receipt = {
            "path": locator["path"], "title": locator["title"],
            "document_sha256": locator["document_sha256"], "section_sha256": locator["section_sha256"],
            "start_byte": start, "end_byte": end,
        }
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
