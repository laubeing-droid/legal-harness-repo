"""Document Vault: secure storage, organization, and bulk analysis for legal documents.

Features:
- Ingest: import documents (DOCX, PDF, MD) with metadata extraction
- Index: full-text search index for case documents
- Classify: auto-classify by document type (litigation/evidence/contract/etc)
- Query: search by metadata, content, or document type
- Track: maintain document version history
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Document-type classification rules
# ---------------------------------------------------------------------------

_CLASSIFY_RULES: list[tuple[str, list[str]]] = [
    ("litigation", ["起诉状", "答辩状", "上诉状", "反诉状", "诉讼", "原告", "被告", "案由"]),
    ("evidence", ["证据", "证明", "物证", "书证", "证人证言", "鉴定意见"]),
    ("contract", ["合同", "协议", "契约", "甲方", "乙方", "标的"]),
    ("legal_opinion", ["法律意见", "律师函", "法律建议", "风险提示"]),
    ("judgment", ["判决书", "裁定书", "调解书", "裁决书", "本院认为"]),
    ("regulation", ["法规", "条例", "规定", "办法", "细则"]),
    ("correspondence", ["函", "通知", "回复", "告知书"]),
]

_CLASSIFY_FALLBACK = "other"


class Vault:
    """Document Vault — secure storage, organization, and bulk analysis."""

    def __init__(self, vault_root: Path) -> None:
        self.root = Path(vault_root)
        self._ensure_structure()

    # -- structure ----------------------------------------------------------

    def _ensure_structure(self) -> None:
        for sub in ("documents", "index", "metadata"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        manifest = self.root / "manifest.json"
        if not manifest.exists():
            manifest.write_text(
                json.dumps({"version": 1, "documents": {}}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    # -- manifest -----------------------------------------------------------

    def _load_manifest(self) -> dict[str, Any]:
        return json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))

    def _save_manifest(self, manifest: dict[str, Any]) -> None:
        (self.root / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # -- text extraction ----------------------------------------------------

    @staticmethod
    def _extract_docx(path: Path) -> str:
        """Extract text from .docx by reading word/document.xml."""
        try:
            with zipfile.ZipFile(path, "r") as zf:
                xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
            # Strip XML tags, keep text
            text = re.sub(r"<[^>]+>", " ", xml)
            text = re.sub(r"\s+", " ", text).strip()
            return text
        except Exception as exc:
            return f"[extraction_error: {exc}]"

    @staticmethod
    def _extract_pdf(path: Path) -> str:
        """Extract text from PDF via pdftotext if available."""
        try:
            result = subprocess.run(
                ["pdftotext", "-q", str(path), "-"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
            return "extraction_pending"
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return "extraction_pending"

    @staticmethod
    def _extract_text(path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix == ".docx":
            return Vault._extract_docx(path)
        elif suffix == ".pdf":
            return Vault._extract_pdf(path)
        elif suffix in (".md", ".txt"):
            return path.read_text(encoding="utf-8", errors="replace")
        else:
            return f"[unsupported_format: {suffix}]"

    # -- classification -----------------------------------------------------

    @staticmethod
    def classify(file_path: Path) -> str:
        """Auto-classify document type based on filename and content keywords."""
        name = file_path.name
        # Quick filename check first
        for doc_type, keywords in _CLASSIFY_RULES:
            if any(kw in name for kw in keywords):
                return doc_type
        # Content-based check
        text = Vault._extract_text(file_path)
        if text and not text.startswith("[") and text != "extraction_pending":
            for doc_type, keywords in _CLASSIFY_RULES:
                if any(kw in text for kw in keywords):
                    return doc_type
        return _CLASSIFY_FALLBACK

    # -- ingest -------------------------------------------------------------

    def ingest(self, file_path: Path, metadata: dict | None = None) -> str:
        """Import a document, extract text, build index, return doc_id."""
        file_path = Path(file_path)
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        metadata = metadata or {}

        # Generate stable doc_id
        stat = file_path.stat()
        hash_input = f"{file_path.name}:{stat.st_size}:{stat.st_mtime_ns}"
        doc_id = hashlib.sha256(hash_input.encode()).hexdigest()[:16]

        # Copy original file
        dest = self.root / "documents" / f"{doc_id}{file_path.suffix}"
        shutil.copy2(file_path, dest)

        # Extract text
        text = self._extract_text(file_path)

        # Auto-classify
        doc_type = metadata.get("doc_type") or self.classify(file_path)

        # Build metadata record
        record: dict[str, Any] = {
            "doc_id": doc_id,
            "original_name": file_path.name,
            "stored_path": str(dest),
            "doc_type": doc_type,
            "file_size": stat.st_size,
            "ingested_at": datetime.now().isoformat(),
            "text_excerpt": text[:500],
            "full_text_path": None,
            **metadata,
        }

        # Store full text for search
        if text and not text.startswith("[") and text != "extraction_pending":
            text_path = self.root / "index" / f"{doc_id}.txt"
            text_path.write_text(text, encoding="utf-8")
            record["full_text_path"] = str(text_path)

        # Save metadata
        meta_path = self.root / "metadata" / f"{doc_id}.json"
        meta_path.write_text(
            json.dumps(record, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # Update manifest
        manifest = self._load_manifest()
        manifest["documents"][doc_id] = {
            "original_name": file_path.name,
            "doc_type": doc_type,
            "stored_path": str(dest),
            "ingested_at": record["ingested_at"],
        }
        self._save_manifest(manifest)

        return doc_id

    # -- search -------------------------------------------------------------

    def search(self, query: str, doc_type: str | None = None) -> list[dict]:
        """Full-text search across indexed documents."""
        results: list[dict] = []
        query_lower = query.lower()
        manifest = self._load_manifest()

        for doc_id, info in manifest["documents"].items():
            if doc_type and info.get("doc_type") != doc_type:
                continue

            meta_path = self.root / "metadata" / f"{doc_id}.json"
            if not meta_path.exists():
                continue
            record = json.loads(meta_path.read_text(encoding="utf-8"))

            # Search in excerpt and full text
            searchable = record.get("text_excerpt", "").lower()
            full_text_path = record.get("full_text_path")
            if full_text_path:
                try:
                    searchable = Path(full_text_path).read_text(
                        encoding="utf-8", errors="replace"
                    ).lower()
                except OSError:
                    pass

            if query_lower in searchable:
                # Find snippet around match
                idx = searchable.find(query_lower)
                start = max(0, idx - 50)
                end = min(len(searchable), idx + len(query_lower) + 100)
                snippet = searchable[start:end]

                results.append({
                    "doc_id": doc_id,
                    "original_name": info["original_name"],
                    "doc_type": info["doc_type"],
                    "snippet": snippet,
                    "score": 1.0,  # simple binary scoring
                })

        # Sort by score (all 1.0 for now) then by name
        results.sort(key=lambda r: r["original_name"])
        return results

    # -- get metadata -------------------------------------------------------

    def get_metadata(self, doc_id: str) -> dict:
        """Retrieve metadata for a specific document."""
        meta_path = self.root / "metadata" / f"{doc_id}.json"
        if not meta_path.exists():
            raise KeyError(f"Document not found: {doc_id}")
        return json.loads(meta_path.read_text(encoding="utf-8"))

    # -- list documents -----------------------------------------------------

    def list_documents(self, doc_type: str | None = None, limit: int = 100) -> list[dict]:
        """List documents, optionally filtered by type."""
        manifest = self._load_manifest()
        docs: list[dict] = []
        for doc_id, info in manifest["documents"].items():
            if doc_type and info.get("doc_type") != doc_type:
                continue
            docs.append({"doc_id": doc_id, **info})
            if len(docs) >= limit:
                break
        docs.sort(key=lambda d: d.get("ingested_at", ""), reverse=True)
        return docs

    # -- stats --------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        """Return vault statistics."""
        manifest = self._load_manifest()
        docs = manifest["documents"]
        type_counts: dict[str, int] = {}
        total_size = 0
        for info in docs.values():
            dt = info.get("doc_type", "other")
            type_counts[dt] = type_counts.get(dt, 0) + 1
            stored = Path(info.get("stored_path", ""))
            if stored.exists():
                total_size += stored.stat().st_size
        return {
            "total_documents": len(docs),
            "by_type": type_counts,
            "total_size_bytes": total_size,
            "total_size_mb": round(total_size / (1024 * 1024), 2),
        }
