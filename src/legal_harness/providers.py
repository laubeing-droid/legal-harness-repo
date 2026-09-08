"""Fail-closed S4 material, knowledge, calculation, and deadline providers."""

from __future__ import annotations

import json
import hashlib
import hmac
import os
import time as system_time
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .state.matter_store import MatterConflictError, MatterStore, _canonical, _hash


TOOL_OPERATIONS = frozenset({
    "MATERIAL_INGEST", "KNOWLEDGE_QUERY", "CALCULATE_AMOUNT", "CALCULATE_STATUTORY_DEADLINE",
    "REGISTER_SANITIZED_BUNDLE",
})
TEXT_MEDIA = {
    ".txt": "text/plain", ".md": "text/markdown", ".json": "application/json", ".csv": "text/csv",
}
BINARY_MEDIA = {
    ".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".tif": "image/tiff", ".tiff": "image/tiff",
}
MAX_SOURCE_BYTES = 50 * 1024 * 1024
MAX_PAGE_TEXT_CHARS = 5_000_000
OCR_USABLE_FLOOR = Decimal("0.85")


class ProviderClosedBlock(RuntimeError):
    pass


class MaterialExtractionProvider(Protocol):
    provider_id: str

    def extract(self, source: bytes, *, media_type: str, expected_pages: int | None) -> list[dict[str, Any]]:
        """Return closed page records: page_number, text, extraction_method, ocr_confidence."""


class KnowledgeProviderPort(Protocol):
    provider_id: str

    def fetch(self, query: dict[str, Any]) -> dict[str, Any]: ...

    def verify(self, response: dict[str, Any]) -> bool: ...


class HolidayCalendarPort(Protocol):
    provider_id: str

    def is_business_day(self, value: datetime) -> bool: ...


class UnavailableExtractionProvider:
    provider_id = "unavailable-extraction-provider"

    def extract(self, source: bytes, *, media_type: str, expected_pages: int | None) -> list[dict[str, Any]]:
        raise ProviderClosedBlock("ocr_or_binary_parser_unavailable")


class UnavailableKnowledgeProvider:
    provider_id = "external-knowledge-provider"

    def fetch(self, query: dict[str, Any]) -> dict[str, Any]:
        raise ProviderClosedBlock("external_knowledge_provider_unavailable")

    def verify(self, response: dict[str, Any]) -> bool:
        return False


