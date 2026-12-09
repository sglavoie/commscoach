"""Read-only database lookups behind the dynamic shell completions."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from .. import db, paths
from .common import first_prose_line, truncate

HANDLE = "handle"
TAG = "tag"
ENTRY = "entry"
GOAL = "goal"
FEEDBACK = "feedback"
REVIEW = "review"

DESCRIPTION_WIDTH = 60
_ID_LIMIT = 50


def query(kind: str, partial: str, db_arg: str | None) -> list[tuple[str, str | None]]:
    conn = _open_read_only(db_arg)
    if conn is None:
        return []
    with closing(conn):
        try:
            return _QUERIES[kind](conn, partial)
        except (sqlite3.Error, KeyError):
            return []


def _open_read_only(db_arg: str | None) -> sqlite3.Connection | None:
    try:
        db_path = paths.resolve_db_path(db_arg or None)
    except Exception:  # e.g. the legacy-iCloud refusal: offer static candidates only
        return None
    try:
        if not db_path.is_file():
            return None
        uri = f"file:{quote(str(Path(db_path).resolve()), safe='/')}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=0.5)
    except (OSError, sqlite3.Error):
        return None
    try:
        row = conn.execute("SELECT value FROM _meta WHERE key = 'schema_version'").fetchone()
    except sqlite3.Error:
        row = None
    if row is None or str(row[0]) != str(db.SCHEMA_VERSION):
        conn.close()
        return None
    return conn


def _like_prefix(partial: str) -> str:
    escaped = partial.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "%"


def _query_handles(conn: sqlite3.Connection, partial: str) -> list[tuple[str, str | None]]:
    rows = conn.execute(
        "SELECT handle, name, is_self FROM people"
        " WHERE handle LIKE ? ESCAPE '\\' ORDER BY is_self DESC, handle",
        (_like_prefix(partial),),
    ).fetchall()
    return [
        (handle, " ".join(filter(None, [name, "(self)" if is_self else None])) or None)
        for handle, name, is_self in rows
        if "," not in handle and not any(ch.isspace() for ch in handle)
    ]


def _query_tags(conn: sqlite3.Connection, partial: str) -> list[tuple[str, str | None]]:
    rows = conn.execute(
        "SELECT t.name, COUNT(et.entry_id) FROM tags t"
        " LEFT JOIN entry_tags et ON et.tag_id = t.id"
        " WHERE t.name LIKE ? ESCAPE '\\' GROUP BY t.id ORDER BY t.name",
        (_like_prefix(partial),),
    ).fetchall()
    return [
        (name, f"{count} {'entry' if count == 1 else 'entries'}")
        for name, count in rows
        if "," not in name and not any(ch.isspace() for ch in name)
    ]


def _id_rows(conn: sqlite3.Connection, sql: str, partial: str) -> list[tuple]:
    if partial and not partial.isdigit():
        return []
    return conn.execute(sql, (_like_prefix(partial), _ID_LIMIT)).fetchall()


def _excerpt(body: str) -> str:
    return truncate(first_prose_line(body or ""), width=DESCRIPTION_WIDTH)


def _query_entries(conn: sqlite3.Connection, partial: str) -> list[tuple[str, str | None]]:
    rows = _id_rows(
        conn,
        "SELECT id, substr(body, 1, 400), substr(coalesce(occurred_at, created_at), 1, 10)"
        " FROM entries WHERE CAST(id AS TEXT) LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?",
        partial,
    )
    return [(str(row_id), f"{day} {_excerpt(body)}") for row_id, body, day in rows]


def _query_goals(conn: sqlite3.Connection, partial: str) -> list[tuple[str, str | None]]:
    rows = _id_rows(
        conn,
        "SELECT id, title, status FROM goals"
        " WHERE CAST(id AS TEXT) LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?",
        partial,
    )
    return [
        (str(row_id), f"[{status}] {truncate(title, width=50)}") for row_id, title, status in rows
    ]


def _query_feedback(conn: sqlite3.Connection, partial: str) -> list[tuple[str, str | None]]:
    rows = _id_rows(
        conn,
        "SELECT id, entry_id, substr(body, 1, 400) FROM feedback"
        " WHERE CAST(id AS TEXT) LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?",
        partial,
    )
    return [(str(row_id), f"entry {entry_id}: {_excerpt(body)}") for row_id, entry_id, body in rows]


def _query_reviews(conn: sqlite3.Connection, partial: str) -> list[tuple[str, str | None]]:
    rows = _id_rows(
        conn,
        "SELECT id, scope_kind, substr(body, 1, 400) FROM reviews"
        " WHERE CAST(id AS TEXT) LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?",
        partial,
    )
    return [(str(row_id), f"[{scope}] {_excerpt(body)}") for row_id, scope, body in rows]


_QUERIES = {
    HANDLE: _query_handles,
    TAG: _query_tags,
    ENTRY: _query_entries,
    GOAL: _query_goals,
    FEEDBACK: _query_feedback,
    REVIEW: _query_reviews,
}
