"""CRUD and search for the ``entries`` table and its tag/people links."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from typing import Any

from ..models import Entry
from ..timeparse import TimeParseError, parse_when
from . import common
from . import tags as tags_mod
from .entries_search import (
    _fts_match_query,
    count_scoped_entries,
    count_search_entries,
    search_entries,
    search_entry_snippets,
)
from .errors import DBError, EntryNotFoundError
from .people import resolve_person_handles
from .rows import hydrate_entries, hydrate_entry

__all__ = [
    "_fts_match_query",
    "count_scoped_entries",
    "count_search_entries",
    "search_entries",
    "search_entry_snippets",
]


def _validate_occurred_at(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise DBError("occurred_at must be a string or None")
    try:
        return parse_when(value)
    except TimeParseError as exc:
        raise DBError(f"invalid occurred_at: {exc}") from exc


@common.writes
def create_entry(
    conn: sqlite3.Connection,
    body: str,
    *,
    source: str | None = None,
    occurred_at: str | None = None,
    tags: Iterable[str] = (),
    people: Iterable[str] = (),
) -> Entry:
    """Create an entry plus its tag and people links in a single transaction.

    ``tags`` are normalized (stripped, lowercased) and de-duplicated before
    insertion. ``people`` are existing person handles; any unknown handle raises
    ``PersonNotFoundError`` *before* any row is inserted so the DB stays clean.
    """
    if not body or not body.strip():
        raise DBError("entry body must be a non-empty string")
    occurred_at = _validate_occurred_at(occurred_at)
    normalized_tags = tags_mod.normalize_tag_list(tags)
    resolved_people = resolve_person_handles(conn, people)
    now = common.utcnow_iso()
    with common.write_transaction(conn):
        cur = conn.execute(
            "INSERT INTO entries (body, source, occurred_at, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (body, source, occurred_at, now, now),
        )
        entry_id = cur.lastrowid
        for tag in normalized_tags:
            tag_id = tags_mod.upsert_tag(conn, tag)
            conn.execute(
                "INSERT OR IGNORE INTO entry_tags (entry_id, tag_id) VALUES (?, ?)",
                (entry_id, tag_id),
            )
        for person in resolved_people:
            conn.execute(
                "INSERT OR IGNORE INTO entry_people (entry_id, person_id) VALUES (?, ?)",
                (entry_id, person.id),
            )
    entry = get_entry(conn, entry_id)
    assert entry is not None
    return entry


@common.writes
def update_entry(
    conn: sqlite3.Connection,
    entry_id: int,
    *,
    body: Any = common.UNSET,
    source: Any = common.UNSET,
    occurred_at: Any = common.UNSET,
    tags: Any = common.UNSET,
    people: Any = common.UNSET,
) -> Entry:
    """Update an entry. ``tags`` and ``people``, when provided, fully replace the
    existing links (pass ``()`` to clear them). Other column args update only
    when not ``UNSET``.
    """
    current = get_entry(conn, entry_id)
    if current is None:
        raise EntryNotFoundError(entry_id)

    column_updates: list[str] = []
    params: list[Any] = []
    if body is not common.UNSET:
        if not body or not str(body).strip():
            raise DBError("entry body must be a non-empty string")
        column_updates.append("body = ?")
        params.append(body)
    if source is not common.UNSET:
        column_updates.append("source = ?")
        params.append(source)
    if occurred_at is not common.UNSET:
        occurred_at = _validate_occurred_at(occurred_at)
        column_updates.append("occurred_at = ?")
        params.append(occurred_at)

    normalized_tags = tags_mod.normalize_tag_list(tags) if tags is not common.UNSET else None
    resolved_people = resolve_person_handles(conn, people) if people is not common.UNSET else None

    # Repeating the stored values is a no-op, so ``updated_at`` only moves on change.
    if (
        (body is common.UNSET or body == current.body)
        and (source is common.UNSET or source == current.source)
        and (occurred_at is common.UNSET or occurred_at == current.occurred_at)
        and (normalized_tags is None or set(normalized_tags) == set(current.tags))
        and (
            resolved_people is None
            or {p.id for p in resolved_people} == {p.id for p in current.people}
        )
    ):
        return current

    now = common.utcnow_iso()
    with common.write_transaction(conn):
        if column_updates:
            column_updates.append("updated_at = ?")
            params.append(now)
            params.append(entry_id)
            conn.execute(
                f"UPDATE entries SET {', '.join(column_updates)} WHERE id = ?",
                params,
            )
        elif normalized_tags is not None or resolved_people is not None:
            conn.execute(
                "UPDATE entries SET updated_at = ? WHERE id = ?",
                (now, entry_id),
            )
        if normalized_tags is not None:
            unlinked = tags_mod.linked_tag_ids(conn, entry_id)
            conn.execute("DELETE FROM entry_tags WHERE entry_id = ?", (entry_id,))
            for tag in normalized_tags:
                tag_id = tags_mod.upsert_tag(conn, tag)
                conn.execute(
                    "INSERT OR IGNORE INTO entry_tags (entry_id, tag_id) VALUES (?, ?)",
                    (entry_id, tag_id),
                )
            tags_mod.gc_orphan_tags(conn, unlinked)
        if resolved_people is not None:
            conn.execute("DELETE FROM entry_people WHERE entry_id = ?", (entry_id,))
            for person in resolved_people:
                conn.execute(
                    "INSERT OR IGNORE INTO entry_people (entry_id, person_id) VALUES (?, ?)",
                    (entry_id, person.id),
                )
    updated = get_entry(conn, entry_id)
    assert updated is not None
    return updated


def get_entry(conn: sqlite3.Connection, entry_id: int) -> Entry | None:
    row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        return None
    return hydrate_entry(conn, row)


def list_entries(
    conn: sqlite3.Connection,
    *,
    since: str | None = None,
    until: str | None = None,
    limit: int | None = None,
    oldest_first: bool = False,
) -> tuple[Entry, ...]:
    """Return entries newest-first, optionally bounded by date and count."""
    return search_entries(
        conn,
        since=since,
        until=until,
        limit=limit,
        oldest_first=oldest_first,
    )


def list_entries_with_person(
    conn: sqlite3.Connection,
    person_id: int,
    *,
    exclude_entry_id: int,
    limit: int,
    before: str | None = None,
) -> tuple[Entry, ...]:
    """Return other entries newest-first, optionally before an instant (ties by id)."""
    if limit < 0:
        raise DBError("limit must be non-negative")
    where, params = _person_history_filter(person_id, exclude_entry_id, before)
    sql = "SELECT e.* FROM entries e" + where
    sql += " ORDER BY COALESCE(e.occurred_at, e.created_at) DESC, e.id DESC LIMIT ?"
    rows = conn.execute(sql, [*params, limit]).fetchall()
    return hydrate_entries(conn, rows)


def _person_history_filter(
    person_id: int,
    exclude_entry_id: int,
    before: str | None,
) -> tuple[str, list[Any]]:
    sql = " JOIN entry_people ep ON ep.entry_id = e.id WHERE ep.person_id = ? AND e.id != ?"
    params: list[Any] = [person_id, exclude_entry_id]
    if before is not None:
        # Entries at the very same instant (common with date-only "yesterday")
        # are ordered by id, matching the newest-first listing order, so an
        # earlier-logged tie still counts as history instead of vanishing.
        bound = common.date_bound_timestamp(before, name="before")
        sql += (
            " AND (COALESCE(e.occurred_at, e.created_at) < ?"
            " OR (COALESCE(e.occurred_at, e.created_at) = ? AND e.id < ?))"
        )
        params.extend((bound, bound, exclude_entry_id))
    return sql, params


def count_entries_with_person(
    conn: sqlite3.Connection,
    person_id: int,
    *,
    exclude_entry_id: int,
    before: str | None = None,
) -> int:
    """Count the same eligible history as ``list_entries_with_person``."""
    where, params = _person_history_filter(person_id, exclude_entry_id, before)
    return conn.execute("SELECT COUNT(*) FROM entries e" + where, params).fetchone()[0]


@common.writes
def delete_entry(conn: sqlite3.Connection, entry_id: int) -> bool:
    """Delete an entry and GC orphan tags. Returns ``True`` if a row was deleted."""
    with common.write_transaction(conn):
        unlinked = tags_mod.linked_tag_ids(conn, entry_id)
        cur = conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
        if cur.rowcount == 0:
            return False
        tags_mod.gc_orphan_tags(conn, unlinked)
    return True
