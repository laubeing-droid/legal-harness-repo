"""Trust root for the external legal-cn-anonymizer protocol (unified v3 U6).

The trust root is an explicit absolute directory (LH_SANITIZATION_TRUST_ROOT)
holding only public keys, revocations and the provider allowlist. Private or
signing keys must never exist here; the directory must not overlap the plugin,
state or raw-material roots and rejects link components.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

TRUST_ROOT_ENV = "LH_SANITIZATION_TRUST_ROOT"
BUNDLE_ROOT_ENV = "LH_SANITIZED_BUNDLE_ROOT"


def _has_link_component(path: Path) -> bool:
    current = path
    while True:
        if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
            return True
        if current.parent == current:
            return False
        current = current.parent


def safe_root(env_name: str) -> Path:
    if env_name == "LH_SANITIZATION_TRUST_ROOT":
        value = os.environ.get("LH_SANITIZATION_TRUST_ROOT")
    elif env_name == "LH_SANITIZED_BUNDLE_ROOT":
        value = os.environ.get("LH_SANITIZED_BUNDLE_ROOT")
    else:
        raise PermissionError("sanitization_root_name_unknown")
    if value is None:
        raise PermissionError(f"{env_name.lower()}_missing")
    _check_root_value(env_name, value)
    if not value:
        raise PermissionError(f"{env_name.lower()}_missing")
    return _resolve_root(env_name, value)


def _check_root_value(env_name: str, value: str) -> None:
    candidate = Path(value)
    if not candidate.is_absolute() or _has_link_component(candidate):
        raise PermissionError(f"{env_name.lower()}_not_absolute_regular_directory")


def _resolve_root(env_name: str, value: str) -> Path:
    candidate = Path(value)
    if not candidate.is_absolute() or _has_link_component(candidate):
        raise PermissionError(f"{env_name.lower()}_not_absolute_regular_directory")
    resolved = candidate.resolve()
    if not resolved.is_dir() or resolved.is_symlink():
        raise PermissionError(f"{env_name.lower()}_not_absolute_regular_directory")
    return resolved


class TrustRoot:
    """Verification keys and revocation state loaded from the explicit trust root."""

    def __init__(self, root: Path, *, allowed_providers: tuple[str, ...]) -> None:
        self.root = root
        keys_dir = root / "public-keys"
        self.keys: dict[str, bytes] = {}
        if not keys_dir.is_dir():
            raise PermissionError("trust_root_public_keys_missing")
        for path in sorted(keys_dir.glob("*.json")):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("status") != "TRUSTED":
                continue
            self.keys[str(record["key_id"])] = bytes.fromhex(str(record["public_key_hex"]))
        if not self.keys:
            raise PermissionError("trust_root_has_no_trusted_keys")
        self.revoked_key_ids: set[str] = set()
        revocations = root / "revocations.json"
        if revocations.is_file():
            payload = json.loads(revocations.read_text(encoding="utf-8"))
            self.revoked_key_ids = {str(item) for item in payload.get("revoked_key_ids", [])}
        self.allowed_providers = frozenset(allowed_providers)

    @classmethod
    def from_environment(cls) -> "TrustRoot":
        root = safe_root(TRUST_ROOT_ENV)
        providers = os.environ.get("LH_SANITIZATION_PROVIDER_ALLOWLIST", "legal-cn-anonymizer")
        return cls(root, allowed_providers=tuple(providers.split(",")))

    def verify(self, provider_id: str, key_id: str, payload: dict[str, Any], signature_hex: str) -> None:
        """Fail-closed signature + signer + revocation + provider verification."""
        if provider_id not in self.allowed_providers:
            raise PermissionError(f"sanitization_provider_not_allowed:{provider_id}")
        if key_id in self.revoked_key_ids:
            raise PermissionError("sanitization_signer_revoked")
        key = self.keys.get(key_id)
        if key is None:
            raise PermissionError("sanitization_signer_not_trusted")
        unsigned = {k: v for k, v in payload.items() if k != "signature"}
        digest = hashlib.sha256(
            json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        ).digest()
        try:
            Ed25519PublicKey.from_public_bytes(key).verify(bytes.fromhex(signature_hex), digest)
        except (InvalidSignature, ValueError) as error:
            raise PermissionError("sanitization_signature_invalid") from error


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
