"""Text previews and timestamp/scope rendering shared by the CLI listings."""

from __future__ import annotations

import re
from datetime import datetime, time

from .. import db
from ..db.common import search_fold

_HEADING_RE = re.compile(r"^\s*#{1,6}\s")
_RULE_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")


def truncate(text: str, *, width: int = 80) -> str:
    """Clip ``text`` to ``width`` characters, marking the cut with an ellipsis."""
    if len(text) <= width:
        return text
    return text[: width - 3] + "..."


def prose_lines(body: str) -> list[str]:
    """Split a markdown body into whitespace-normalized prose paragraphs.

    ATX headings, horizontal rules, and blank lines are dropped; each surviving
    run of consecutive lines collapses into one paragraph. A body made only of
    headings falls back to its first non-empty line so a preview is never empty.
    """
    paragraphs: list[str] = []
    current: list[str] = []
    for line in body.splitlines():
        if not line.strip() or _HEADING_RE.match(line) or _RULE_RE.match(line):
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        current.append(" ".join(line.split()))
    if current:
        paragraphs.append(" ".join(current))
    if not paragraphs:
        return [body.strip().split("\n", 1)[0]]
    return paragraphs


def first_prose_line(body: str) -> str:
    """Return the first prose paragraph of ``body``, or an empty string."""
    lines = prose_lines(body)
    return lines[0] if lines else ""


def _fold_with_offsets(text: str) -> tuple[str, list[int]]:
    """Fold ``text`` for search, remembering each folded character's source index."""
    folded: list[str] = []
    offsets: list[int] = []
    for index, char in enumerate(text):
        piece = search_fold(char)
        folded.append(piece)
        offsets.extend([index] * len(piece))
    return "".join(folded), offsets


def contains_folded(text: str, query: str) -> bool:
    """Report whether ``query`` occurs in ``text`` under the substring searches' folding."""
    return search_fold(query) in search_fold(text)


def search_excerpt(body: str, query: str, *, width: int = 180) -> str:
    """Show context around the first literal match, preserving matched headings.

    Matching folds case and accents like the database searches do; offsets are
    mapped back to ``body`` so the excerpt is cut from the original text. Long
    queries remain whole even when they exceed the budget.
    """
    folded, offsets = _fold_with_offsets(body)
    position = folded.find(search_fold(query)) if query else -1
    if position < 0:
        return truncate(first_prose_line(body), width=width)
    match = offsets[position]
    budget = max(width, len(query))
    start = max(0, match - (budget - len(query)) // 2)
    end = min(len(body), start + budget)
    start = max(0, end - budget)
    excerpt = " ".join(body[start:end].split())
    return ("…" if start else "") + excerpt + ("…" if end < len(body) else "")


def format_stamp(iso: str) -> str:
    """Render a stored ISO-8601 UTC timestamp as local ``YYYY-MM-DD HH:MM``.

    Unparseable values are returned verbatim so a malformed or legacy row never
    breaks a listing. On a terminal (``style.pretty``) the stamp reads as a
    person would say it instead: ``yesterday``, ``3h ago``, ``Nov 2``.
    """
    from . import style

    if style.pretty():
        return style.relative(iso)
    try:
        parsed = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M")


def _format_bound(value: str | None) -> str:
    """Render a stored range bound as the local day or time the user typed.

    Bounds are stored as UTC instants, so ``--until 2026-09-01`` is kept as the
    last microsecond of that local day, which in UTC can fall on 09-02. Whole
    local days render as a bare date; legacy date-only bounds pass through.
    """
    if not value:
        return ""
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return value
    if stamp.tzinfo is None:
        return value
    local = stamp.astimezone()
    if local.time() in (time.min, time.max):
        return local.date().isoformat()
    return local.strftime("%Y-%m-%d %H:%M")


def format_scope(review: db.Review, *, separator: str = ":") -> str:
    """Render a review's scope kind with its axis: ``person:@alice``, ``tag:conflict``.

    A ``range`` renders both bounds around ``..`` with an open side left empty
    (``range:2026-07-01..``). ``latest`` has no axis and renders as the bare
    kind. ``separator`` is the only thing that varies between surfaces: the
    ``review`` listings use the default ``:`` while the Markdown export passes
    a space, so ``person @alice`` reads as prose next to its
    ``(context limit N)`` suffix. Keeping one renderer means the human, short,
    and export forms cannot drift apart.

    ``person`` prefers the live ``scope_person``, so a renamed person is named
    by their current handle, and falls back to the denormalized
    ``scope_person_handle``, so a review of a since-deleted person still names
    them by the handle they last had. ``update_person`` keeps the two in sync on
    rename; preferring the live row means a row that somehow drifted -- an
    archive written before that fix and restored by ``import``, say -- still
    renders the truth rather than the stale copy.
    """
    kind = review.scope_kind
    if kind == "person":
        handle = (
            review.scope_person.handle
            if review.scope_person is not None
            else review.scope_person_handle
        )
        return f"{kind}{separator}@{handle}" if handle else kind
    if kind == "tag" and review.scope_tag:
        return f"{kind}{separator}{review.scope_tag}"
    if kind == "range" and (review.scope_since or review.scope_until):
        since, until = _format_bound(review.scope_since), _format_bound(review.scope_until)
        return f"{kind}{separator}{since}..{until}"
    return kind
