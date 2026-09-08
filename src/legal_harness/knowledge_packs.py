"""Distilled-pack import: manifest + records, plain local intake (SPLIT-LOCAL-3 §5).

A pack arrives as a directory or a ZIP. The minimum pack is manifest.json +
records.jsonl plus the bodies they reference; the folder layout is whatever
the upstream distiller produced. Import is ordinary file handling:

- no external scripts run during import; archive extraction never writes
  outside the pack store;
- bodies are content-addressed once and referenced many times — one method,
  one body source, no drifting copies across packs;
- re-importing the same content changes nothing; an update only affects the
  records it actually touches;
- a bad record is skipped and reported; it never blocks the unrelated
  records of the same pack;
- a personal practice pack becomes effective through whole-pack confirmation
  ("就用这一版"), recorded as an ordinary working-state entry — no
  certificates, no signatures. An unconfirmed newer version never silently
  replaces the confirmed one.

Tool candidates and rule candidates keep their own identity here: a
``tool_capability`` record is a candidate pool entry, never a wired tool; a
``rule_candidate`` never automatically becomes a JC legal rule.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .runtime.protocol import canonical_json as _canonical

PACK_KINDS = frozenset({"shared_method", "personal_practice", "tool_pack"})
RECORD_KINDS = frozenset({
    "method", "persona", "source_note", "tool_capability", "rule_candidate",
    "expression_example",
})
_LEGACY_KIND_MAP = {
    "experience_method": "method",
    "persona_rule": "persona",
    "expression_example": "expression_example",
}
MANIFEST_REQUIRED = frozenset({"pack_id", "version", "kind", "records_path"})
RECORD_REQUIRED = frozenset({"id", "kind", "title", "source_refs"})
# A zip bomb is a safety boundary, not a workflow cap: generous fixed ceiling.
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
RECORD_REF_FIELDS = frozenset({"pack_id", "version", "record_id", "body_sha256"})


class PackImportError(ValueError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_relative(value: str, *, purpose: str) -> PurePosixPath:
    candidate = PurePosixPath(str(value).replace("\\", "/"))
    if candidate.is_absolute() or ".." in candidate.parts or not candidate.parts:
        raise PackImportError(f"{purpose}_path_invalid:{value}")
    return candidate


@dataclass(frozen=True)
class _NormalizedRecord:
    record_id: str
    kind: str
    original_kind: str
    title: str
    source_refs: list[str]
    body_sha256: str | None
    attributes: dict[str, Any]


class KnowledgePackService:
    """Registry, importer and retrieval for distilled packs (§5.1–§5.3)."""

    def __init__(self, state_root: Path) -> None:
        self.state_root = state_root.resolve()
        self.pack_root = self.state_root / "packs"
        self.content_root = self.pack_root / "content"
        self.index_path = self.pack_root / "index.json"
        self.confirmation_path = self.pack_root / "confirmations.json"

    # ------------------------------------------------------------------
    # Registry
    # ------------------------------------------------------------------

    def _load_index(self) -> dict[str, Any]:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"schema_version": "1.0", "packs": {}}
        if not isinstance(data, dict) or not isinstance(data.get("packs"), dict):
            return {"schema_version": "1.0", "packs": {}}
        return data

    def _save_index(self, index: dict[str, Any]) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.index_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.index_path)

    def packs(self) -> dict[str, Any]:
        return self._load_index()

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------

    def import_pack(self, source: Path) -> dict[str, Any]:
        source = Path(source)
        if zipfile.is_zipfile(source):
            with tempfile.TemporaryDirectory(prefix="lh-pack-") as staging:
                extracted = Path(staging) / "pack"
                self._safe_extract(source, extracted)
                return self._import_directory(extracted)
        if source.is_dir():
            return self._import_directory(source)
        raise PackImportError("pack_source_invalid:directory_or_zip_required")

    def _safe_extract(self, archive_path: Path, target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        total = 0
        with zipfile.ZipFile(archive_path, "r") as archive:
            for info in archive.infolist():
                name = _safe_relative(info.filename, purpose="archive_member")
                # Reject entries that would materialize as links.
                if info.external_attr >> 16 & 0o170000 in (0o120000, 0o140000):
                    raise PackImportError(f"archive_link_member_forbidden:{info.filename}")
                total += max(info.file_size, 0)
                if total > MAX_UNCOMPRESSED_BYTES:
                    raise PackImportError("archive_uncompressed_size_exceeded")
                destination = (target / Path(*name.parts)).resolve()
                if target.resolve() not in destination.parents and destination != target.resolve():
                    raise PackImportError(f"archive_member_escape:{info.filename}")
                if info.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as member, destination.open("wb") as handle:
                    shutil.copyfileobj(member, handle)

    def _import_directory(self, root: Path) -> dict[str, Any]:
        manifest_path = root / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise PackImportError("pack_manifest_missing_or_invalid") from error
        if not isinstance(manifest, dict) or not MANIFEST_REQUIRED <= set(manifest):
            missing = sorted(MANIFEST_REQUIRED - set(manifest if isinstance(manifest, dict) else {}))
            raise PackImportError(f"pack_manifest_fields_missing:{missing}")
        pack_id = str(manifest["pack_id"])
        version = str(manifest["version"])
        kind = str(manifest["kind"])
        if not pack_id.strip() or not version.strip():
            raise PackImportError("pack_identity_invalid")
        if kind not in PACK_KINDS:
            raise PackImportError(f"pack_kind_invalid:{kind}")
        records_relative = _safe_relative(str(manifest["records_path"]), purpose="records")
        records_path = (root / Path(*records_relative.parts)).resolve()
        if root.resolve() not in records_path.parents:
            raise PackImportError("records_path_escape")
        try:
            records_text = records_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise PackImportError("pack_records_unavailable") from error

        imported: list[_NormalizedRecord] = []
        skipped: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for line_number, line in enumerate(records_text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                skipped.append({"id": f"line-{line_number}", "reason": "record_not_json"})
                continue
            try:
                record = self._normalize_record(root, raw)
            except PackImportError as error:
                identity = str(raw.get("id", f"line-{line_number}")) if isinstance(raw, dict) else f"line-{line_number}"
                skipped.append({"id": identity, "reason": str(error)})
                continue
            if record.record_id in seen_ids:
                skipped.append({"id": record.record_id, "reason": "record_id_duplicate"})
                continue
            seen_ids.add(record.record_id)
            imported.append(record)

        self.content_root.mkdir(parents=True, exist_ok=True)
        records_store = self.pack_root / f"{pack_id}.{version}.records.jsonl"
        lines: list[str] = []
        for record in imported:
            lines.append(json.dumps({
                "pack_id": pack_id, "version": version,
                "id": record.record_id, "kind": record.kind,
                "original_kind": record.original_kind, "title": record.title,
                "source_refs": record.source_refs, "body_sha256": record.body_sha256,
                "attributes": record.attributes,
            }, ensure_ascii=False, sort_keys=True))
        content = ("\n".join(lines) + "\n") if lines else ""
        records_hash = _sha256_bytes(content.encode("utf-8"))
        previous = self._load_index()
        pack_entry = previous["packs"].get(pack_id, {"versions": {}})
        unchanged = pack_entry.get("versions", {}).get(version, {}).get("records_sha256") == records_hash
        if not unchanged:
            temporary = records_store.with_suffix(".tmp")
            temporary.write_text(content, encoding="utf-8")
            temporary.replace(records_store)
        previous["packs"][pack_id] = {
            "kind": kind,
            "manifest_extra": {key: value for key, value in manifest.items() if key not in MANIFEST_REQUIRED},
            "versions": {
                **pack_entry.get("versions", {}),
                version: {
                    "imported_at": _now(), "records_sha256": records_hash,
                    "record_count": len(imported), "skipped_count": len(skipped),
                },
            },
        }
        self._save_index(previous)
        confirmed = self._load_confirmations().get(pack_id)
        return {
            "status": "PASS", "pack_id": pack_id, "version": version, "kind": kind,
            "record_count": len(imported), "skipped": skipped, "unchanged": unchanged,
            "confirmed_version": confirmed.get("version") if confirmed else None,
            "note": "unconfirmed new versions never replace a confirmed one",
        }

    def _normalize_record(self, root: Path, raw: Any) -> _NormalizedRecord:
        if not isinstance(raw, dict) or not RECORD_REQUIRED <= set(raw):
            raise PackImportError("record_fields_missing")
        record_id = raw["id"]
        title = raw["title"]
        source_refs = raw["source_refs"]
        if not isinstance(record_id, str) or not record_id.strip():
            raise PackImportError("record_id_invalid")
        if not isinstance(title, str) or not title.strip():
            raise PackImportError("record_title_invalid")
        if not isinstance(source_refs, list) or not source_refs or any(
            not isinstance(item, str) or not item.strip() for item in source_refs
        ):
            # Missing provenance is recorded honestly; it is not fabricated.
            raise PackImportError("record_source_refs_required")
        original_kind = raw["kind"]
        kind = _LEGACY_KIND_MAP.get(str(original_kind), str(original_kind))
        if kind not in RECORD_KINDS:
            raise PackImportError(f"record_kind_invalid:{original_kind}")
        body_sha256: str | None = None
        if raw.get("body") is not None:
            if not isinstance(raw["body"], str) or not raw["body"].strip():
                raise PackImportError("record_body_invalid")
            body_sha256 = self._store_body(raw["body"].encode("utf-8"))
        elif raw.get("body_path"):
            relative = _safe_relative(str(raw["body_path"]), purpose="body")
            body_file = (root / Path(*relative.parts)).resolve()
            if root.resolve() not in body_file.parents or not body_file.is_file():
                raise PackImportError("record_body_path_invalid")
            data = body_file.read_bytes()
            start = raw.get("body_start")
            end = raw.get("body_end")
            if start is not None or end is not None:
                if (
                    not isinstance(start, int) or not isinstance(end, int)
                    or start < 0 or end <= start or end > len(data)
                ):
                    raise PackImportError("record_body_range_invalid")
                data = data[start:end]
            body_sha256 = self._store_body(data)
        else:
            raise PackImportError("record_body_missing")
        attributes = {
            key: value for key, value in raw.items()
            if key not in RECORD_REQUIRED | {"body", "body_path", "body_start", "body_end"}
        }
        if "route_keys" in attributes:
            route_keys = attributes["route_keys"]
            if not isinstance(route_keys, list) or any(not isinstance(item, str) for item in route_keys):
                raise PackImportError("record_route_keys_invalid")
        return _NormalizedRecord(
            record_id=record_id, kind=kind, original_kind=str(original_kind),
            title=title, source_refs=list(source_refs), body_sha256=body_sha256,
            attributes=attributes,
        )

    def _store_body(self, data: bytes) -> str:
        digest = _sha256_bytes(data)
        target = self.content_root / digest
        if not target.exists():
            self.content_root.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(".tmp")
            temporary.write_bytes(data)
            temporary.replace(target)
        return digest

    # ------------------------------------------------------------------
    # Whole-pack confirmation (§5.2)
    # ------------------------------------------------------------------

    def _load_confirmations(self) -> dict[str, Any]:
        try:
            data = json.loads(self.confirmation_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def confirm(self, pack_id: str, version: str, *, user_statement: str = "就用这一版") -> dict[str, Any]:
        index = self._load_index()
        entry = index["packs"].get(pack_id)
        if entry is None or version not in entry.get("versions", {}):
            raise PackImportError("pack_version_not_imported")
        confirmations = self._load_confirmations()
        confirmations[pack_id] = {
            "version": version, "confirmed_at": _now(),
            "user_statement": user_statement,
        }
        self.confirmation_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.confirmation_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(confirmations, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.confirmation_path)
        return {"status": "ACCEPTED", "pack_id": pack_id, "confirmed_version": version}

    def confirmed(self, pack_id: str) -> dict[str, Any] | None:
        return self._load_confirmations().get(pack_id)

    # ------------------------------------------------------------------
    # Retrieval (§5.3, §7)
    # ------------------------------------------------------------------

    def _iter_records(self) -> list[dict[str, Any]]:
        index = self._load_index()
        records: list[dict[str, Any]] = []
        for pack_id, entry in index["packs"].items():
            for version in entry.get("versions", {}):
                store = self.pack_root / f"{pack_id}.{version}.records.jsonl"
                if not store.is_file():
                    continue
                for line in store.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        records.append(json.loads(line))
        return records

    def search(
        self, query: str, *, kind: str | None = None, pack_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Short descriptors first (§7): the caller picks, then reads full bodies."""
        if not isinstance(query, str) or len(query.strip()) < 2:
            raise ValueError("pack_search_query_too_short")
        needle = query.strip().lower()
        results: list[dict[str, Any]] = []
        for record in self._iter_records():
            if kind is not None and record["kind"] != kind:
                continue
            if pack_id is not None and record["pack_id"] != pack_id:
                continue
            title = record["title"].lower()
            if needle in title or title in needle or any(
                needle in str(value).lower() for value in record.get("attributes", {}).values()
            ):
                results.append({
                    "pack_id": record["pack_id"], "version": record["version"],
                    "record_id": record["id"], "kind": record["kind"],
                    "title": record["title"], "source_refs": record["source_refs"],
                    "body_sha256": record["body_sha256"],
                    "route_keys": record.get("attributes", {}).get("route_keys", []),
                })
        return results

    def read_record(self, reference: dict[str, Any]) -> dict[str, Any]:
        # Search descriptors are supersets of the reference fields; the four
        # identity fields are what matters, extra display keys are ignored.
        if not isinstance(reference, dict) or not RECORD_REF_FIELDS <= set(reference):
            raise ValueError("record_ref_fields_not_closed")
        for record in self._iter_records():
            if (
                record["pack_id"] == reference["pack_id"]
                and record["version"] == reference["version"]
                and record["id"] == reference["record_id"]
            ):
                if record["body_sha256"] != reference["body_sha256"]:
                    raise ValueError("record_body_hash_drift")
                body_path = self.content_root / record["body_sha256"]
                data = body_path.read_bytes()
                if _sha256_bytes(data) != record["body_sha256"]:
                    raise ValueError("record_body_corrupt")
                return {
                    "status": "PASS",
                    "pack_id": record["pack_id"], "version": record["version"],
                    "record_id": record["id"], "kind": record["kind"],
                    "original_kind": record["original_kind"], "title": record["title"],
                    "source_refs": record["source_refs"],
                    "attributes": record.get("attributes", {}),
                    "body": data.decode("utf-8"),
                    "body_sha256": record["body_sha256"],
                }
        raise ValueError("record_not_found")
