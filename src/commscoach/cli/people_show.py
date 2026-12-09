"""The ``commscoach person show`` and ``prep`` command."""

from __future__ import annotations

import argparse
import shlex

from .. import db
from . import prep, style
from .common import command_prefix, first_prose_line, open_db, plural, print_json, truncate
from .feedback import _format_feedback_human
from .people_format import _emit_person, _resolve_existing_person
from .reviews_format import format_review_human
from .serializers import (
    entry_to_dict,
    feedback_to_dict,
    goal_to_dict,
    person_to_dict,
    review_to_dict,
)


def cmd_person_show(args: argparse.Namespace) -> int:
    if args.with_feedback and args.recent is None:
        raise db.DBError("--with-feedback requires --recent N")
    with open_db(args) as conn:
        person = _resolve_existing_person(conn, args.handle)
        note = db.get_person_note(conn, person.id)
        briefing = (
            prep.render(prep.gather(conn, person, note))
            if args.person_command == "prep" and not args.json and style.pretty()
            else None
        )
        reviews = (
            db.list_reviews(
                conn,
                limit=args.reviews,
                scope_kind="person",
                person_handle=person.handle,
            )
            if args.reviews is not None
            else ()
        )
        if args.recent is not None:
            entries = db.search_entries(
                conn,
                person_handle=person.handle,
                limit=args.recent,
            )
            goals = db.list_goals(
                conn,
                person_handle=person.handle,
                include_general=getattr(args, "include_general_goals", False),
            )
            hidden_general = (
                conn.execute(
                    "SELECT COUNT(*) FROM goals WHERE status = 'active' AND person_id IS NULL"
                ).fetchone()[0]
                if args.person_command == "prep" and not args.include_general_goals
                else 0
            )
            feedback = (
                {entry.id: db.list_feedback(conn, entry.id) for entry in entries}
                if args.with_feedback
                else {}
            )
            coached = (
                {entry_id for entry_id, notes in feedback.items() if notes}
                if args.with_feedback
                else db.feedback_entry_ids(conn, (e.id for e in entries))
            )
        details = (
            prep.render_details(
                conn,
                person,
                entries if args.recent is not None else (),
                coached if args.recent is not None else set(),
                reviews,
                prefix=command_prefix(args),
                has_note=note is not None,
            )
            if briefing is not None and not getattr(args, "brief", False)
            else ""
        )
    if args.json:
        payload = {
            **person_to_dict(person),
            "notes": note.body if note is not None else None,
        }
        if args.recent is not None:
            payload["recent_entries"] = [
                {
                    **entry_to_dict(entry),
                    "has_feedback": entry.id in coached,
                    **(
                        {"feedback": [feedback_to_dict(note) for note in feedback[entry.id]]}
                        if args.with_feedback
                        else {}
                    ),
                }
                for entry in entries
            ]
            payload["active_goals"] = [goal_to_dict(goal) for goal in goals]
        if args.reviews is not None:
            payload["recent_reviews"] = [review_to_dict(review) for review in reviews]
        print_json(payload)
        return 0
    brief = getattr(args, "brief", False)
    command = command_prefix(args)
    if briefing is not None:
        print(briefing)
        if brief:
            full = shlex.join([*command, "person", "prep", person.handle])
            print(style.muted(f"\nEverything: {full}"))
            return 0
        print(details)
        return 0
    _emit_person(args, person, note=note, include_notes=not brief)
    if brief and note is not None:
        print(f"\nNotes:\n{truncate(first_prose_line(note.body), width=180)}")
        print(f"  Full notes: {shlex.join([*command, 'person', 'show', person.handle])}")
    if args.recent is not None:
        # Entry commands import ensure_people, so load their renderer at call time.
        from .entries_format import emit_entries
        from .goals import _emit_goals

        if args.person_command == "prep":
            print("\nActive goals:")
            if brief:
                from .goals_format import _format_goal_short

                for goal in goals[:5]:
                    label = truncate(" ".join(_format_goal_short(goal).split()), width=180)
                    print(label + (" (general)" if goal.person is None else ""))
                    if goal.detail is not None:
                        print(f"  {truncate(first_prose_line(goal.detail), width=180)}")
                    print(f"  Full goal: {shlex.join([*command, 'goal', 'show', str(goal.id)])}")
                if not goals:
                    print("(no goals)")
                if len(goals) > 5:
                    full = [
                        *command,
                        "person",
                        "prep",
                        person.handle,
                        "--recent",
                        "0",
                        "--reviews",
                        "0",
                    ]
                    if args.include_general_goals:
                        full.append("--include-general-goals")
                    print(f"  Showing 5 of {len(goals)} active goals.")
                    print(f"  All goals: {shlex.join(full)}")
            else:
                _emit_goals(args, goals, with_detail=True)
            if hidden_general:
                full = [*command, "person", "prep", person.handle, "--include-general-goals"]
                print(f"  {plural(hidden_general, 'general goal')} not shown: {shlex.join(full)}")
        print("\nRecent interactions:")
        if args.with_feedback and entries:
            for index, entry in enumerate(entries):
                if index:
                    print()
                emit_entries(args, (entry,), coached)
                print("Feedback:")
                if brief:
                    print(
                        "\n".join(
                            f"  Feedback [{note.id}]: {truncate(first_prose_line(note.body), width=180)}"
                            for note in feedback[entry.id][-1:]
                        )
                        or "  (no feedback)"
                    )
                    if len(feedback[entry.id]) > 1:
                        print(f"  Showing latest of {len(feedback[entry.id])} feedback notes.")
                    full = shlex.join([*command, "entry", "show", str(entry.id), "--with-feedback"])
                    print(f"  Full interaction: {full}")
                else:
                    print(
                        "\n\n".join(_format_feedback_human(note) for note in feedback[entry.id])
                        or "(no feedback)"
                    )
        else:
            emit_entries(args, entries, coached)
        if args.person_command != "prep":
            print("\nActive goals:")
            _emit_goals(args, goals)
    if args.reviews is not None:
        print("\nRecent reviews:")
        if brief:
            print(
                "\n".join(
                    f"  Review [{review.id}]: {truncate(first_prose_line(review.body), width=180)}\n"
                    f"  Full review: {shlex.join([*command, 'review', 'show', str(review.id)])}"
                    for review in reviews
                )
                or "(no reviews)"
            )
        else:
            print("\n\n".join(format_review_human(review) for review in reviews) or "(no reviews)")
    return 0
