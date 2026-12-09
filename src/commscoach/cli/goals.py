"""The ``commscoach goal`` subcommands."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from .. import db
from .common import (
    UsageError,
    confirm,
    edit_verb,
    handle_arg,
    non_negative_int,
    open_db,
    print_json,
    read_body_arg,
    read_body_or_raise,
    row_id,
)
from .completion import REVIEW, complete_as
from .editor import compose_in_editor
from .goals_format import (  # noqa: F401  (re-exported)
    _emit_goal,
    _emit_goals,
    _format_goal_human,
    _format_goal_short,
    _format_journey,
    format_goal_check_line,
)

_EDIT_TEXT = object()
DETAIL_PREAMBLE = (
    "Edit goal detail below. Lines beginning with #> are ignored.\n"
    "Use --clear-detail to remove detail; an empty draft will not be saved."
)
OUTCOME_PREAMBLE = "Edit goal outcome below. Lines beginning with #> are ignored."


def register(subparsers: argparse._SubParsersAction) -> None:
    goal_parser = subparsers.add_parser("goal", help="Manage coaching goals.")
    goal_sub = goal_parser.add_subparsers(dest="goal_command", metavar="SUBCOMMAND")

    def _show_goal_help(_args: argparse.Namespace) -> int:
        goal_parser.print_help()
        return 0

    goal_parser.set_defaults(func=_show_goal_help)

    add = goal_sub.add_parser("add", help="Create a new goal.")
    add.add_argument("title", help="Short goal title.")
    add.add_argument(
        "--detail",
        nargs="?",
        const=_EDIT_TEXT,
        default=None,
        help="Goal detail (text, '-', or '@PATH'); omit the value to open $EDITOR.",
    )
    add.add_argument(
        "--person",
        default=None,
        type=handle_arg,
        metavar="HANDLE",
        help="Tie the goal to an existing person (default: a general goal).",
    )
    review_flag = add.add_argument(
        "--review",
        type=row_id,
        default=None,
        metavar="ID",
        help="Record the review this goal came from.",
    )
    complete_as(review_flag, REVIEW)
    add.set_defaults(func=cmd_goal_add)

    lst = goal_sub.add_parser("list", help="List goals.")
    lst.add_argument(
        "--status",
        choices=("active", "done", "dropped", "all"),
        default="active",
        help="Goal status to list (default: active).",
    )
    lst.add_argument(
        "--person",
        default=None,
        type=handle_arg,
        metavar="HANDLE",
        help="Only goals tied to this person.",
    )
    lst.add_argument(
        "--limit",
        type=non_negative_int,
        default=None,
        metavar="N",
        help="Maximum results; text output reports omitted matches.",
    )
    lst.add_argument(
        "--oldest-first",
        action="store_true",
        help="Show oldest goals first before applying --limit (active first with --status all).",
    )
    lst.set_defaults(func=cmd_goal_list)
    lst.add_argument(
        "--with-detail",
        action="store_true",
        help="Show full detail beneath each goal.",
    )

    search = goal_sub.add_parser("search", help="Search goal titles, details, and outcomes.")
    search.add_argument(
        "--query",
        required=True,
        metavar="TEXT",
        help="Literal substring (ignoring case and accents) to find in titles, details, and outcomes.",
    )
    search.add_argument(
        "--status",
        choices=("active", "done", "dropped", "all"),
        default="all",
        help="Goal status (default: all, active goals first).",
    )
    search.add_argument(
        "--person",
        default=None,
        type=handle_arg,
        metavar="HANDLE",
        help="Only goals tied to this person.",
    )
    search.add_argument(
        "--limit",
        type=non_negative_int,
        default=20,
        metavar="N",
        help="Maximum results (default: 20); text output reports omitted matches.",
    )
    search.add_argument(
        "--oldest-first",
        action="store_true",
        help="Show oldest goals first before applying --limit.",
    )
    search.add_argument(
        "--with-detail",
        action="store_true",
        help="Show full detail beneath each goal.",
    )
    search.set_defaults(func=cmd_goal_list)
    for parser in (lst, search):
        parser.add_argument(
            "--with-outcome",
            action="store_true",
            help="Show the full recorded outcome beneath each goal.",
        )

    show = goal_sub.add_parser("show", help="Show one goal by id.")
    show.add_argument("goal_id", type=row_id, metavar="GOAL_ID")
    show.set_defaults(func=cmd_goal_show)

    edit = goal_sub.add_parser("edit", help="Update an existing goal.")
    edit.add_argument("goal_id", type=row_id, metavar="GOAL_ID")
    edit.add_argument("--title", default=None, help="Replace the goal title.")
    edit.add_argument(
        "--detail",
        nargs="?",
        const=_EDIT_TEXT,
        default=None,
        help="Replace detail (text, '-', or '@PATH'); omit the value to open $EDITOR.",
    )
    edit.add_argument("--clear-detail", action="store_true", help="Remove the detail.")
    edit.add_argument(
        "--outcome",
        nargs="?",
        const=_EDIT_TEXT,
        default=None,
        help="Replace outcome without changing status (text, '-', '@PATH', or omit for $EDITOR).",
    )
    edit.add_argument("--clear-outcome", action="store_true", help="Remove the outcome.")
    edit.add_argument(
        "--person",
        default=None,
        type=handle_arg,
        metavar="HANDLE",
        help="Tie the goal to this existing person.",
    )
    edit.add_argument(
        "--clear-person",
        action="store_true",
        help="Make the goal general (not tied to a person).",
    )
    edit.add_argument(
        "--status",
        choices=("active", "done", "dropped"),
        default=None,
        help="Set the status directly (use 'goal close' to record an outcome).",
    )
    edit.set_defaults(func=cmd_goal_edit)

    close = goal_sub.add_parser("close", help="Close a goal as done or dropped.")
    close.add_argument("goal_id", type=row_id, metavar="GOAL_ID")
    close.add_argument(
        "--outcome",
        nargs="?",
        const=_EDIT_TEXT,
        default=None,
        help="Outcome (text, '-', or '@PATH'); omit the value to open $EDITOR.",
    )
    close.add_argument(
        "--dropped",
        action="store_true",
        help="Close as dropped instead of done.",
    )
    close.set_defaults(func=cmd_goal_close)

    rm = goal_sub.add_parser("rm", help="Delete one goal.")
    rm.add_argument("goal_id", type=row_id, metavar="GOAL_ID")
    rm.set_defaults(func=cmd_goal_rm)


def _read_goal_text(value: str, *, flag: str) -> str:
    """Read ``--detail``/``--outcome`` text, rejecting an empty value like the
    editor does (an empty ``-`` on stdin used to store ``""``)."""
    text = read_body_or_raise(value)
    if not text.strip():
        raise db.DBError(f"{flag} must not be empty; omit the flag to leave it unset")
    return text


def cmd_goal_add(args: argparse.Namespace) -> int:
    with open_db(args) as conn:
        if not args.title.strip():
            raise db.DBError("goal title must be a non-empty string")
        if args.person is not None and db.get_person_by_handle(conn, args.person) is None:
            raise db.PersonNotFoundError(args.person)
        if args.review is not None and db.get_review(conn, args.review) is None:
            raise db.ReviewNotFoundError(args.review)
        if args.detail is _EDIT_TEXT:
            detail = read_body_arg(
                None,
                what="detail",
                template="",
                preamble="Write goal detail below. Lines beginning with #> are ignored.",
                isatty=sys.stdin.isatty,
                compose=compose_in_editor,
                flag="--detail",
            )
        else:
            detail = (
                _read_goal_text(args.detail, flag="--detail") if args.detail is not None else None
            )
        goal = db.create_goal(
            conn,
            args.title,
            detail=detail,
            person_handle=args.person,
            review_id=args.review,
        )
        summary = db.goal_check_summaries(conn, [goal.id])[goal.id]
    _emit_goal(args, goal, summary, human_prefix="created")
    return 0


def cmd_goal_list(args: argparse.Namespace) -> int:
    status = None if args.status == "all" else args.status
    with open_db(args) as conn:
        goals = db.list_goals(
            conn,
            status=status,
            person_handle=args.person,
            limit=args.limit,
            oldest_first=args.oldest_first,
            query=getattr(args, "query", None),
        )
        total = (
            db.count_goals(
                conn,
                status=status,
                person_handle=args.person,
                query=getattr(args, "query", None),
            )
            if args.limit is not None
            else len(goals)
        )
        summaries = db.goal_check_summaries(conn, (goal.id for goal in goals))
    _emit_goals(
        args,
        goals,
        summaries=summaries,
        with_detail=args.with_detail,
        with_outcome=args.with_outcome,
        query=getattr(args, "query", None),
    )
    if total > len(goals):
        # Active goals are the default view, as all entries are for entry list.
        query = getattr(args, "query", None)
        filtered = args.person is not None or query is not None or args.status != "active"
        noun = "matching goals" if filtered else "goals"
        print(f"Showing {len(goals)} of {total} {noun}.", file=sys.stderr)
    return 0


def cmd_goal_show(args: argparse.Namespace) -> int:
    with open_db(args) as conn:
        goal = db.get_goal(conn, args.goal_id)
        if goal is None:
            raise db.GoalNotFoundError(args.goal_id)
        checks = db.list_goal_checks(conn, goal.id)
        summary = db.goal_check_summaries(conn, [goal.id])[goal.id]
    _emit_goal(args, goal, summary, checks=checks)
    return 0


def cmd_goal_edit(args: argparse.Namespace) -> int:
    if args.clear_detail and args.detail is not None:
        raise UsageError("--clear-detail cannot be combined with --detail")
    if args.clear_person and args.person is not None:
        raise UsageError("--clear-person cannot be combined with --person")
    if args.clear_outcome and args.outcome is not None:
        raise UsageError("--clear-outcome cannot be combined with --outcome")

    edit_detail = args.detail is _EDIT_TEXT
    edit_outcome = args.outcome is _EDIT_TEXT
    update_kwargs: dict[str, Any] = {}
    if args.title is not None:
        update_kwargs["title"] = args.title
    if args.clear_detail:
        update_kwargs["detail"] = None
    elif args.detail is not None and not edit_detail:
        update_kwargs["detail"] = _read_goal_text(args.detail, flag="--detail")
    if args.clear_outcome:
        update_kwargs["outcome"] = None
    elif args.outcome is not None and not edit_outcome:
        update_kwargs["outcome"] = _read_goal_text(args.outcome, flag="--outcome")
    if args.clear_person:
        update_kwargs["person_handle"] = None
    elif args.person is not None:
        update_kwargs["person_handle"] = args.person
    if args.status is not None:
        update_kwargs["status"] = args.status

    if not update_kwargs and not edit_detail and not edit_outcome:
        raise db.DBError(
            "goal edit requires at least one of "
            "--title/--detail/--clear-detail/--outcome/--clear-outcome/--person/--clear-person/--status"
        )
    with open_db(args) as conn:
        current = db.get_goal(conn, args.goal_id)
        if current is None:
            raise db.GoalNotFoundError(args.goal_id)
        if args.title is not None and not args.title.strip():
            raise db.DBError("goal title must be a non-empty string")
        if args.person is not None and db.get_person_by_handle(conn, args.person) is None:
            raise db.PersonNotFoundError(args.person)
        if edit_detail:
            update_kwargs["detail"] = read_body_arg(
                None,
                what="detail",
                template=current.detail or "",
                preamble=DETAIL_PREAMBLE,
                isatty=sys.stdin.isatty,
                compose=compose_in_editor,
                flag="--detail",
            )
        if edit_outcome:
            update_kwargs["outcome"] = read_body_arg(
                None,
                what="outcome",
                template=current.outcome or "",
                preamble=OUTCOME_PREAMBLE + "\nUse --clear-outcome to remove the outcome.",
                isatty=sys.stdin.isatty,
                compose=compose_in_editor,
                flag="--outcome",
            )
        goal = db.update_goal(conn, args.goal_id, **update_kwargs)
        summary = db.goal_check_summaries(conn, [goal.id])[goal.id]
    _emit_goal(args, goal, summary, human_prefix=edit_verb(current.updated_at, goal.updated_at))
    return 0


def cmd_goal_close(args: argparse.Namespace) -> int:
    edit_outcome = args.outcome is _EDIT_TEXT
    outcome = (
        _read_goal_text(args.outcome, flag="--outcome")
        if args.outcome is not None and not edit_outcome
        else None
    )
    with open_db(args) as conn:
        current = db.get_goal(conn, args.goal_id)
        if current is None:
            raise db.GoalNotFoundError(args.goal_id)
        if edit_outcome:
            outcome = read_body_arg(
                None,
                what="outcome",
                template=current.outcome or "",
                preamble=OUTCOME_PREAMBLE,
                isatty=sys.stdin.isatty,
                compose=compose_in_editor,
                flag="--outcome",
            )
        goal = db.close_goal(
            conn,
            args.goal_id,
            outcome=outcome,
            dropped=args.dropped,
        )
        summary = db.goal_check_summaries(conn, [goal.id])[goal.id]
        trail = db.list_goal_checks(conn, goal.id) if summary.total else ()
    # Re-closing with the same status only corrects the outcome, if anything.
    verb = (
        "closed"
        if goal.status != current.status
        else edit_verb(current.updated_at, goal.updated_at)
    )
    _emit_goal(args, goal, summary, human_prefix=verb)
    if summary.total and not args.json:
        print(_format_journey(goal, summary, trail))
    return 0


def cmd_goal_rm(args: argparse.Namespace) -> int:
    with open_db(args) as conn:
        if db.get_goal(conn, args.goal_id) is None:
            raise db.GoalNotFoundError(args.goal_id)
        if not confirm(f"Delete goal {args.goal_id}?", assume_yes=args.yes):
            raise db.DBError("aborted; pass --yes to confirm without a prompt")
        deleted = db.delete_goal(conn, args.goal_id)
    if not deleted:
        raise db.GoalNotFoundError(args.goal_id)
    if args.json:
        print_json({"deleted": True, "id": args.goal_id})
    else:
        print(f"deleted goal {args.goal_id}")
    return 0
