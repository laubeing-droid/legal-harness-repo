"""Atomic command submission (JusBench construction §3.2.3).

Every business command puts the following into ONE database transaction:

    current revision check, new business-object version, relation/dependency
    updates, command idempotency receipt, change_seq, audit chain entries,
    mirror pending marker.

`authorize()` runs BEFORE the idempotent replay return, so a主体 whose
authorization was revoked cannot read cached results through an old request
id. `apply(conn)` receives the SAME connection; internal store methods that
used to open their own connection gain `_tx` variants instead of nesting
connections.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Callable


class CommandConflict(ValueError):
    pass


def canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def execute_command(
    conn: sqlite3.Connection,
    *,
    actor_id: str,
    scope_key: str,
    request_id: str,
    command: dict,
    target_id: str | None,
    expected_revision: int | None,
    authorize: Callable[[], None],
    apply: Callable[[sqlite3.Connection], dict],
) -> dict:
    authorize()
    encoded = canonical(command)
    conn.execute("BEGIN IMMEDIATE")
    try:
        previous = conn.execute(
            """
            SELECT command_json, result_json
            FROM command_receipts
            WHERE actor_id=? AND scope_key=? AND request_id=?
            """,
            (actor_id, scope_key, request_id),
        ).fetchone()

        if previous is not None:
            if previous["command_json"] != encoded:
                raise CommandConflict("idempotency_conflict")
            result = json.loads(previous["result_json"])
            conn.execute("COMMIT")
            return result

        if target_id is not None:
            row = conn.execute(
                "SELECT revision FROM object_revisions WHERE object_id=?",
                (target_id,),
            ).fetchone()
            actual = None if row is None else row["revision"]
            if actual != expected_revision:
                raise CommandConflict("revision_conflict")

        result = apply(conn)
        conn.execute(
            """
            INSERT INTO command_receipts(
              actor_id, scope_key, request_id, command_json, result_json
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (actor_id, scope_key, request_id, encoded, canonical(result)),
        )
        conn.execute("COMMIT")
        return result
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
