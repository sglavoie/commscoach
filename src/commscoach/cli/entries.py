"""The ``commscoach entry`` subcommands."""

from __future__ import annotations

import argparse
import sys

from .. import db
from ..db.common import write_transaction
from . import nudges
from .common import (
    EDIT_IN_EDITOR,
    add_date_bounds,
    add_oldest_first,
    command_prefix,
    confirm,
    handle_arg,
    handle_list_arg,
    non_negative_int,
    open_db,
    parse_date_bounds,
    parse_when_or_raise,
    print_json,
    read_body_arg,
    row_id,
    search_excerpt,
)
from .editor import compose_in_editor
from .entries_edit import (  # noqa: F401
    ENTRY_EDIT_PREAMBLE,
    ENTRY_PREAMBLE,
    _clean_source,
    _reject_empty_links,
    cmd_entry_edit,
)
from .entries_format import emit_entries, emit_entry
from .feedback import _format_feedback_human
from .people import confirm_new_people, create_people
from .serializers import entry_to_dict, feedback_to_dict


def register(subparsers: argparse._SubParsersAction) -> None:
    entry_parser = subparsers.add_parser(
        "entry",
        help="Manage communication entries.",
    )
    entry_sub = entry_parser.add_subparsers(dest="entry_command", metavar="SUBCOMMAND")

    def _show_entry_help(_args: argparse.Namespace) -> int:
        entry_parser.print_help()
        return 0

    entry_parser.set_defaults(func=_show_entry_help)

    add = entry_sub.add_parser("add", help="Create a new entry.")
    add.add_argument(
        "body",
        nargs="?",
        default=None,
        help=(
            "Entry body (literal text, '-' for stdin, '@PATH' for a UTF-8 file,"
            " or omit to open $EDITOR)."
        ),
    )
    add.add_argument(
        "--source",
        default=None,
        help="Channel or medium (e.g. slack, email, in-person).",
    )
    add.add_argument(
        "--occurred-at",
        dest="occurred_at",
        default=None,
        metavar="TS",
        help="When it happened (ISO-8601 or a supported relative timestamp).",
    )
    add.add_argument(
        "--tag",
        action="append",
        default=None,
        dest="tags",
        metavar="TAG",
        help=(
            "Attach a tag (repeatable or comma-separated, e.g. --tag 1on1,review;"
            " values are stripped + lowercased, and a leading # is dropped)."
        ),
    )
    add.add_argument(
        "--person",
        action="extend",
        default=None,
        dest="people",
        type=handle_list_arg,
        metavar="HANDLE",
        help="Link a person by handle (repeatable or comma-separated, e.g. --person jdoe,asmith).",
    )
    add.set_defaults(func=cmd_entry_add)

    show = entry_sub.add_parser("show", help="Show one entry by id.")
    show.add_argument("entry_id", type=row_id, metavar="ENTRY_ID")
    show.add_argument(
        "--with-feedback",
        action="store_true",
        help="Include full feedback notes, oldest first.",
    )
    show.set_defaults(func=cmd_entry_show)

    edit = entry_sub.add_parser("edit", help="Update an existing entry.")
    edit.add_argument("entry_id", type=row_id, metavar="ENTRY_ID")
    edit.add_argument(
        "--body",
        nargs="?",
        const=EDIT_IN_EDITOR,
        default=None,
        help=(
            "Replace the body (text, '-', or '@PATH'); omit the value to open"
            " $EDITOR with the current body."
        ),
    )
    edit.add_argument(
        "--source",
        default=None,
        help="Replace the source. Pass an empty string to clear it.",
    )
    edit.add_argument(
        "--occurred-at",
        dest="occurred_at",
        default=None,
        metavar="TS",
        help="Replace occurred_at (ISO-8601/relative); empty clears it.",
    )
    edit.add_argument(
        "--tag",
        action="append",
        default=None,
        dest="tags",
        metavar="TAG",
        help="Replace tag list with these values (may be repeated).",
    )
    edit.add_argument(
        "--clear-tags",
        action="store_true",
        dest="clear_tags",
        help="Remove every tag from this entry.",
    )
    edit.add_argument(
        "--person",
        action="extend",
        default=None,
        dest="people",
        type=handle_list_arg,
        metavar="HANDLE",
        help="Replace linked-people list with these handles (repeatable or comma-separated).",
    )
    edit.add_argument(
        "--clear-people",
        action="store_true",
        dest="clear_people",
        help="Remove every linked person from this entry.",
    )
    for noun in ("tag", "person"):
        for action in ("add", "remove"):
            edit.add_argument(
                f"--{action}-{noun}",
                action="append" if noun == "tag" else "extend",
                default=[],
                type=str if noun == "tag" else handle_list_arg,
                metavar="TAG" if noun == "tag" else "HANDLE",
                help=(
                    f"{action.capitalize()} a linked {noun} without replacing "
                    "the others (repeatable or comma-separated)."
                ),
            )
    edit.set_defaults(func=cmd_entry_edit)

    lst = entry_sub.add_parser(
        "list",
        help="List entries newest-first (use 'entry search' to filter by tag, person, or source).",
    )
    lst.add_argument(
        "--limit",
        type=non_negative_int,
        default=None,
        metavar="N",
        help="Cap the number of entries returned.",
    )
    add_date_bounds(lst)
    add_oldest_first(lst, noun="entries")
    lst.set_defaults(func=cmd_entry_list)

    srch = entry_sub.add_parser(
        "search",
        help="Search entries by word-prefix query (or --exact substring), tag, person, source, or date.",
    )
    srch.add_argument(
        "--query",
        default=None,
        metavar="TEXT",
        help="Body search query (FTS5 when available).",
    )
    srch.add_argument(
        "--exact",
        action="store_true",
        help="Force literal substring matching (ignoring case and accents) instead of token search.",
    )
    srch.add_argument(
        "--tag", default=None, metavar="TAG", help="Filter by a single normalized tag."
    )
    srch.add_argument(
        "--source",
        default=None,
        metavar="SOURCE",
        help="Filter by channel or medium (case-insensitive exact match).",
    )
    srch.add_argument(
        "--person",
        default=None,
        type=handle_arg,
        metavar="HANDLE",
        help="Filter by linked person handle (case-insensitive).",
    )
    add_date_bounds(srch)
    srch.add_argument(
        "--no-feedback",
        action="store_true",
        help="Show entries without feedback (the coaching backlog).",
    )
    srch.add_argument(
        "--limit",
        type=non_negative_int,
        default=20,
        metavar="N",
        help="Maximum results (default: 20, like the other searches); text output reports omitted matches.",
    )
    add_oldest_first(srch, noun="matching entries")
    srch.set_defaults(func=cmd_entry_search)

    rm = entry_sub.add_parser("rm", help="Delete an entry, its feedback, and its tag/person links.")
    rm.add_argument("entry_id", type=row_id, metavar="ENTRY_ID")
    rm.set_defaults(func=cmd_entry_rm)


