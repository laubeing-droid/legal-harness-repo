"""W25 audit double-write (JusBench construction §3.2.6).

The audit chain lives in the SAME database and SAME transaction as the
business command; the Markdown export is a verifiable mirror, never a second
truth. A SHA256 chain detects modification relative to the retained head —
it does not claim to resist an attacker with full local write access who
rewrites the whole chain and every anchor; the final report states that
boundary. On tampering, preserve the scene and report the difference: never
silently overwrite it into "fixed".
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

ZERO = "0" * 64


def encoded(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def entry_digest(stream_id: str, seq: int, previous: str, event: dict) -> str:
    return hashlib.sha256(encoded({
        "stream_id": stream_id,
        "seq": seq,
        "previous_hash": previous,
        "event": event,
    })).hexdigest()


def append_audit(
    conn: sqlite3.Connection,
    stream_id: str,
    event: dict,
) -> tuple[int, str]:
    if not conn.in_transaction:
        raise RuntimeError("audit_requires_business_transaction")
    row = conn.execute(
        """
        SELECT seq, entry_hash FROM audit_entries
        WHERE stream_id=? ORDER BY seq DESC LIMIT 1
        """,
        (stream_id,),
    ).fetchone()
    seq = 1 if row is None else row["seq"] + 1
    previous = ZERO if row is None else row["entry_hash"]
    digest = entry_digest(stream_id, seq, previous, event)
    conn.execute(
        "INSERT INTO audit_entries VALUES (?, ?, ?, ?, ?)",
        (stream_id, seq, encoded(event).decode("utf-8"), previous, digest),
    )
    conn.execute(
        """
        INSERT INTO audit_mirror_state(stream_id, requested_seq, exported_seq)
        VALUES (?, ?, 0)
        ON CONFLICT(stream_id)
        DO UPDATE SET requested_seq=excluded.requested_seq
        """,
        (stream_id, seq),
    )
    return seq, digest


def verify_rows(rows: list[sqlite3.Row], expected_head: str | None = None) -> str:
    previous = ZERO
    for expected_seq, row in enumerate(rows, start=1):
        if row["seq"] != expected_seq:
            raise ValueError(f"audit_sequence_gap:{expected_seq}")
        event = json.loads(row["event_json"])
        actual = entry_digest(row["stream_id"], row["seq"], previous, event)
        if row["previous_hash"] != previous or row["entry_hash"] != actual:
            raise ValueError(f"audit_chain_broken:{expected_seq}")
        previous = actual
    if expected_head is not None and previous != expected_head:
        raise ValueError("audit_head_mismatch")
    return previous


def markdown_bytes(rows: list[sqlite3.Row]) -> bytes:
    lines = ["# JusBench 审计镜像\n"]
    for row in rows:
        lines.extend([
            f"\n## {row['seq']}\n",
            f"\nprevious: `{row['previous_hash']}`\n",
            f"\nsha256: `{row['entry_hash']}`\n",
            "\n```json\n",
            row["event_json"] + "\n",
            "```\n",
        ])
    return "".join(lines).encode("utf-8")


def export_mirror(
    conn: sqlite3.Connection,
    stream_id: str,
    target: Path,
) -> tuple[int, str]:
    rows = conn.execute(
        "SELECT * FROM audit_entries WHERE stream_id=? ORDER BY seq",
        (stream_id,),
    ).fetchall()
    head = verify_rows(rows)
    data = markdown_bytes(rows)

    if target.exists():
        old = target.read_bytes()
        if not data.startswith(old):
            raise ValueError("audit_markdown_tampered")

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with temporary.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, target)

    through = 0 if not rows else rows[-1]["seq"]
    conn.execute(
        """
        UPDATE audit_mirror_state
        SET exported_seq=?, exported_head=?
        WHERE stream_id=?
        """,
        (through, head, stream_id),
    )
    return through, head
