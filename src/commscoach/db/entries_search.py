"""Scoped filtering, full-text search, and snippets over the ``entries`` table."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from typing import Any, Literal

from ..models import Entry
from . import common
from . import tags as tags_mod
from .errors import DBError, PersonNotFoundError, TagNotFoundError
from .people import get_person_by_handle
from .rows import hydrate_entries

_PLAIN_WORDS = re.compile(r"[^\W_]+(?:\s+[^\W_]+)*")
_FTS_OPERATORS = frozenset({"AND", "OR", "NOT", "NEAR"})
# Characters that only mean something as FTS5 query syntax: phrases, prefixes,
# initial-token anchors, grouping, and column filters.
_FTS_SYNTAX = re.compile(r'["*^():{}]')


# Scripts written without spaces between words. FTS5's unicode61 tokenizer
# reads a whole run of them as one token, so a word inside a sentence is only
# found by substring search.
_UNSPACED_SCRIPTS = (
    "CJK ",
    "HIRAGANA",
    "KATAKANA",
    "HALFWIDTH KATAKANA",
    "THAI",
    "LAO",
    "KHMER",
    "MYANMAR",
)


def _has_unspaced_script(query: str) -> bool:
    return any(unicodedata.name(char, "").startswith(_UNSPACED_SCRIPTS) for char in query)


def _is_plain_words(query: str) -> bool:
    stripped = query.strip()
    return bool(_PLAIN_WORDS.fullmatch(stripped)) and not _FTS_OPERATORS.intersection(
        stripped.split()
    )


def _fts_match_query(query: str) -> str | None:
    """Return the FTS5 query for an automatic search, or ``None`` for substring search.

    Plain words become prefix terms so ``meet`` also finds ``meeting``, and a
    query using FTS5 syntax (quotes, ``*``, operators, columns) is passed
    through unchanged, so phrases and boolean searches still work. Anything
    else (``€50``, ``follow-up``, an emoji) is literal text: FTS5 reads
    non-ASCII symbols as token characters and then drops them, so ``€50``
    would match any ``50`` and ``😀`` nothing at all. Plain words in a script
    written without spaces (``会議``) are literal text too. A query without a single
    letter or digit has no searchable tokens either way.
    """
    stripped = query.strip()
    if not any(char.isalnum() for char in stripped):
        return None
    if _is_plain_words(stripped):
        if _has_unspaced_script(stripped):
            return None
        return " ".join(f'"{word}"*' for word in stripped.split())
    if _FTS_SYNTAX.search(stripped) or _FTS_OPERATORS.intersection(stripped.split()):
        return query
    return None


def _fts_folds_like_search(query: str) -> bool:
    """Report whether ``unicode61`` folds ``query`` exactly as ``search_fold`` does.

    The tokenizer lowercases and strips diacritics but does not casefold
    (``ß`` stays ``ß``) or apply compatibility forms (``ﬁ``), so only for such
    queries does the index decide every ASCII entry on its own.
    """
    decomposed = unicodedata.normalize("NFD", query)
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return stripped.lower() == common.search_fold(query)


def _scope_filters(
    conn: sqlite3.Connection,
    *,
    tag: str | None,
    person_handle: str | None,
    since: str | None,
    until: str | None,
) -> tuple[list[str], list[Any]]:
    """Share scope predicates between entry retrieval and completeness counts.

    An unknown tag or person raises instead of matching nothing, so a typo is
    never mistaken for "no entries in that scope yet".
    """
    common.validate_range_bounds(since, until, since_name="since", until_name="until")
    where: list[str] = []
    params: list[Any] = []
    # Blank filters raise rather than being skipped: an unset $VAR must not
    # silently widen a filtered search to every entry.
    if tag is not None:
        tag = tags_mod._require_name(tag, what="tag")
        if tags_mod._find_tag_id(conn, tag) is None:
            raise TagNotFoundError(tag, hint="'commscoach tag list' shows existing tags")
        where.append(
            "EXISTS ("
            "SELECT 1 FROM entry_tags et"
            " JOIN tags t ON t.id = et.tag_id"
            " WHERE et.entry_id = e.id AND t.name = ?)"
        )
        params.append(tag)
    if person_handle is not None:
        if get_person_by_handle(conn, person_handle) is None:
            raise PersonNotFoundError(person_handle)
        where.append(
            "EXISTS ("
            "SELECT 1 FROM entry_people ep"
            " JOIN people p ON p.id = ep.person_id"
            " WHERE ep.entry_id = e.id AND handle_key(p.handle) = handle_key(?))"
        )
        params.append(person_handle)
    if since is not None:
        where.append("COALESCE(e.occurred_at, e.created_at) >= ?")
        params.append(common.date_bound_timestamp(since, name="since"))
    if until is not None:
        where.append("COALESCE(e.occurred_at, e.created_at) <= ?")
        params.append(common.date_bound_timestamp(until, name="until", upper=True))
    return where, params


def count_scoped_entries(
    conn: sqlite3.Connection,
    *,
    tag: str | None = None,
    person_handle: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> int:
    """Count a review's matching entries without hydrating the omitted rows."""
    where, params = _scope_filters(
        conn,
        tag=tag,
        person_handle=person_handle,
        since=since,
        until=until,
    )
    sql = "SELECT COUNT(*) FROM entries e"
    if where:
        sql += " WHERE " + " AND ".join(where)
    return conn.execute(sql, params).fetchone()[0]


