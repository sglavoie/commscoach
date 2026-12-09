"""Human and JSON rendering for ``commscoach goal`` output."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime

from .. import db
from . import pretty_views, style
from .common import contains_folded, format_stamp, print_json, search_excerpt
from .serializers import goal_check_to_dict, goal_to_dict

# One glyph per verdict for the compact trail strip in ``goal show``.
VERDICT_GLYPHS = {"advanced": "✓", "hurt": "✗", "neutral": "·"}


def _format_goal_human(goal: db.Goal) -> str:
    if style.pretty():
        return pretty_views.goal_human(goal)
    parts = [f"[{goal.id}]", goal.status, f"created {format_stamp(goal.created_at)}"]
    if goal.closed_at is not None:
        parts.append(f"closed {format_stamp(goal.closed_at)}")
    lines = [" ".join(parts), goal.title]
    if goal.person is not None:
        lines.append(f"person: @{goal.person.handle}")
    if goal.review is not None:
        lines.append(f"review: {goal.review.id}")
    if goal.detail is not None:
        lines.extend(("---", goal.detail))
    if goal.outcome is not None:
        lines.extend(("---", "outcome:", goal.outcome))
    return "\n".join(lines)


def _stamp_date(iso: str) -> str:
    """Render a stored timestamp as its local ``YYYY-MM-DD`` day."""
    return format_stamp(iso)[:10]


def format_goal_check_line(check: db.GoalCheck) -> str:
    """Render one trail line: ``2026-11-02 · entry 12 · advanced — note``."""
    line = f"{_stamp_date(check.at)} · entry {check.entry_id} · {check.verdict}"
    return f"{line} — {check.note}" if check.note is not None else line


def _format_check_trail(checks: tuple[db.GoalCheck, ...], summary: db.GoalCheckSummary) -> str:
    """Render the chronological glyph strip, verdict counts, and one line per check."""
    if style.pretty():
        return pretty_views.check_trail(checks, summary)
    lines = [
        "progress: " + "".join(VERDICT_GLYPHS[check.verdict] for check in checks),
        f"advanced {summary.advanced} · hurt {summary.hurt} · neutral {summary.neutral}",
    ]
    lines.extend(format_goal_check_line(check) for check in checks)
    return "\n".join(lines)


def _occurred_verdicts(summary: db.GoalCheckSummary) -> list[tuple[str, int]]:
    """Return the ``(verdict, count)`` pairs that occurred, in a fixed order."""
    return [
        (verdict, count)
        for verdict, count in (
            ("advanced", summary.advanced),
            ("hurt", summary.hurt),
            ("neutral", summary.neutral),
        )
        if count
    ]


def _verdict_counts(summary: db.GoalCheckSummary) -> str:
    """Name only the verdicts that occurred: ``advanced 3×, hurt 1×``."""
    if style.pretty():
        return pretty_views.momentum(summary)
    return ", ".join(f"{verdict} {count}×" for verdict, count in _occurred_verdicts(summary))


def _format_journey(goal: db.Goal, summary: db.GoalCheckSummary, checks=()) -> str:  # type: ignore[no-untyped-def]
    """Summarize a closed goal's checks: ``Closed after 23 days · 6 checks (...)``."""
    if style.pretty():
        return pretty_views.journey(goal, summary, checks)
    verb = "Dropped" if goal.status == "dropped" else "Closed"
    try:
        created = datetime.fromisoformat(goal.created_at)
        closed = datetime.fromisoformat(goal.closed_at or "")
    except ValueError:
        parts = [verb]
    else:
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        if closed.tzinfo is None:
            closed = closed.replace(tzinfo=UTC)
        days = max(0, (closed - created).days)
        parts = [f"{verb} after {days} {'day' if days == 1 else 'days'}"]
    checks = f"{summary.total} {'check' if summary.total == 1 else 'checks'}"
    counts = ", ".join(f"{count} {verdict}" for verdict, count in _occurred_verdicts(summary))
    parts.append(f"{checks} ({counts})")
    if summary.first_advanced_at is not None:
        parts.append(f"first win {_stamp_date(summary.first_advanced_at)}")
    return " · ".join(parts)


def _format_goal_short(goal: db.Goal, *, now: datetime | None = None) -> str:
    if style.pretty():
        return pretty_views.goal_short(goal)
    parts = [f"[{goal.id}]", goal.status, goal.title]
    if goal.person is not None:
        parts.append(f"@{goal.person.handle}")
    if goal.is_open:
        try:
            created = datetime.fromisoformat(goal.created_at)
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            days = max(0, ((now or datetime.now(UTC)) - created).days)
            parts.append(f"· age: {days} {'day' if days == 1 else 'days'}")
        except ValueError:
            pass
    return " ".join(parts)


def _emit_goal(
    args: argparse.Namespace,
    goal: db.Goal,
    summary: db.GoalCheckSummary,
    *,
    human_prefix: str | None = None,
    checks: tuple[db.GoalCheck, ...] | None = None,
) -> None:
    """Print one goal; ``checks`` adds its trail (``goal show``)."""
    if args.json:
        payload = goal_to_dict(goal, check_summary=summary)
        if checks is not None:
            payload["checks"] = [goal_check_to_dict(check) for check in checks]
        print_json(payload)
        return
    if human_prefix:
        print(f"{human_prefix} goal {goal.id}")
    print(_format_goal_human(goal))
    if checks:
        if not style.pretty():
            print("---")
        print(_format_check_trail(checks, summary))


def _emit_goals(
    args: argparse.Namespace,
    goals: tuple[db.Goal, ...],
    *,
    with_detail: bool = False,
    query: str | None = None,
    with_outcome: bool = False,
    summaries: dict[int, db.GoalCheckSummary] | None = None,
) -> None:
    """Print a goal listing; ``summaries`` adds each goal's check counts."""
    if args.json:
        print_json(
            [
                goal_to_dict(
                    goal, check_summary=summaries[goal.id] if summaries is not None else None
                )
                for goal in goals
            ]
        )
        return
    if not goals:
        print("(no goals)")
        return
    now = datetime.now(UTC)
    for goal in goals:
        line = _format_goal_short(goal, now=now)
        if with_detail and goal.person is None:
            line += " (general)"
        if summaries is not None and summaries[goal.id].total:
            line += " · " + _verdict_counts(summaries[goal.id])
        print(line)
        if with_detail and goal.detail is not None:
            print("\n".join(f"  {line}" for line in goal.detail.splitlines()))
        if with_outcome:
            print("  outcome:")
            print(
                "\n".join(
                    f"    {line}" for line in (goal.outcome or "(no outcome recorded)").splitlines()
                )
            )
        if query is not None:
            for label, body in (
                ("title", goal.title),
                ("detail", goal.detail),
                ("outcome", goal.outcome),
            ):
                if label == "outcome" and with_outcome:
                    continue
                if body is not None and contains_folded(body, query):
                    print(f"  {label}: {search_excerpt(body, query)}")