def cmd_entry_add(args: argparse.Namespace) -> int:
    _reject_empty_links(args, clear_hint=False)
    people = args.people or []
    occurred_at = parse_when_or_raise(args.occurred_at) if args.occurred_at is not None else None
    with open_db(args) as conn:
        # Ask about new people before the editor opens, so declining loses no draft.
        new_people = confirm_new_people(
            conn, people, assume_yes=args.yes, command=command_prefix(args)
        )
        body = read_body_arg(
            args.body,
            what="body",
            template="",
            preamble=ENTRY_PREAMBLE,
            isatty=sys.stdin.isatty,
            compose=compose_in_editor,
        )
        with write_transaction(conn):
            create_people(conn, new_people)
            entry = db.create_entry(
                conn,
                body,
                source=_clean_source(args.source),
                occurred_at=occurred_at,
                tags=args.tags or [],
                people=people,
            )
        reaction = (
            nudges.entry_logged(conn, entry, prefix=command_prefix(args))
            if nudges.enabled(args)
            else None
        )
    if reaction is not None:
        print("\n".join(reaction))
        return 0
    emit_entry(args, entry, human_prefix="created")
    return 0


def cmd_entry_show(args: argparse.Namespace) -> int:
    with open_db(args) as conn:
        entry = db.get_entry(conn, args.entry_id)
        if entry is None:
            raise db.EntryNotFoundError(args.entry_id)
        feedback = db.list_feedback(conn, entry.id) if args.with_feedback else ()
    if args.with_feedback and args.json:
        print_json(
            {
                **entry_to_dict(entry),
                "feedback": [feedback_to_dict(item) for item in feedback],
            }
        )
    else:
        emit_entry(args, entry)
        if args.with_feedback:
            print("\nFeedback:")
            print("\n\n".join(_format_feedback_human(item) for item in feedback) or "(no feedback)")
    return 0