def search_entries(
    conn: sqlite3.Connection,
    *,
    query: str | None = None,
    source: str | None = None,
    tag: str | None = None,
    person_handle: str | None = None,
    since: str | None = None,
    until: str | None = None,
    without_feedback: bool = False,
    limit: int | None = None,
    mode: Literal["auto", "like", "fts"] = "auto",
    oldest_first: bool = False,
) -> tuple[Entry, ...]:
    """Filter entries by content, relationships, effective date, and feedback.

    All filters combine with AND. ``query`` uses FTS5 when ``mode`` is ``auto``
    and the initialized database advertises support, while ``like`` forces a
    case-insensitive substring match and ``fts`` explicitly requests FTS5.
    In ``auto`` mode only plain words and FTS5 syntax reach the index; other
    text is matched as a substring, and malformed FTS queries silently retry
    with LIKE. ``source`` is a Unicode case-insensitive exact match on the
    stored channel (``ÉQUIPE`` is ``équipe``). ``tag`` matches
    the normalized tag name; ``person_handle`` matches case-insensitively.
    ``since`` and ``until`` are
    inclusive UTC dates or timezone-aware timestamps applied to ``COALESCE(occurred_at, created_at)``;
    ``without_feedback`` selects the coaching backlog. Results are newest-first
    unless ``oldest_first`` is set; ordering is applied before the limit.
    """
    rows = _search_entry_rows(
        conn,
        query=query,
        source=source,
        tag=tag,
        person_handle=person_handle,
        since=since,
        until=until,
        without_feedback=without_feedback,
        limit=limit,
        mode=mode,
        oldest_first=oldest_first,
    )
    return hydrate_entries(conn, rows)


def count_search_entries(
    conn: sqlite3.Connection,
    *,
    query: str | None = None,
    source: str | None = None,
    tag: str | None = None,
    person_handle: str | None = None,
    since: str | None = None,
    until: str | None = None,
    without_feedback: bool = False,
    mode: Literal["auto", "like", "fts"] = "auto",
) -> int:
    """Count all search matches using the same predicates and FTS fallback."""
    rows = _search_entry_rows(
        conn,
        query=query,
        source=source,
        tag=tag,
        person_handle=person_handle,
        since=since,
        until=until,
        without_feedback=without_feedback,
        mode=mode,
        count_only=True,
    )
    return rows[0][0]


