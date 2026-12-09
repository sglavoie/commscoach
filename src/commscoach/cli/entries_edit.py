"""The ``commscoach entry edit`` command and helpers shared with ``entry add``."""

from __future__ import annotations

import argparse
import shlex
import sys
from typing import Any

from .. import db
from ..db.common import handle_key, write_transaction
from ..db.tags import normalize_tag_list
from .common import (
    EDIT_IN_EDITOR,
    UsageError,
    command_prefix,
    edit_verb,
    open_db,
    parse_when_or_raise,
    read_body_arg,
)
from .editor import compose_in_editor
from .entries_format import emit_entry
from .people import confirm_new_people, create_people

ENTRY_PREAMBLE = (
    "Write the entry body below. Lines beginning with #> are ignored.\n"
    "Optional prompts (answer any that help):\n"
    "What did you want?\n"
    "What did you say?\n"
    "How did they respond?\n"
    "What would you like feedback on?"
)
# Editing reopens text already written, so the add-time prompts would only clutter it.
ENTRY_EDIT_PREAMBLE = "Edit the entry body below. Lines beginning with #> are ignored."


def _reject_empty_links(args: argparse.Namespace, *, clear_hint: bool) -> None:
    """Reject an empty ``--person``/``--tag`` (say, an unset ``$VAR``).

    On add it would silently drop the link; on edit it would clear every link.
    """
    if args.people == []:
        hint = "; use --clear-people to remove every person" if clear_hint else ""
        raise db.DBError(f"--person needs a handle{hint}")
    if args.tags is not None and not normalize_tag_list(args.tags):
        hint = "; use --clear-tags to remove every tag" if clear_hint else ""
        raise db.DBError(f"--tag needs a tag{hint}")


def _clean_source(value: str | None) -> str | None:
    """Strip a ``--source`` value; a blank one means no source."""
    return (value.strip() or None) if value is not None else None


def cmd_entry_edit(args: argparse.Namespace) -> int:
    if args.clear_tags and args.tags is not None:
        raise UsageError("--clear-tags cannot be combined with --tag")
    if args.clear_people and args.people is not None:
        raise UsageError("--clear-people cannot be combined with --person")
    if (args.add_tag or args.remove_tag) and (args.tags is not None or args.clear_tags):
        raise UsageError("--add-tag/--remove-tag cannot be combined with --tag/--clear-tags")
    if (args.add_person or args.remove_person) and (args.people is not None or args.clear_people):
        raise UsageError(
            "--add-person/--remove-person cannot be combined with --person/--clear-people"
        )
    added_tags = normalize_tag_list(args.add_tag)
    removed_tags = set(normalize_tag_list(args.remove_tag))
    if removed_tags.intersection(added_tags):
        raise UsageError("cannot add and remove the same tag")
    _reject_empty_links(args, clear_hint=True)
    removed_people = {handle_key(handle) for handle in args.remove_person}
    if removed_people.intersection(handle_key(handle) for handle in args.add_person):
        raise UsageError("cannot add and remove the same person")

    update_kwargs: dict[str, Any] = {}
    if args.body is not None and args.body is not EDIT_IN_EDITOR:
        update_kwargs["body"] = read_body_arg(
            args.body,
            what="body",
            template="",
            preamble=ENTRY_PREAMBLE,
            isatty=sys.stdin.isatty,
            compose=compose_in_editor,
        )
    if args.source is not None:
        update_kwargs["source"] = _clean_source(args.source)
    if args.occurred_at is not None:
        update_kwargs["occurred_at"] = (
            parse_when_or_raise(args.occurred_at) if args.occurred_at else None
        )
    if args.clear_tags:
        update_kwargs["tags"] = ()
    elif args.tags is not None:
        update_kwargs["tags"] = tuple(args.tags)
    if args.clear_people:
        update_kwargs["people"] = ()
    elif args.people is not None:
        update_kwargs["people"] = tuple(args.people)

    has_link_edits = bool(args.add_tag or args.remove_tag or args.add_person or args.remove_person)
    if not update_kwargs and args.body is not EDIT_IN_EDITOR and not has_link_edits:
        raise db.DBError(
            "entry edit requires at least one of "
            "--body/--source/--occurred-at/--tag/--clear-tags/--person/--clear-people/"
            "--add-tag/--remove-tag/--add-person/--remove-person"
        )

    with open_db(args) as conn:
        current = db.get_entry(conn, args.entry_id)
        if current is None:
            raise db.EntryNotFoundError(args.entry_id)
        if args.add_tag or args.remove_tag:
            update_kwargs["tags"] = [
                tag for tag in (*current.tags, *added_tags) if tag not in removed_tags
            ]
        if args.add_person or args.remove_person:
            handles = [p.handle for p in current.people] + args.add_person
            update_kwargs["people"] = [
                handle for handle in handles if handle_key(handle) not in removed_people
            ]
        new_people = confirm_new_people(
            conn,
            args.people or args.add_person,
            assume_yes=args.yes,
            command=command_prefix(args),
        )
        if args.body is EDIT_IN_EDITOR:
            update_kwargs["body"] = read_body_arg(
                None,
                what="body",
                template=current.body,
                preamble=ENTRY_EDIT_PREAMBLE,
                isatty=sys.stdin.isatty,
                compose=compose_in_editor,
                flag="--body",
            )
        with write_transaction(conn):
            create_people(conn, new_people)
            entry = db.update_entry(conn, args.entry_id, **update_kwargs)
        body_changed = entry.body != current.body
        has_feedback = body_changed and bool(db.feedback_entry_ids(conn, (entry.id,)))
        review_ids = (
            [
                row[0]
                for row in conn.execute(
                    "SELECT review_id FROM review_entries WHERE entry_id = ? ORDER BY review_id",
                    (entry.id,),
                )
            ]
            if body_changed
            else []
        )
    emit_entry(args, entry, human_prefix=edit_verb(current.updated_at, entry.updated_at))
    if has_feedback or review_ids:
        command = command_prefix(args)
        print("Existing coaching may refer to the previous text.", file=sys.stderr)
        if has_feedback:
            print(
                shlex.join([*command, "entry", "show", str(entry.id), "--with-feedback"]),
                file=sys.stderr,
            )
        for review_id in review_ids:
            print(
                shlex.join([*command, "review", "show", str(review_id), "--with-entries"]),
                file=sys.stderr,
            )
    return 0
