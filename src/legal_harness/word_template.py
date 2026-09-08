"""Hash-bound external DOCX templates with content-control-only mutation."""

from __future__ import annotations

import hashlib
import html
import os
import re
import unicodedata
import zipfile
from xml.etree import ElementTree
from pathlib import Path
from typing import Any

from . import workbuddy_yaml
from .governance.keys import has_link_component
from .runtime.protocol import sha256_file as _sha256

ENV_TEMPLATE_ROOT = "LH_WORD_TEMPLATE_ROOT"
TEMPLATE_MAP_NAME = "template-map.yaml"
DOCUMENT_XML = "word/document.xml"
CONTENT_KINDS = {"text", "paragraphs", "list", "table"}
UNRESOLVED = re.compile(r"\{\{[^{}]+\}\}|【[^】]+】")


class WordTemplateError(RuntimeError):
    pass


def template_root_from_env() -> Path | None:
    raw = os.environ.get(ENV_TEMPLATE_ROOT)
    if raw is None:
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise WordTemplateError("open_gap/template_root_invalid:absolute_required")
    if has_link_component(candidate):
        raise WordTemplateError("open_gap/template_root_invalid:symlink_forbidden")
    if not candidate.is_dir():
        raise WordTemplateError("open_gap/template_root_invalid:directory_required")
    return candidate.resolve(strict=True)