class LocalSignedSnapshotProvider:
    """Read one external, HMAC-fixed knowledge/calendar snapshot without network access."""

    provider_id = "local-signed-snapshot"
    provider_runtime = {
        "mode": "LOCAL_SIGNED_SNAPSHOT", "mock": False, "external_service": False,
    }

    def __init__(self, root: Path, verify_key_path: Path | None = None) -> None:
        self.root = root
        self.verify_key_path = verify_key_path

    def fetch(self, query: dict[str, Any]) -> dict[str, Any]:
        bundle = self._bundle()
        if query["jurisdiction"] != bundle["jurisdiction"]:
            raise ProviderClosedBlock("knowledge_snapshot_jurisdiction_mismatch")
        receipt = {
            "provider_version": bundle["provider_version"],
            "generated_at": bundle["generated_at"], "expires_at": bundle["expires_at"],
            "jurisdiction": bundle["jurisdiction"],
            "bundle_hash": _hash({key: value for key, value in bundle.items() if key != "signature"}),
            "bundle_signature": bundle.get("signature"),
            "holiday_calendar_version": bundle["holiday_calendar"]["version"],
        }
        return {
            "schema_version": "1.0", "provider_id": self.provider_id,
            "provider_version": bundle["provider_version"],
            "holiday_calendar_version": bundle["holiday_calendar"]["version"],
            "receipt": receipt, "claims": bundle["claims"],
        }

    def verify(self, response: dict[str, Any]) -> bool:
        try:
            expected = self.fetch({"jurisdiction": response["receipt"]["jurisdiction"]})
        except (KeyError, ProviderClosedBlock):
            return False
        return hmac.compare_digest(_hash(response), _hash(expected))

    def is_business_day(self, value: datetime) -> bool:
        calendar = self._bundle()["holiday_calendar"]
        try:
            zone = ZoneInfo(calendar["timezone"])
        except ZoneInfoNotFoundError as error:
            raise ProviderClosedBlock("holiday_calendar_timezone_invalid") from error
        local_date = value.astimezone(zone).date()
        try:
            valid_from = datetime.fromisoformat(calendar["valid_from"]).date()
            valid_to = datetime.fromisoformat(calendar["valid_to"]).date()
        except ValueError as error:
            raise ProviderClosedBlock("holiday_calendar_validity_invalid") from error
        if not valid_from <= local_date <= valid_to:
            raise ProviderClosedBlock("holiday_calendar_date_outside_snapshot")
        iso = local_date.isoformat()
        if iso in calendar["working_weekend_dates"]:
            return True
        return local_date.weekday() < 5 and iso not in calendar["holiday_dates"]

    @property
    def holiday_calendar_version(self) -> str:
        return str(self._bundle()["holiday_calendar"]["version"])

    def _bundle(self) -> dict[str, Any]:
        root = self._regular_path(self.root, directory=True, reason="knowledge_provider_root_invalid")
        try:
            snapshot_path = self._regular_path(
                root / "snapshot.json", directory=False, reason="knowledge_snapshot_unavailable",
            )
            raw = snapshot_path.read_bytes()
            bundle = json.loads(raw.decode("utf-8", errors="strict"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ProviderClosedBlock("knowledge_snapshot_unavailable") from error
        required = {
            "schema_version", "provider_id", "provider_version", "generated_at", "expires_at",
            "jurisdiction", "holiday_calendar", "claims", "signature",
        }
        optional = {"signature"}
        if not isinstance(bundle, dict) or not required - optional <= set(bundle) or set(bundle) - optional > optional or bundle.get("schema_version") != "1.0":
            raise ProviderClosedBlock("knowledge_snapshot_fields_not_closed")
        if bundle["provider_id"] != self.provider_id or not isinstance(bundle["provider_version"], str):
            raise ProviderClosedBlock("knowledge_snapshot_provider_identity_invalid")
        # Local snapshot: signature optional (SPLIT-LOCAL-3 §11.2 — a plain
        # local record needs no key); when a key is configured it is honored.
        if self.verify_key_path is not None and isinstance(bundle.get("signature"), str):
            key_path = self._regular_path(
                self.verify_key_path, directory=False, reason="knowledge_provider_verify_key_invalid",
            )
            try:
                key = key_path.read_bytes()
            except OSError as error:
                raise ProviderClosedBlock("knowledge_snapshot_verify_key_invalid") from error
            if len(key) < 32:
                raise ProviderClosedBlock("knowledge_snapshot_verify_key_invalid")
            unsigned = {name: value for name, value in bundle.items() if name != "signature"}
            expected = hmac.new(key, _canonical(unsigned), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, bundle["signature"]):
                raise ProviderClosedBlock("knowledge_snapshot_signature_invalid")
        try:
            generated_at = datetime.fromisoformat(bundle["generated_at"])
            expires_at = datetime.fromisoformat(bundle["expires_at"])
        except (TypeError, ValueError) as error:
            raise ProviderClosedBlock("knowledge_snapshot_validity_invalid") from error
        now = datetime.fromtimestamp(system_time.time(), UTC)
        if generated_at.tzinfo is None or expires_at.tzinfo is None or not generated_at <= now < expires_at:
            raise ProviderClosedBlock("knowledge_snapshot_outside_validity")
        calendar = bundle["holiday_calendar"]
        calendar_fields = {
            "version", "timezone", "valid_from", "valid_to", "holiday_dates", "working_weekend_dates",
        }
        if (
            not isinstance(calendar, dict) or set(calendar) != calendar_fields
            or not all(isinstance(calendar[name], str) and calendar[name] for name in calendar_fields - {"holiday_dates", "working_weekend_dates"})
            or not all(isinstance(calendar[name], list) for name in ("holiday_dates", "working_weekend_dates"))
            or not isinstance(bundle["claims"], list)
        ):
            raise ProviderClosedBlock("knowledge_snapshot_payload_invalid")
        return bundle

    @staticmethod
    def _regular_path(path: Path, *, directory: bool, reason: str) -> Path:
        if not path.is_absolute():
            raise ProviderClosedBlock(reason)
        is_junction = getattr(os.path, "isjunction", lambda value: False)
        cursor = path
        while True:
            if cursor.is_symlink() or is_junction(cursor):
                raise ProviderClosedBlock(reason)
            if cursor.parent == cursor:
                break
            cursor = cursor.parent
        try:
            resolved = path.resolve(strict=True)
        except OSError as error:
            raise ProviderClosedBlock(reason) from error
        if (directory and not resolved.is_dir()) or (not directory and not resolved.is_file()):
            raise ProviderClosedBlock(reason)
        return resolved


class UnavailableHolidayCalendar:
    provider_id = "holiday-calendar-provider"

    def is_business_day(self, value: datetime) -> bool:
        raise ProviderClosedBlock("holiday_calendar_provider_unavailable")


class MaterialManifestBuilder:
    def __init__(
        self, store: MatterStore, extractor: MaterialExtractionProvider | None = None,
        *, material_root: Path | None = None,
    ) -> None:
        self.store = store
        self.extractor = extractor or UnavailableExtractionProvider()
        self.material_root = material_root

    def build(self, matter_id: str, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict) or set(value) != {"schema_version", "sources"}:
            raise ValueError("material_input_fields_not_closed")
        if value["schema_version"] != "1.0" or not isinstance(value["sources"], list) or not value["sources"]:
            raise ValueError("material_input_invalid")
        allowed_root = self._matter_root(matter_id)
        segments: list[dict[str, Any]] = []
        source_hashes: list[str] = []
        open_gaps: set[str] = set()
        expected_count = 0
        for source_number, source in enumerate(value["sources"], start=1):
            if not isinstance(source, dict) or set(source) != {"source_path", "media_type", "expected_pages"}:
                raise ValueError("material_source_fields_not_closed")
            path = self._safe_source(allowed_root, source["source_path"])
            media_type = str(source["media_type"])
            expected_pages = source["expected_pages"]
            if expected_pages is not None and (
                not isinstance(expected_pages, int) or isinstance(expected_pages, bool) or expected_pages <= 0
            ):
                raise ValueError("material_expected_pages_invalid")
            expected_media = (TEXT_MEDIA | BINARY_MEDIA).get(path.suffix.lower())
            if expected_media is None or media_type != expected_media:
                raise ValueError("material_media_type_extension_mismatch")
            before = path.stat()
            if before.st_size > MAX_SOURCE_BYTES:
                raise ValueError("material_source_too_large")
            source_bytes = path.read_bytes()
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("material_source_changed_during_read")
            source_artifact = self.store.cas.put_bytes(source_bytes)
            source_hash = str(source_artifact["sha256"])
            self.store.record_provenance(source_hash, "UNSANITIZED_LOCAL_ONLY")
            source_hashes.append(source_hash)
            if path.suffix.lower() in TEXT_MEDIA:
                if expected_pages not in {None, 1}:
                    raise ValueError("digital_text_expected_pages_invalid")
                page_records = [self._digital_text_page(source_bytes)]
                expected_pages = 1
                provider_id = "stdlib-digital-text"
            else:
                provider_id = self.extractor.provider_id
                try:
                    page_records = self.extractor.extract(
                        source_bytes, media_type=media_type, expected_pages=expected_pages,
                    )
                except ProviderClosedBlock as error:
                    page_records = []
                    open_gaps.add(str(error))
            if expected_pages is None:
                open_gaps.add(f"source_{source_number}:expected_page_count_unknown")
                expected_for_source: set[int] = set()
            else:
                expected_count += expected_pages
                expected_for_source = set(range(1, expected_pages + 1))
            pages = self._validate_page_records(page_records, expected_for_source)
            for page_number in sorted(expected_for_source - set(pages)):
                pages[page_number] = {
                    "page_number": page_number, "text": None, "extraction_method": "NONE", "ocr_confidence": None,
                }
            if not pages:
                pages[None] = {
                    "page_number": None, "text": None, "extraction_method": "NONE", "ocr_confidence": None,
                }
            for page_number, page in sorted(pages.items(), key=lambda item: item[0] or 0):
                segment = self._segment(
                    source_number, source_hash, media_type, provider_id, page_number, page,
                )
                segments.append(segment)
                open_gaps.update(segment["open_gaps"])
        usable_count = sum(1 for segment in segments if segment["usable"])
        accounted_count = len(segments)
        unusable_count = accounted_count - usable_count
        coverage_complete = (
            not open_gaps and expected_count == accounted_count and unusable_count == 0
        )
        seed = {
            "schema_version": "1.0", "matter_id": matter_id, "source_hashes": sorted(set(source_hashes)),
            "segments": segments, "expected_count": expected_count, "accounted_count": accounted_count,
            "usable_count": usable_count, "unusable_count": unusable_count,
            "coverage_complete": coverage_complete, "open_gaps": sorted(open_gaps),
        }
        manifest_id = "materials-" + _hash(seed)[:24]
        manifest_without_hash = {"manifest_id": manifest_id} | seed
        return manifest_without_hash | {"manifest_hash": _hash(manifest_without_hash)}

    @staticmethod
    def _safe_source(allowed_root: Path, supplied: Any) -> Path:
        if not isinstance(supplied, str) or not supplied:
            raise ValueError("material_source_path_invalid")
        raw = Path(supplied)
        if raw.is_absolute():
            raise ValueError("material_source_outside_allowed_root")
        unresolved = allowed_root / raw
        try:
            lexical_relative = unresolved.relative_to(allowed_root)
        except ValueError as error:
            raise ValueError("material_source_outside_allowed_root") from error
        if ".." in lexical_relative.parts:
            raise ValueError("material_source_outside_allowed_root")
        cursor = allowed_root
        is_junction = getattr(os.path, "isjunction", lambda path: False)
        for part in lexical_relative.parts:
            cursor = cursor / part
            if cursor.is_symlink() or is_junction(cursor):
                raise ValueError("material_source_reparse_forbidden")
        if unresolved.is_symlink():
            raise ValueError("material_source_symlink_forbidden")
        candidate = unresolved.resolve(strict=True)
        try:
            candidate.relative_to(allowed_root)
        except ValueError as error:
            raise ValueError("material_source_outside_allowed_root") from error
        if candidate.is_symlink() or not candidate.is_file():
            raise ValueError("material_source_not_regular_file")
        return candidate

    def _matter_root(self, matter_id: str) -> Path:
        if self.material_root is None:
            raise ProviderClosedBlock("legal_material_root_unavailable")
        if not isinstance(matter_id, str) or not matter_id or Path(matter_id).name != matter_id:
            raise ValueError("material_matter_id_path_invalid")
        try:
            root = self.material_root.resolve(strict=True)
        except OSError as error:
            raise ProviderClosedBlock("legal_material_root_unavailable") from error
        if not root.is_dir():
            raise ProviderClosedBlock("legal_material_root_unavailable")
        is_junction = getattr(os.path, "isjunction", lambda path: False)
        cursor = root
        while True:
            if cursor.is_symlink() or is_junction(cursor):
                raise ValueError("legal_material_root_reparse_forbidden")
            if cursor.parent == cursor:
                break
            cursor = cursor.parent
        matter_root = root / matter_id
        if matter_root.is_symlink() or is_junction(matter_root):
            raise ValueError("material_matter_root_reparse_forbidden")
        try:
            resolved = matter_root.resolve(strict=True)
        except OSError as error:
            raise ProviderClosedBlock("matter_material_root_unavailable") from error
        if not resolved.is_dir() or resolved.parent != root:
            raise ValueError("material_matter_root_invalid")
        return resolved

    @staticmethod
    def _digital_text_page(source: bytes) -> dict[str, Any]:
        try:
            text = source.decode("utf-8", errors="strict")
        except UnicodeDecodeError as error:
            raise ValueError("digital_text_not_utf8") from error
        return {"page_number": 1, "text": text, "extraction_method": "DIGITAL_TEXT", "ocr_confidence": None}

    @staticmethod
    def _validate_page_records(records: Any, expected: set[int]) -> dict[int, dict[str, Any]]:
        if not isinstance(records, list):
            raise ValueError("extractor_pages_not_list")
        pages: dict[int, dict[str, Any]] = {}
        for page in records:
            if not isinstance(page, dict) or set(page) != {"page_number", "text", "extraction_method", "ocr_confidence"}:
                raise ValueError("extractor_page_fields_not_closed")
            number = page["page_number"]
            if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
                raise ValueError("extractor_page_number_invalid")
            if expected and number not in expected:
                raise ValueError("extractor_page_outside_expected_range")
            if number in pages:
                raise ValueError("extractor_duplicate_page")
            pages[number] = page
        return pages

    def _segment(
        self, source_number: int, source_hash: str, media_type: str, provider_id: str,
        page_number: int | None, page: dict[str, Any],
    ) -> dict[str, Any]:
        method = page["extraction_method"]
        confidence = page["ocr_confidence"]
        text = page["text"]
        if method not in {"DIGITAL_TEXT", "OCR", "NONE"}:
            raise ValueError("extraction_method_invalid")
        if method == "OCR":
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
                raise ValueError("ocr_confidence_invalid")
        elif confidence is not None:
            raise ValueError("non_ocr_confidence_forbidden")
        gaps: list[str] = []
        text_hash: str | None = None
        usable = False
        if text is not None:
            if not isinstance(text, str) or len(text) > MAX_PAGE_TEXT_CHARS:
                raise ValueError("extracted_text_invalid")
            if any(ord(character) < 32 and character not in "\n\r\t" for character in text):
                raise ValueError("extracted_text_control_character")
            if text.strip():
                text_hash = str(self.store.cas.put_bytes(text.encode("utf-8"))["sha256"])
                usable = method == "DIGITAL_TEXT" or (method == "OCR" and Decimal(str(confidence)) >= OCR_USABLE_FLOOR)
        if not text_hash:
            gaps.append("text_unavailable")
        if method == "NONE":
            gaps.append("extraction_provider_unavailable")
        if method == "OCR" and text_hash and not usable:
            gaps.append("ocr_confidence_below_0_85")
        locator = f"P{page_number}" if page_number is not None else "unknown"
        return {
            "schema_version": "1.0", "segment_id": f"source-{source_number}-{locator}",
            "artifact_ref": f"cas://{source_hash}", "source_hash": source_hash, "media_type": media_type,
            "page_number": page_number, "page_locator": locator, "extraction_method": method,
            "provider_id": provider_id, "text_hash": text_hash,
            "ocr_confidence": float(confidence) if confidence is not None else None,
            "usable": usable, "open_gaps": sorted(set(gaps)),
        }


class KnowledgeSnapshotService:
    def __init__(self, provider: KnowledgeProviderPort | None = None) -> None:
        self.provider = provider or UnavailableKnowledgeProvider()

    def snapshot(self, value: dict[str, Any]) -> dict[str, Any]:
        required = {"schema_version", "query", "as_of", "jurisdiction", "include_historical"}
        if not isinstance(value, dict) or set(value) != required or value.get("schema_version") != "1.0":
            raise ValueError("knowledge_query_fields_not_closed")
        if not isinstance(value["query"], str) or not value["query"].strip():
            raise ValueError("knowledge_query_invalid")
        try:
            as_of = datetime.fromisoformat(str(value["as_of"]))
        except ValueError as error:
            raise ValueError("knowledge_as_of_invalid") from error
        if as_of.tzinfo is None or not isinstance(value["include_historical"], bool):
            raise ValueError("knowledge_query_temporal_contract_invalid")
        jurisdiction = str(value["jurisdiction"])
        if not jurisdiction:
            raise ValueError("knowledge_jurisdiction_invalid")
        query_hash = _hash(value)
        try:
            response = self.provider.fetch(value)
        except ProviderClosedBlock:
            raise
        except Exception as error:
            raise ProviderClosedBlock(f"knowledge_provider_error:{type(error).__name__}") from error
        response_fields = {
            "schema_version", "provider_id", "provider_version",
            "holiday_calendar_version", "receipt", "claims",
        }
        if not isinstance(response, dict) or set(response) != response_fields:
            raise ProviderClosedBlock("knowledge_provider_response_not_closed")
        if (
            response["schema_version"] != "1.0" or response["provider_id"] != self.provider.provider_id
            or not isinstance(response["provider_version"], str) or not response["provider_version"]
            or not isinstance(response["holiday_calendar_version"], str)
            or not response["holiday_calendar_version"]
        ):
            raise ProviderClosedBlock("knowledge_provider_identity_invalid")
        try:
            verified = self.provider.verify(response)
        except Exception as error:
            raise ProviderClosedBlock(f"knowledge_provider_verification_error:{type(error).__name__}") from error
        if not verified:
            raise ProviderClosedBlock("knowledge_provider_receipt_unverified")
        if not isinstance(response["receipt"], dict) or not isinstance(response["claims"], list):
            raise ProviderClosedBlock("knowledge_provider_payload_invalid")
        provider_receipt_hash = _hash(response["receipt"])
        current: list[str] = []
        historical: list[str] = []
        source_hashes: set[str] = set()
        seen_claims: set[str] = set()
        deadline_rules: list[dict[str, Any]] = []
        gaps: set[str] = set()
        as_of_date = as_of.date()
        for claim in response["claims"]:
            required_claim = {
                "claim_ref", "source_hash", "status", "jurisdiction", "effective_from", "effective_to",
                "privacy_passed", "deadline_rule",
            }
            if not isinstance(claim, dict) or set(claim) != required_claim:
                raise ProviderClosedBlock("knowledge_claim_fields_not_closed")
            claim_ref = str(claim["claim_ref"])
            source_hash = str(claim["source_hash"])
            if not claim_ref or len(source_hash) != 64 or any(ch not in "0123456789abcdef" for ch in source_hash):
                raise ProviderClosedBlock("knowledge_claim_identity_invalid")
            if claim_ref in seen_claims:
                raise ProviderClosedBlock("knowledge_claim_ref_duplicate")
            seen_claims.add(claim_ref)
            if claim["jurisdiction"] not in {"national", jurisdiction}:
                gaps.add(f"{claim_ref}:jurisdiction_not_allowed")
                continue
            if claim["privacy_passed"] is not True:
                gaps.add(f"{claim_ref}:privacy_not_passed")
                continue
            try:
                effective_from = datetime.fromisoformat(str(claim["effective_from"])).date()
                effective_to = datetime.fromisoformat(str(claim["effective_to"])).date() if claim["effective_to"] else None
            except ValueError as error:
                raise ProviderClosedBlock("knowledge_claim_date_invalid") from error
            status = claim["status"]
            if status not in {"CURRENT", "HISTORICAL", "REPEALED", "SUPERSEDED"}:
                raise ProviderClosedBlock("knowledge_claim_effectivity_unknown")
            if effective_to is not None and effective_to < effective_from:
                raise ProviderClosedBlock("knowledge_claim_effectivity_invalid")
            is_current = status == "CURRENT" and effective_from <= as_of_date and (effective_to is None or effective_to >= as_of_date)
            if is_current:
                current.append(claim_ref)
                source_hashes.add(source_hash)
                rule = claim["deadline_rule"]
                if rule is not None:
                    self._validate_deadline_rule(rule, claim)
                    deadline_rules.append(rule)
            elif value["include_historical"] and status in {"HISTORICAL", "REPEALED", "SUPERSEDED"} and effective_from <= as_of_date:
                historical.append(claim_ref)
                source_hashes.add(source_hash)
            else:
                gaps.add(f"{claim_ref}:not_usable_as_of")
        seed = {
            "schema_version": "1.0", "provider_id": self.provider.provider_id,
            "provider_version": response["provider_version"],
            "holiday_calendar_version": response["holiday_calendar_version"],
            "as_of": as_of.isoformat(),
            "jurisdiction": jurisdiction, "query_hash": query_hash, "provider_receipt_hash": provider_receipt_hash,
            "claim_refs": sorted(current + historical), "current_claim_refs": sorted(current),
            "historical_claim_refs": sorted(historical), "source_hashes": sorted(source_hashes),
            "deadline_rules": sorted(deadline_rules, key=lambda rule: rule["rule_claim_ref"]),
            "open_gaps": sorted(gaps),
        }
        snapshot_id = "knowledge-" + _hash(seed)[:24]
        without_hash = {"snapshot_id": snapshot_id} | seed
        return without_hash | {"snapshot_hash": _hash(without_hash)}

    @staticmethod
    def _validate_deadline_rule(rule: Any, claim: dict[str, Any]) -> None:
        fields = {
            "rule_claim_ref", "rule_version", "jurisdiction", "effective_from", "effective_to",
            "duration_days", "counting_mode", "start_offset_days", "boundary_inclusive",
            "timezone", "holiday_calendar_required", "authority_source_refs",
        }
        if not isinstance(rule, dict) or set(rule) != fields:
            raise ProviderClosedBlock("deadline_rule_fields_not_closed")
        if (
            rule["rule_claim_ref"] != claim["claim_ref"]
            or rule["jurisdiction"] != claim["jurisdiction"]
            or rule["effective_from"] != claim["effective_from"]
            or rule["effective_to"] != claim["effective_to"]
            or not isinstance(rule["rule_version"], str) or not rule["rule_version"]
            or not isinstance(rule["duration_days"], int) or isinstance(rule["duration_days"], bool)
            or rule["duration_days"] <= 0 or rule["counting_mode"] not in {"CALENDAR_DAYS", "BUSINESS_DAYS"}
            or rule["start_offset_days"] not in {0, 1}
            or not isinstance(rule["boundary_inclusive"], bool)
            or not isinstance(rule["holiday_calendar_required"], bool)
            or not isinstance(rule["timezone"], str) or not rule["timezone"]
            or not isinstance(rule["authority_source_refs"], list) or not rule["authority_source_refs"]
            or any(not isinstance(ref, str) or not ref for ref in rule["authority_source_refs"])
        ):
            raise ProviderClosedBlock("deadline_rule_invalid")


class CalculationProvider:
    def calculate(self, value: dict[str, Any]) -> dict[str, Any]:
        required = {"schema_version", "formula", "inputs", "currency", "source_refs"}
        if not isinstance(value, dict) or set(value) != required or value.get("schema_version") != "1.0":
            raise ValueError("calculation_input_fields_not_closed")
        formula = value["formula"]
        inputs = value["inputs"]
        source_refs = value["source_refs"]
        if value["currency"] != "CNY" or not isinstance(inputs, list) or not inputs:
            raise ValueError("calculation_input_invalid")
        if not isinstance(source_refs, list) or not source_refs or any(not isinstance(item, str) or not item for item in source_refs):
            raise ValueError("calculation_source_refs_required")
        if len(source_refs) != len(set(source_refs)) or any(not isinstance(item, str) for item in inputs):
            raise ValueError("calculation_inputs_not_closed")
        if formula == "SUM_MINOR_UNITS":
            amount = sum((self._money(item) for item in inputs), Decimal("0"))
        elif formula == "SIMPLE_INTEREST_DAILY":
            parsed = self._keyed_inputs(inputs, {"principal", "annual_rate", "days", "year_basis"})
            principal = self._money(parsed["principal"])
            rate = self._decimal(parsed["annual_rate"], "annual_rate")
            days = self._positive_integer(parsed["days"], "days")
            year_basis = self._positive_integer(parsed["year_basis"], "year_basis")
            if rate < 0 or rate > 1 or year_basis not in {360, 365, 366}:
                raise ValueError("simple_interest_parameter_invalid")
            amount = principal * rate * Decimal(days) / Decimal(year_basis)
        else:
            raise ValueError("calculation_formula_not_allowed")
        amount_minor = int((amount * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        seed = {
            "schema_version": "1.0", "formula": formula, "inputs": inputs,
            "rounding": "ROUND_HALF_UP_TO_MINOR_UNIT", "amount_minor_units": amount_minor,
            "currency": "CNY", "source_refs": sorted(source_refs),
        }
        result_hash = _hash(seed)
        return {"receipt_id": "calculation-" + result_hash[:24]} | seed | {"result_hash": result_hash}

    @classmethod
    def _money(cls, value: str) -> Decimal:
        number = cls._decimal(value, "money")
        if number < 0 or number.as_tuple().exponent < -2:
            raise ValueError("money_requires_nonnegative_fen_precision")
        return number

    @staticmethod
    def _decimal(value: str, field: str) -> Decimal:
        try:
            number = Decimal(value)
        except (InvalidOperation, ValueError) as error:
            raise ValueError(f"{field}_not_decimal_string") from error
        if not number.is_finite():
            raise ValueError(f"{field}_not_finite")
        return number

    @staticmethod
    def _positive_integer(value: str, field: str) -> int:
        if not value.isascii() or not value.isdigit() or int(value) <= 0:
            raise ValueError(f"{field}_not_positive_integer")
        return int(value)

    @staticmethod
    def _keyed_inputs(values: list[str], expected: set[str]) -> dict[str, str]:
        parsed: dict[str, str] = {}
        for value in values:
            if value.count("=") != 1:
                raise ValueError("calculation_keyed_input_invalid")
            key, item = value.split("=", 1)
            if key in parsed:
                raise ValueError("calculation_keyed_input_duplicate")
            parsed[key] = item
        if set(parsed) != expected:
            raise ValueError("calculation_keyed_inputs_not_closed")
        return parsed


class StatutoryDeadlineService:
    def __init__(self, store: MatterStore, holiday_calendar: HolidayCalendarPort | None = None) -> None:
        self.store = store
        self.holiday_calendar = holiday_calendar or UnavailableHolidayCalendar()

    def calculate(self, value: dict[str, Any], *, matter_id: str) -> dict[str, Any]:
        required = {"schema_version", "rule_claim_ref", "knowledge_snapshot_ref", "trigger_event_ref"}
        if not isinstance(value, dict) or set(value) != required or value.get("schema_version") != "1.0":
            raise ValueError("deadline_input_fields_not_closed")
        if not isinstance(value["trigger_event_ref"], str) or not value["trigger_event_ref"]:
            raise ValueError("deadline_trigger_event_ref_invalid")
        snapshot_ref = str(value["knowledge_snapshot_ref"])
        snapshot = self._snapshot(snapshot_ref, matter_id)
        rule_ref = str(value["rule_claim_ref"])
        if rule_ref not in snapshot.get("current_claim_refs", []):
            raise ProviderClosedBlock("deadline_rule_not_current_in_snapshot")
        rules = {
            str(rule["rule_claim_ref"]): rule for rule in snapshot.get("deadline_rules", [])
            if isinstance(rule, dict) and "rule_claim_ref" in rule
        }
        rule = rules.get(rule_ref)
        if rule is None:
            raise ProviderClosedBlock("deadline_rule_parameters_unavailable")
        event_ref = str(value["trigger_event_ref"])
        event = self._event(event_ref, matter_id)
        trigger_value = event.get("served_at")
        if trigger_value == "unknown":
            raise ProviderClosedBlock("deadline_trigger_event_time_unknown")
        try:
            zone = ZoneInfo(str(rule["timezone"]))
        except ZoneInfoNotFoundError as error:
            raise ProviderClosedBlock("deadline_rule_timezone_invalid") from error
        try:
            trigger = datetime.fromisoformat(str(trigger_value))
        except ValueError as error:
            raise ProviderClosedBlock("deadline_trigger_event_time_invalid") from error
        if trigger.tzinfo is None:
            raise ProviderClosedBlock("deadline_trigger_event_timezone_required")
        duration = int(rule["duration_days"])
        offset = int(rule["start_offset_days"])
        local_trigger = trigger.astimezone(zone)
        starts_date = local_trigger.date() + timedelta(days=offset)
        starts_at = datetime.combine(starts_date, time.min, zone)
        mode = rule["counting_mode"]
        inclusive_adjustment = 1 if rule["boundary_inclusive"] else 0
        if mode == "CALENDAR_DAYS":
            expires_date = starts_date + timedelta(days=duration - inclusive_adjustment)
        elif mode == "BUSINESS_DAYS":
            if (
                snapshot["holiday_calendar_version"]
                != getattr(self.holiday_calendar, "holiday_calendar_version", None)
            ):
                raise ProviderClosedBlock("holiday_calendar_snapshot_mismatch")
            expires_date = self._business_expiry(
                starts_at, duration + (0 if rule["boundary_inclusive"] else 1),
            ).date()
        else:
            raise ProviderClosedBlock("deadline_rule_counting_mode_invalid")
        expires_at = datetime.combine(expires_date, time(23, 59, 59), zone)
        seed = {
            "schema_version": "1.0", "rule_claim_ref": rule_ref, "knowledge_snapshot_ref": snapshot_ref,
            "rule_version": rule["rule_version"], "trigger_event_ref": event_ref,
            "trigger_at": trigger.isoformat(), "event_time_field": "served_at",
            "starts_at": starts_at.isoformat(),
            "expires_at": expires_at.isoformat(), "timezone": rule["timezone"], "counting_mode": mode,
            "duration_days": duration, "start_offset_days": offset,
            "boundary_inclusive": rule["boundary_inclusive"],
            "holiday_calendar_version": snapshot["holiday_calendar_version"],
            "authority_source_refs": rule["authority_source_refs"],
            "calculation_steps": [
                f"trigger:{trigger.isoformat()}", f"start_offset_days:{offset}",
                f"starts_at:{starts_at.isoformat()}", f"counting_mode:{mode}",
                f"duration_days:{duration}", f"expires_at:{expires_at.isoformat()}",
            ],
            "open_gaps": [],
        }
        calculation_hash = _hash(seed)
        return {"receipt_id": "deadline-" + calculation_hash[:24]} | seed | {"calculation_hash": calculation_hash}

    def _snapshot(self, reference: str, matter_id: str) -> dict[str, Any]:
        if not reference.startswith("cas://"):
            raise ValueError("knowledge_snapshot_ref_not_cas")
        artifact_hash = reference[6:]
        raw = self.store.cas.read_bytes(artifact_hash)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("knowledge_snapshot_artifact_invalid") from error
        if not isinstance(value, dict) or value.get("schema_version") != "1.0" or value.get("snapshot_hash") != _hash({key: item for key, item in value.items() if key != "snapshot_hash"}):
            raise ValueError("knowledge_snapshot_hash_invalid")
        self.store.record_provenance(str(value["snapshot_hash"]), "PUBLIC_KNOWLEDGE")
        try:
            accepted = self.store.provider_receipt_by_artifact(artifact_hash)
        except KeyError as error:
            raise ProviderClosedBlock("knowledge_snapshot_not_accepted_by_core") from error
        if (
            accepted["operation"] != "KNOWLEDGE_QUERY" or accepted["outcome"] != "PASS"
            or accepted["matter_id"] != matter_id or accepted["receipt"] != value
        ):
            raise ProviderClosedBlock("knowledge_snapshot_provider_binding_invalid")
        return value

    def _event(self, reference: str, matter_id: str) -> dict[str, Any]:
        if not isinstance(reference, str) or not reference.startswith("cas://"):
            raise ValueError("deadline_trigger_event_ref_not_cas")
        try:
            matter = self.store.matter(matter_id)
            profile = self.store.load_contract_ref(matter["profile_ref"], "matter-profile.schema.json")
        except (KeyError, ValueError) as error:
            raise ProviderClosedBlock("deadline_matter_profile_unavailable") from error
        if profile["matter_id"] != matter_id or reference not in profile["procedural_event_refs"]:
            raise ProviderClosedBlock("deadline_trigger_event_matter_mismatch")
        try:
            event = self.store.load_contract_ref(reference, "procedural-event.schema.json")
        except ValueError as error:
            raise ProviderClosedBlock("deadline_trigger_event_unavailable") from error
        if event["open_gaps"]:
            raise ProviderClosedBlock("deadline_trigger_event_has_open_gaps")
        return event

    def _business_expiry(self, starts_at: datetime, duration: int) -> datetime:
        cursor = starts_at
        remaining = duration
        while remaining:
            if self.holiday_calendar.is_business_day(cursor):
                remaining -= 1
            if remaining:
                cursor += timedelta(days=1)
        return cursor


class ProviderHub:
    def __init__(
        self, store: MatterStore, *, extraction_provider: MaterialExtractionProvider | None = None,
        knowledge_provider: KnowledgeProviderPort | None = None,
        holiday_calendar: HolidayCalendarPort | None = None, material_root: Path | None = None,
    ) -> None:
        self.store = store
        self.materials = MaterialManifestBuilder(store, extraction_provider, material_root=material_root)
        self.knowledge = KnowledgeSnapshotService(knowledge_provider)
        self.calculations = CalculationProvider()
        self.deadlines = StatutoryDeadlineService(store, holiday_calendar)

    def execute(
        self, *, task_id: str, matter_id: str, operation: str, input_value: dict[str, Any],
    ) -> dict[str, Any]:
        if operation not in TOOL_OPERATIONS:
            raise ValueError("tool_operation_not_allowed")
        input_hash = _hash(input_value)
        try:
            existing = self.store.provider_receipt(task_id)
        except KeyError:
            existing = None
        if existing:
            if existing["operation"] != operation or existing["input_hash"] != input_hash:
                raise MatterConflictError("provider_task_id_conflict")
            response = {
                "status": existing["outcome"], "operation": operation, "receipt": existing["receipt"],
                "artifact_ref": f"cas://{existing['artifact_hash']}", "idempotent": True,
                "formal_legal_conclusion": False, "production_ready": False,
            }
            if operation == "KNOWLEDGE_QUERY" and hasattr(self.knowledge.provider, "provider_runtime"):
                response["provider_runtime"] = self.knowledge.provider.provider_runtime
            return response
        try:
            if operation == "REGISTER_SANITIZED_BUNDLE":
                from .sanitization.registrar import register_sanitized_bundle

                return register_sanitized_bundle(self.store, input_value)
            if operation == "MATERIAL_INGEST":
                receipt = self.materials.build(matter_id, input_value)
            elif operation == "KNOWLEDGE_QUERY":
                receipt = self.knowledge.snapshot(input_value)
            elif operation == "CALCULATE_AMOUNT":
                receipt = self.calculations.calculate(input_value)
            else:
                receipt = self.deadlines.calculate(input_value, matter_id=matter_id)
            outcome = "PASS"
        except ProviderClosedBlock as error:
            outcome = "CLOSED_BLOCK"
            seed = {
                "schema_version": "1.0", "operation": operation, "reason": str(error),
                "input_hash": input_hash, "open_gaps": [str(error)],
            }
            receipt = {"receipt_id": "provider-block-" + _hash(seed)[:24]} | seed
        artifact_hash = str(self.store.cas.put_bytes(_canonical(receipt))["sha256"])
        receipt_provenance = {
            "MATERIAL_INGEST": "UNSANITIZED_LOCAL_ONLY",
            "REGISTER_SANITIZED_BUNDLE": "SANITIZED_SOURCE",
        }.get(operation, "PUBLIC_KNOWLEDGE")
        self.store.record_provenance(artifact_hash, receipt_provenance)
        self.store.record_provider_receipt(
            task_id=task_id, matter_id=matter_id, operation=operation, input_hash=input_hash,
            artifact_hash=artifact_hash, outcome=outcome, receipt=receipt,
        )
        response = {
            "status": outcome, "operation": operation, "receipt": receipt,
            "artifact_ref": f"cas://{artifact_hash}", "idempotent": False,
            "formal_legal_conclusion": False, "production_ready": False,
        }
        if operation == "KNOWLEDGE_QUERY" and hasattr(self.knowledge.provider, "provider_runtime"):
            response["provider_runtime"] = self.knowledge.provider.provider_runtime
        return response


def load_cas_json(store: MatterStore, reference: str) -> dict[str, Any]:
    if not isinstance(reference, str) or not reference.startswith("cas://"):
        raise ValueError("tool_input_ref_not_cas")
    raw = store.cas.read_bytes(reference[6:])
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("tool_input_artifact_invalid_json") from error
    if not isinstance(value, dict):
        raise ValueError("tool_input_artifact_not_object")
    return value
