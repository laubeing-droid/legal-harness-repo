"""Content-addressed artifact storage with atomic, hash-verified writes."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import BinaryIO


class CASCorruptionError(ValueError):
    pass


class CASStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def digest(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    def path_for(self, sha256: str) -> Path:
        if len(sha256) != 64 or any(ch not in "0123456789abcdef" for ch in sha256):
            raise ValueError("cas_sha256_invalid")
        return self.root / "sha256" / sha256[:2] / sha256

    def put_bytes(self, content: bytes) -> dict[str, object]:
        sha256 = self.digest(content)
        target = self.path_for(sha256)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            self.verify(sha256)
            return {"sha256": sha256, "bytes": len(content), "path": str(target)}
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{sha256}.", suffix=".tmp", dir=target.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(target)
        finally:
            if temporary.exists():
                temporary.unlink()
        self.verify(sha256)
        return {"sha256": sha256, "bytes": len(content), "path": str(target)}

    def put_stream(self, stream: BinaryIO, chunk_size: int = 1024 * 1024) -> dict[str, object]:
        digest = hashlib.sha256()
        staging = self.root / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(prefix="artifact-", suffix=".tmp", dir=staging)
        temporary = Path(temporary_name)
        size = 0
        try:
            with os.fdopen(descriptor, "wb") as output:
                while True:
                    chunk = stream.read(chunk_size)
                    if not chunk:
                        break
                    digest.update(chunk)
                    output.write(chunk)
                    size += len(chunk)
                output.flush()
                os.fsync(output.fileno())
            sha256 = digest.hexdigest()
            target = self.path_for(sha256)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                temporary.unlink()
            else:
                temporary.replace(target)
            self.verify(sha256)
            return {"sha256": sha256, "bytes": size, "path": str(target)}
        finally:
            if temporary.exists():
                temporary.unlink()

    def read_bytes(self, sha256: str) -> bytes:
        self.verify(sha256)
        return self.path_for(sha256).read_bytes()

    def read_once(self, sha256: str) -> bytes:
        """Read once, hash-verify the same bytes, return them (U9 hot path)."""
        path = self.path_for(sha256)
        if not path.is_file():
            raise FileNotFoundError(f"cas_artifact_missing:{sha256}")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != sha256:
            raise CASCorruptionError(f"cas_artifact_corrupt:{sha256}")
        return content

    def verify(self, sha256: str) -> None:
        path = self.path_for(sha256)
        if not path.is_file():
            raise FileNotFoundError(f"cas_artifact_missing:{sha256}")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != sha256:
            raise CASCorruptionError(f"cas_artifact_corrupt:{sha256}:{actual}")

    def audit(self) -> dict[str, object]:
        checked = 0
        errors: list[str] = []
        base = self.root / "sha256"
        if base.is_dir():
            for path in base.glob("*/*"):
                if not path.is_file():
                    continue
                checked += 1
                try:
                    self.verify(path.name)
                except (ValueError, OSError) as error:
                    errors.append(str(error))
        return {"checked": checked, "errors": errors, "ok": not errors}