def _search_entry_rows(
    conn: sqlite3.Connection,
    *,
    query: str | None,
    source: str | None,
    tag: str | None,
    person_handle: str | None,
    since: str | None,
    until: str | None,
    without_feedback: bool,
    mode: Literal["auto", "like", "fts"],
    limit: int | None = None,
    oldest_first: bool = False,
    count_only: bool = False,
) -> list[sqlite3.Row]:
    if limit is not None and limit < 0:
        raise DBError("limit must be non-negative")
    if mode not in {"auto", "like", "fts"}:
        raise DBError("mode must be one of: auto, like, fts")
    where, params = _scope_filters(
        conn,
        tag=tag,
        person_handle=person_handle,
        since=since,
        until=until,
    )
    if source is not None:
        if not source.strip():
            raise DBError("source must be a non-empty string")
        # NOCASE folds ASCII only; handle_key gives the same identity as handles.
        where.append("handle_key(e.source) = handle_key(?)")
        params.append(source)
    use_fts = join_fts = False
    if query is not None and not query.strip():
        # Same rule as feedback, review, and goal search.
        raise DBError("query must be a non-empty string")
    if query:
        fts_row = conn.execute("SELECT value FROM _meta WHERE key = 'fts5'").fetchone()
        fts_enabled = fts_row is not None and fts_row[0] == "1"
        if mode == "fts" and not fts_enabled:
            raise DBError("FTS5 search is unavailable")
        use_fts = mode in {"auto", "fts"} and fts_enabled
        match: str | None = query
        if use_fts and mode == "auto":
            match = _fts_match_query(query)
            use_fts = match is not None
        if use_fts and mode == "auto" and _is_plain_words(query):
            # The tokenizer folds less than search_fold, so "strasse" would miss
            # "Straße"; folded word prefixes cover the rows it cannot decide.
            where.append(
                "(e.id IN (SELECT rowid FROM entries_fts WHERE entries_fts MATCH ?)"
                " OR word_prefixes(e.body, ?, ?))"
            )
            params.extend((match, query, _fts_folds_like_search(query)))
        elif use_fts:
            join_fts = True
            where.append("entries_fts MATCH ?")
            params.append(match)
        else:
            where.append("search_fold(e.body) LIKE ? ESCAPE '!'")
            params.append(common.contains_pattern(query))
    if without_feedback:
        where.append("NOT EXISTS (SELECT 1 FROM feedback f WHERE f.entry_id = e.id)")
    sql = "SELECT " + ("COUNT(*)" if count_only else "e.*") + " FROM entries e"
    if join_fts:
        sql += " JOIN entries_fts ON entries_fts.rowid = e.id"
    if where:
        sql += " WHERE " + " AND ".join(where)
    if not count_only:
        direction = "ASC" if oldest_first else "DESC"
        sql += f" ORDER BY COALESCE(e.occurred_at, e.created_at) {direction}, e.id {direction}"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        if not use_fts or mode != "auto":
            raise
        return _search_entry_rows(
            conn,
            query=query,
            source=source,
            tag=tag,
            person_handle=person_handle,
            since=since,
            until=until,
            without_feedback=without_feedback,
            limit=limit,
            mode="like",
            oldest_first=oldest_first,
            count_only=count_only,
        )
    return rows


def search_entry_snippets(
    conn: sqlite3.Connection,
    query: str,
    entry_ids: Iterable[int],
) -> dict[int, str]:
    """Return FTS excerpts for selected search results, keyed by entry ID.

    Let SQLite locate matches so phrases, prefixes, boolean queries, and
    diacritics follow the same tokenizer as search. Missing FTS support or an
    invalid query returns no snippets, matching auto search's LIKE fallback.
    Literal callers should use their own substring excerpts instead.
    """
    ids = tuple(dict.fromkeys(entry_ids))
    match = _fts_match_query(query) if query else None
    if match is None or not ids:
        return {}
    enabled = conn.execute("SELECT value FROM _meta WHERE key = 'fts5'").fetchone()
    if enabled is None or enabled[0] != "1":
        return {}
    snippets: dict[int, str] = {}
    try:
        # Bound placeholders even when the caller searches without a limit.
        for start in range(0, len(ids), 500):
            batch = ids[start : start + 500]
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                "SELECT rowid, snippet(entries_fts, 0, '', '', '…', 32)"
                " FROM entries_fts WHERE entries_fts MATCH ?"
                f" AND rowid IN ({placeholders})",
                (match, *batch),
            ).fetchall()
            snippets.update((row[0], row[1]) for row in rows)
    except sqlite3.OperationalError:
        return {}
    return snippets
