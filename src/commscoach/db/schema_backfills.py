"""One-time data backfills run while upgrading an existing database."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from ..timeparse import TimeParseError, parse_when
from .people import renormalize_handles
from .tags import renormalize_tag_names

_OCCURRED_AT_BACKFILL_KEY = "occurred_at_utc_backfill_v2"
_NAMES_BACKFILL_KEY = "unicode_names_backfill_v1"


def _normalize_occurred_at_once(conn: sqlite3.Connection) -> None:
    """Turn every legacy occurrence value into a canonical UTC timestamp, once.

    Before occurrence times were parsed at input, ``--occurred-at`` stored raw
    text. Relative text ("yesterday") is read against the entry's own creation
    time, which is when it was written, rather than the time of the upgrade.
    Text that still cannot be parsed would break stats, date filters, and
    re-importing an export, so it moves into the end of the body (nothing is
    lost) and the entry falls back to its creation time.

    The v1 pass resolved relative text against the upgrade time and left
    unparsable text in place; v2 re-runs over any database, which is safe
    because canonical values are left untouched.
    """
    already_done = conn.execute(
        "SELECT 1 FROM _meta WHERE key = ?", (_OCCURRED_AT_BACKFILL_KEY,)
    ).fetchone()
    if already_done is not None:
        return

    rows = conn.execute(
        "SELECT id, body, occurred_at, created_at FROM entries WHERE occurred_at IS NOT NULL"
    ).fetchall()
    for row in rows:
        raw = row["occurred_at"]
        try:
            normalized = parse_when(raw, now=_local_reference(row["created_at"]))
        except TimeParseError:
            body = f"{row['body'].rstrip()}\n\n(Originally recorded occurrence time: {raw})"
            conn.execute(
                "UPDATE entries SET body = ?, occurred_at = NULL WHERE id = ?",
                (body, row["id"]),
            )
            continue
        if normalized != raw:
            conn.execute(
                "UPDATE entries SET occurred_at = ? WHERE id = ?",
                (normalized, row["id"]),
            )

    conn.execute(
        "INSERT INTO _meta (key, value) VALUES (?, '1')",
        (_OCCURRED_AT_BACKFILL_KEY,),
    )


def _normalize_names_once(conn: sqlite3.Connection) -> None:
    """Bring stored handles and tag names up to the current normalization, once.

    Earlier releases stored them as typed, so a decomposed accent or a leading
    ``#`` on a tag made a second record that looked like an existing one.
    """
    already_done = conn.execute(
        "SELECT 1 FROM _meta WHERE key = ?", (_NAMES_BACKFILL_KEY,)
    ).fetchone()
    if already_done is not None:
        return
    renormalize_handles(conn)
    renormalize_tag_names(conn)
    conn.execute("INSERT INTO _meta (key, value) VALUES (?, '1')", (_NAMES_BACKFILL_KEY,))


def _local_reference(created_at: str) -> datetime | None:
    """Return ``created_at`` as naive system-local time, the parser's "now"."""
    try:
        stamp = datetime.fromisoformat(created_at)
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone().replace(tzinfo=None)
    return stamp