def load_template_map(root: Path) -> dict[str, dict[str, Any]]:
    root = root.resolve()
    map_path = root / TEMPLATE_MAP_NAME
    if not map_path.is_file():
        raise WordTemplateError(f"open_gap/template_map_missing:{map_path}")
    data = workbuddy_yaml.safe_load_path(map_path)
    if not isinstance(data, dict) or set(data) != {"schema_version", "document_types"} or data["schema_version"] != "1.0":
        raise WordTemplateError("open_gap/template_map_invalid:root")
    raw_types = data["document_types"]
    if not isinstance(raw_types, dict):
        raise WordTemplateError("open_gap/template_map_invalid:document_types")
    result: dict[str, dict[str, Any]] = {}
    for document_type, raw_spec in raw_types.items():
        if not isinstance(raw_spec, dict) or set(raw_spec) != {"template_id", "template_file", "template_sha256", "slots"}:
            raise WordTemplateError(f"open_gap/template_map_invalid:{document_type}:fields")
        template_file = raw_spec["template_file"]
        if not isinstance(template_file, str) or not template_file.lower().endswith(".docx"):
            raise WordTemplateError(f"open_gap/template_map_invalid:{document_type}:file")
        resolved = (root / template_file).resolve()
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise WordTemplateError(f"open_gap/template_path_escape:{document_type}") from exc
        if not isinstance(raw_spec["template_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", raw_spec["template_sha256"]):
            raise WordTemplateError(f"open_gap/template_map_invalid:{document_type}:hash")
        slots = raw_spec["slots"]
        if not isinstance(slots, list) or not slots:
            raise WordTemplateError(f"open_gap/template_map_invalid:{document_type}:slots")
        normalized: list[dict[str, str]] = []
        names: set[str] = set()
        for slot in slots:
            if not isinstance(slot, dict) or set(slot) != {"slot_name", "content_kind"}:
                raise WordTemplateError(f"open_gap/template_map_invalid:{document_type}:slot_fields")
            name, kind = slot["slot_name"], slot["content_kind"]
            if not isinstance(name, str) or not name or name in names or kind not in CONTENT_KINDS:
                raise WordTemplateError(f"open_gap/template_map_invalid:{document_type}:slot")
            names.add(name)
            normalized.append({"slot_name": name, "content_kind": kind})
        result[str(document_type)] = {"template_id": raw_spec["template_id"], "template_file": template_file, "template_sha256": raw_spec["template_sha256"], "slots": normalized}
    return result


def _find_sdt_blocks(xml: str) -> list[tuple[int, int, str]]:
    token = re.compile(r"<w:sdt(?:\s[^>]*)?>|</w:sdt>")
    stack: list[re.Match[str]] = []
    found: list[tuple[int, int, str]] = []
    for match in token.finditer(xml):
        if match.group().startswith("</"):
            if not stack:
                raise WordTemplateError("open_gap/template_ooxml_invalid:sdt")
            start = stack.pop()
            if stack:
                continue
            block = xml[start.start():match.end()]
            pr = re.search(r"<w:sdtPr\b[^>]*>(.*?)</w:sdtPr>", block, re.S)
            content = re.search(r"<w:sdtContent\b[^>]*>(.*?)</w:sdtContent>", block, re.S)
            if not pr or not content:
                continue
            alias = re.search(r'<w:(?:alias|tag)\b[^>]*\bw:val="([^"]+)"', pr.group(1))
            if alias:
                found.append((start.start() + content.start(1), start.start() + content.end(1), html.unescape(alias.group(1))))
        else:
            stack.append(match)
    if stack:
        raise WordTemplateError("open_gap/template_ooxml_invalid:sdt_unclosed")
    return found


def _p(text: str, style_id: str | None = None, num_id: str | None = None, level: int = 0) -> str:
    parts: list[str] = []
    if style_id:
        parts.append(f'<w:pStyle w:val="{html.escape(style_id)}"/>')
    if num_id:
        parts.append(f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="{html.escape(num_id)}"/></w:numPr>')
    ppr = f"<w:pPr>{''.join(parts)}</w:pPr>" if parts else ""
    escaped = html.escape(text)
    space = ' xml:space="preserve"' if text[:1].isspace() or text[-1:].isspace() else ""
    return f"<w:p>{ppr}<w:r><w:t{space}>{escaped}</w:t></w:r></w:p>"


def _validate_style(styles: str, style_id: str) -> None:
    if not isinstance(style_id, str) or not re.search(r'<w:style\b[^>]*\bw:styleId="' + re.escape(style_id) + r'"', styles):
        raise WordTemplateError(f"open_gap/template_style_missing:{style_id}")


def _render_value(kind: str, value: Any, styles: str, numbering: str) -> str:
    if not isinstance(value, dict) or value.get("kind") != kind:
        raise WordTemplateError(f"open_gap/slot_value_invalid:{kind}")
    if kind == "text":
        if set(value) != {"kind", "text"} or not isinstance(value["text"], str):
            raise WordTemplateError("open_gap/slot_value_invalid:text")
        return _p(value["text"])
    if kind == "paragraphs":
        if set(value) != {"kind", "items", "style_id"} or not isinstance(value["items"], list):
            raise WordTemplateError("open_gap/slot_value_invalid:paragraphs")
        _validate_style(styles, value["style_id"])
        return "".join(_p(str(item), value["style_id"]) for item in value["items"])
    if kind == "list":
        if set(value) != {"kind", "items", "style_id", "num_id", "level"} or not isinstance(value["items"], list):
            raise WordTemplateError("open_gap/slot_value_invalid:list")
        _validate_style(styles, value["style_id"])
        if not isinstance(value["num_id"], str) or not re.search(r'<w:num\b[^>]*\bw:numId="' + re.escape(value["num_id"]) + r'"', numbering):
            raise WordTemplateError(f"open_gap/template_numbering_missing:{value.get('num_id')}")
        if not isinstance(value["level"], int) or not 0 <= value["level"] <= 8:
            raise WordTemplateError("open_gap/slot_value_invalid:list_level")
        return "".join(_p(str(item), value["style_id"], value["num_id"], value["level"]) for item in value["items"])
    if set(value) != {"kind", "rows", "style_id"} or not isinstance(value["rows"], list) or not value["rows"]:
        raise WordTemplateError("open_gap/slot_value_invalid:table")
    _validate_style(styles, value["style_id"])
    width = len(value["rows"][0]) if isinstance(value["rows"][0], list) else 0
    if width == 0 or any(not isinstance(row, list) or len(row) != width for row in value["rows"]):
        raise WordTemplateError("open_gap/slot_value_invalid:table_shape")
    rows = "".join("<w:tr>" + "".join(f"<w:tc>{_p(str(cell))}</w:tc>" for cell in row) + "</w:tr>" for row in value["rows"])
    return f'<w:tbl><w:tblPr><w:tblStyle w:val="{html.escape(value["style_id"])}"/></w:tblPr>{rows}</w:tbl>'


def protected_fingerprint(path: Path, slot_names: set[str]) -> str:
    digest = hashlib.sha256()
    with zipfile.ZipFile(path, "r") as archive:
        for name in sorted(archive.namelist()):
            data = archive.read(name)
            if name == DOCUMENT_XML:
                xml = data.decode("utf-8")
                for start, end, slot_name in sorted(_find_sdt_blocks(xml), reverse=True):
                    if slot_name in slot_names:
                        xml = xml[:start] + f"__CONTROLLED_SLOT__{slot_name}" + xml[end:]
                data = xml.encode("utf-8")
            digest.update(name.encode("utf-8") + b"\0" + data)
    return digest.hexdigest()


def _privacy_and_placeholder_check(path: Path, forbidden_values: list[str]) -> None:
    # Legitimate OOXML parts never carry a DTD; refusing them up front closes
    # entity-expansion payloads before any parser sees the bytes.
    dtd_markers = re.compile(rb"(?i)<!DOCTYPE|<!ENTITY")
    with zipfile.ZipFile(path, "r") as archive:
        for name in archive.namelist():
            if name.endswith((".xml", ".rels")):
                data = archive.read(name)
                if dtd_markers.search(data):
                    raise WordTemplateError(f"open_gap/template_dtd_forbidden:{name}")
                try:
                    root = ElementTree.fromstring(data)
                except (ElementTree.ParseError, UnicodeError) as exc:
                    raise WordTemplateError(f"open_gap/template_ooxml_invalid:{name}") from exc
                if name.endswith(".rels") and any(
                    attribute.rsplit("}", 1)[-1].rsplit(":", 1)[-1] == "TargetMode"
                    and value.strip().casefold() == "external"
                    for element in root.iter()
                    for attribute, value in element.attrib.items()
                ):
                    raise WordTemplateError(f"open_gap/external_relationship_forbidden:{name}")
                text = unicodedata.normalize("NFC", "".join(root.itertext()))
                if UNRESOLVED.search(text):
                    raise WordTemplateError(f"open_gap/template_placeholder_unclosed:{name}")
                if any(
                    value and unicodedata.normalize("NFC", value) in text
                    for value in forbidden_values
                ):
                    raise WordTemplateError(f"open_gap/privacy_violation:{name}")


def apply_external_template(root: Path, document_type: str, target_path: Path, fills: dict[str, Any], *, forbidden_values: list[str] | None = None) -> dict[str, Any]:
    root = root.resolve()
    spec = load_template_map(root).get(document_type)
    if spec is None:
        raise WordTemplateError(f"open_gap/template_missing:{document_type}")
    template = (root / spec["template_file"]).resolve()
    if not template.is_file():
        raise WordTemplateError(f"open_gap/template_missing:{template}")
    actual_template_hash = _sha256(template)
    if actual_template_hash != spec["template_sha256"]:
        raise WordTemplateError("open_gap/template_hash_drift")
    target = target_path.resolve()
    if target.exists():
        raise WordTemplateError(f"output_exists_refused:{target}")
    slots = spec["slots"]
    expected_names = {slot["slot_name"] for slot in slots}
    if set(fills) != expected_names:
        raise WordTemplateError("open_gap/template_slot_fill_mismatch")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with zipfile.ZipFile(template, "r") as source:
            document = source.read(DOCUMENT_XML).decode("utf-8")
            styles = source.read("word/styles.xml").decode("utf-8")
            numbering = source.read("word/numbering.xml").decode("utf-8")
            by_name: dict[str, list[tuple[int, int]]] = {}
            for start, end, name in _find_sdt_blocks(document):
                by_name.setdefault(name, []).append((start, end))
            replacements: list[tuple[int, int, str]] = []
            for slot in slots:
                matches = by_name.get(slot["slot_name"], [])
                if len(matches) != 1:
                    raise WordTemplateError(f"open_gap/template_content_control_invalid:{slot['slot_name']}")
                start, end = matches[0]
                replacements.append((start, end, _render_value(slot["content_kind"], fills[slot["slot_name"]], styles, numbering)))
            for start, end, rendered in sorted(replacements, reverse=True):
                document = document[:start] + rendered + document[end:]
            with zipfile.ZipFile(temporary, "w") as output:
                for info in source.infolist():
                    output.writestr(info, document.encode("utf-8") if info.filename == DOCUMENT_XML else source.read(info.filename))
        if protected_fingerprint(template, expected_names) != protected_fingerprint(temporary, expected_names):
            raise WordTemplateError("open_gap/template_protected_structure_changed")
        _privacy_and_placeholder_check(temporary, forbidden_values or [])
        output_hash = _sha256(temporary)
        os.replace(temporary, target)
    except WordTemplateError:
        temporary.unlink(missing_ok=True)
        raise
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        raise WordTemplateError(f"open_gap/template_apply_failed:{exc}") from exc
    if _sha256(template) != actual_template_hash:
        target.unlink(missing_ok=True)
        raise WordTemplateError("open_gap/template_source_mutated")
    return {"status": "APPLIED", "template_id": spec["template_id"], "template": str(template), "target": str(target), "template_sha256": actual_template_hash, "output_sha256": output_hash, "filled_slots": sorted(expected_names), "protected_fingerprint_unchanged": True, "privacy_passed": True, "placeholder_zero": True}


def apply_default_style(document_type: str, label: str, target_path: Path, fills: dict[str, Any], *, forbidden_values: list[str] | None = None) -> dict[str, Any]:
    """Render fills into a plain default-style DOCX when no user template covers
    the document type. The output is honestly marked as default style: it is a
    usable deliverable, never a claim that this is the user's own template."""
    from docx import Document

    target = target_path.resolve()
    if target.exists():
        raise WordTemplateError(f"output_exists_refused:{target}")
    if not isinstance(fills, dict) or not fills:
        raise WordTemplateError("open_gap/default_style_fills_invalid")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        document = Document()
        document.add_heading(label or document_type, level=0)
        for slot_name, value in fills.items():
            document.add_heading(str(slot_name), level=1)
            if not isinstance(value, dict) or "kind" not in value:
                raise WordTemplateError(f"open_gap/slot_value_invalid:{slot_name}")
            kind = value["kind"]
            if kind == "text":
                document.add_paragraph(str(value.get("text", "")))
            elif kind == "paragraphs":
                for item in value.get("items", []):
                    document.add_paragraph(str(item))
            elif kind == "list":
                for item in value.get("items", []):
                    document.add_paragraph(str(item), style="List Number")
            elif kind == "table":
                rows = value.get("rows") or []
                if rows:
                    table = document.add_table(rows=len(rows), cols=len(rows[0]))
                    table.style = "Table Grid"
                    for row_index, row in enumerate(rows):
                        for column_index, cell in enumerate(row):
                            table.cell(row_index, column_index).text = str(cell)
            else:
                raise WordTemplateError(f"open_gap/slot_value_invalid:{kind}")
        document.save(str(temporary))
        _privacy_and_placeholder_check(temporary, forbidden_values or [])
        output_hash = _sha256(temporary)
        os.replace(temporary, target)
    except WordTemplateError:
        temporary.unlink(missing_ok=True)
        raise
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        raise WordTemplateError(f"open_gap/default_style_apply_failed:{exc}") from exc
    return {
        "status": "APPLIED", "template_id": None, "template": None, "target": str(target),
        "template_sha256": None, "output_sha256": output_hash,
        "filled_slots": sorted(fills), "style_source": "default_style",
        "privacy_passed": True, "placeholder_zero": True,
    }


def final_document_check(
    path: Path, forbidden_values: list[str],
    *, allow_comments: bool = False, allow_revisions: bool = False,
) -> dict[str, Any]:
    """Check the actual delivered file: body, tables, headers/footers, text
    boxes, comments, revisions and hidden residue are scanned for real
    (SPLIT-LOCAL-3 §13). The caller passes the exact file it will hand over,
    so checking A and delivering B is impossible here."""
    from docx import Document

    resolved = path.resolve()
    if not resolved.is_file() or resolved.is_symlink():
        raise WordTemplateError(f"final_check/file_invalid:{resolved}")
    # Legitimate OOXML parts never carry a DTD; refuse them before parsing.
    dtd_markers = re.compile(rb"(?i)<!DOCTYPE|<!ENTITY")
    findings: list[str] = []
    with zipfile.ZipFile(resolved, "r") as archive:
        names = set(archive.namelist())
        scanned_parts = 0
        for name in sorted(names):
            if not name.endswith((".xml", ".rels")):
                continue
            data = archive.read(name)
            if dtd_markers.search(data):
                raise WordTemplateError(f"final_check/dtd_forbidden:{name}")
            try:
                root = ElementTree.fromstring(data)
            except (ElementTree.ParseError, UnicodeError) as exc:
                raise WordTemplateError(f"final_check/ooxml_invalid:{name}") from exc
            text = unicodedata.normalize("NFC", "".join(root.itertext()))
            scanned_parts += 1
            if UNRESOLVED.search(text):
                raise WordTemplateError(f"final_check/work_placeholder_residue:{name}")
            if any(value and unicodedata.normalize("NFC", value) in text for value in forbidden_values):
                raise WordTemplateError(f"final_check/forbidden_value_residue:{name}")
        comments_present = bool(
            names & {"word/comments.xml", "word/commentsExtended.xml", "word/commentsIds.xml"}
        )
        if comments_present and not allow_comments:
            findings.append("comments_present")
        for name in sorted(names):
            if not name.endswith(".xml") or not name.startswith("word/"):
                continue
            body = archive.read(name).decode("utf-8", errors="strict")
            if re.search(r"<w:vanish\b", body):
                raise WordTemplateError(f"final_check/hidden_text_residue:{name}")
            if not allow_revisions and re.search(r"<w:(?:ins|del|moveFrom|moveTo)\b", body):
                findings.append(f"tracked_revision:{name}")
    if findings:
        raise WordTemplateError(f"final_check/residue_found:{';'.join(sorted(set(findings)))}")
    try:
        document = Document(str(resolved))
        paragraph_count = len(document.paragraphs)
        table_count = len(document.tables)
    except Exception as exc:
        raise WordTemplateError(f"final_check/document_unreadable:{exc}") from exc
    return {
        "status": "PASS", "path": str(resolved), "output_sha256": _sha256(resolved),
        "scanned_parts": scanned_parts, "paragraph_count": paragraph_count,
        "table_count": table_count, "hidden_text": False, "work_placeholders": False,
        "forbidden_values_checked": len(forbidden_values),
    }