def cmd_entry_list(args: argparse.Namespace) -> int:
    since, until = parse_date_bounds(args)
    with open_db(args) as conn:
        entries = db.list_entries(
            conn,
            since=since,
            until=until,
            limit=args.limit,
            oldest_first=args.oldest_first,
        )
        total = (
            db.count_search_entries(conn, since=since, until=until)
            if args.limit is not None
            else len(entries)
        )
        coached = db.feedback_entry_ids(conn, (e.id for e in entries))
    emit_entries(args, entries, coached)
    if total > len(entries):
        print(f"Showing {len(entries)} of {total} entries.", file=sys.stderr)
    return 0


def cmd_entry_search(args: argparse.Namespace) -> int:
    since, until = parse_date_bounds(args)
    excerpts = {}
    with open_db(args) as conn:
        entries = db.search_entries(
            conn,
            query=args.query,
            source=args.source,
            tag=args.tag,
            person_handle=args.person,
            since=since,
            until=until,
            without_feedback=args.no_feedback,
            limit=args.limit,
            mode="like" if args.exact else "auto",
            oldest_first=args.oldest_first,
        )
        total = (
            db.count_search_entries(
                conn,
                query=args.query,
                source=args.source,
                tag=args.tag,
                person_handle=args.person,
                since=since,
                until=until,
                without_feedback=args.no_feedback,
                mode="like" if args.exact else "auto",
            )
            if args.limit is not None
            else len(entries)
        )
        if args.query and not args.json:
            snippets = (
                db.search_entry_snippets(conn, args.query, (e.id for e in entries))
                if not args.exact
                else {}
            )
            excerpts = {
                entry.id: (
                    " ".join(snippets[entry.id].split())
                    if entry.id in snippets
                    else search_excerpt(entry.body, args.query)
                )
                for entry in entries
            }
        coached = db.feedback_entry_ids(conn, (e.id for e in entries))
    emit_entries(args, entries, coached, excerpts=excerpts)
    if total > len(entries):
        print(f"Showing {len(entries)} of {total} matching entries.", file=sys.stderr)
    return 0


def cmd_entry_rm(args: argparse.Namespace) -> int:
    with open_db(args) as conn:
        if db.get_entry(conn, args.entry_id) is None:
            raise db.EntryNotFoundError(args.entry_id)
        feedback_count = conn.execute(
            "SELECT COUNT(*) FROM feedback WHERE entry_id = ?",
            (args.entry_id,),
        ).fetchone()[0]
        review_count = conn.execute(
            "SELECT COUNT(*) FROM review_entries WHERE entry_id = ?",
            (args.entry_id,),
        ).fetchone()[0]
        # Reviews whose only covered entry is this one would cover nothing after.
        emptied = [
            row[0]
            for row in conn.execute(
                "SELECT re.review_id FROM review_entries re WHERE re.entry_id = ?"
                " AND NOT EXISTS (SELECT 1 FROM review_entries other"
                " WHERE other.review_id = re.review_id AND other.entry_id != re.entry_id)"
                " ORDER BY re.review_id",
                (args.entry_id,),
            )
        ]
        emptied_note = (
            f" {'Review' if len(emptied) == 1 else 'Reviews'}"
            f" {', '.join(map(str, emptied))} will then cover no entries."
            if emptied
            else ""
        )
        prompt = (
            f"Delete entry {args.entry_id}? This will delete {feedback_count} feedback "
            f"{'note' if feedback_count == 1 else 'notes'} and remove {review_count} "
            f"{'review link' if review_count == 1 else 'review links'}; reviews themselves remain."
            + emptied_note
        )
        if not confirm(prompt, assume_yes=args.yes):
            raise db.DBError("aborted; pass --yes to confirm without a prompt")
        deleted = db.delete_entry(conn, args.entry_id)
    if not deleted:
        raise db.EntryNotFoundError(args.entry_id)
    if args.json:
        print_json({"deleted": True, "id": args.entry_id})
    else:
        print(f"deleted entry {args.entry_id}")
    if emptied:
        noun = "Review" if len(emptied) == 1 else "Reviews"
        verb = "covers" if len(emptied) == 1 else "cover"
        print(f"{noun} {', '.join(map(str, emptied))} now {verb} no entries.", file=sys.stderr)
    return 0
