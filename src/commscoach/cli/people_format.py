"""Human and JSON rendering for ``commscoach person`` output."""

from __future__ import annotations

import argparse
from typing import Any

from .. import db
from . import style
from .common import plural, print_json
from .serializers import person_to_dict


def _format_person_human(person: db.Person) -> str:
    parts = [f"[{person.id}]", f"@{person.handle}"]
    if person.name:
        parts.append(f"name: {person.name}")
    if person.is_self:
        parts.append("(self)")
    return " ".join(parts)


def _emit_person(
    args: argparse.Namespace,
    person: db.Person,
    *,
    human_prefix: str | None = None,
    note: db.PersonNote | None = None,
    include_notes: bool = False,
) -> None:
    if args.json:
        payload = person_to_dict(person)
        if include_notes:
            payload["notes"] = note.body if note is not None else None
        print_json(payload)
        return
    line = _format_person_human(person)
    if human_prefix:
        print(f"{human_prefix} {line}")
    else:
        print(line)
    if include_notes and note is not None:
        print(f"\nNotes:\n{note.body}")


def _emit_people(args: argparse.Namespace, people: tuple[db.Person, ...]) -> None:
    if args.json:
        print_json([person_to_dict(p) for p in people])
        return
    if not people:
        print("(no people)")
        return
    if style.pretty():
        handle_w = max(len(p.handle) for p in people) + 1
        for person in people:
            row = (
                f"  {style.ident(str(person.id).rjust(3))}  "
                f"{style.pad(style.handle(person.handle), handle_w + 1)} "
                + (person.name or "")
                + (style.muted("  (you)") if person.is_self else "")
            )
            print(row.rstrip())
        return
    for person in people:
        print(_format_person_human(person))


SPARK_WEEKS = 12


def _pretty_activity(people, activity, times) -> list[str]:  # type: ignore[no-untyped-def]
    """One row per person: handle, a 12-week sparkline, last talk, and their rhythm."""
    from datetime import datetime

    from . import insights

    today = datetime.now().date()
    handle_w = max(len(p.handle) for p in people) + 1
    name_w = min(18, max((len(p.name or "") for p in people), default=0))
    rows = []
    for person in people:
        summary = activity[person.id]
        when = times.get(person.id, ())
        cells = [style.pad(style.handle(person.handle), handle_w + 1)]
        if name_w:
            cells.append(style.pad(style.clip(person.name or "", name_w), name_w))
        if person.is_self:
            rows.append("  " + "  ".join(cells) + style.muted("  (you)"))
            continue
        cells.append(
            style.paint(style.sparkline(insights.weekly_counts(when, today, SPARK_WEEKS)), "green")
        )
        last = summary.last_logged_interaction
        cells.append(style.pad(style.short_when(last) if last else style.muted("never"), 10))
        cells.append(style.pad(plural(summary.interaction_count, "talk"), 9))
        beat = insights.rhythm(when)
        detail = []
        if beat is not None:
            detail.append(style.warn("gone quiet") if beat.quiet else "usually " + beat.usual())
        if summary.active_goal_count:
            detail.append(style.warn("◎ ") + plural(summary.active_goal_count, "goal"))
        rows.append("  " + "  ".join(cells) + "  " + style.muted(style.SEP).join(detail))
    return [row.rstrip() for row in rows]


def _resolve_existing_person(conn: Any, handle: str) -> db.Person:
    person = db.get_person_by_handle(conn, handle)
    if person is None:
        raise db.PersonNotFoundError(handle)
    return person
