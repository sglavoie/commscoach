"""Shared fixtures for the database dump and restore tests."""

from __future__ import annotations

from pathlib import Path

from commscoach import db

from .db_case import DBTestCase

# The canonical UTC form the CLI writes; restore normalizes to it.
STAMP = "2026-06-20T00:00:00+00:00"


def seed_complete_store(conn: object) -> None:
    me = db.create_person(conn, "me", name="Me", is_self=True)
    alex = db.create_person(conn, "alex", name="Alex")
    first = db.create_entry(
        conn,
        "first",
        source="slack",
        occurred_at="2026-08-20T09:30:00+00:00",
        tags=("work", "coaching"),
        people=(me.handle, alex.handle),
    )
    second = db.create_entry(
        conn,
        "second",
        tags=("work",),
        people=(alex.handle,),
    )
    third = db.create_entry(
        conn,
        "third",
        tags=("personal", "coaching"),
        people=(me.handle,),
    )
    first_note = db.create_feedback(conn, first.id, "first feedback")
    db.create_feedback(conn, first.id, "second feedback")
    db.create_feedback(conn, third.id, "third feedback")
    review = db.create_review(
        conn,
        "review",
        [third.id, first.id, second.id],
        scope_limit=3,
    )
    db.set_person_note(conn, alex.id, "Remember this context")
    db.create_goal(
        conn,
        "Active experiment",
        detail="Ask a follow-up",
        person_handle=alex.handle,
        review_id=review.id,
    )
    closed = db.create_goal(conn, "Completed experiment")
    db.close_goal(conn, closed.id, outcome="It helped")
    active = db.list_goals(conn)[0]
    db.add_goal_checks(
        conn, first_note.id, [(active.id, "advanced", "Asked first"), (closed.id, "neutral", None)]
    )


class DumpStoreTestCase(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        seed_complete_store(self.conn)

    def _fresh_connection(self) -> object:
        restored_path = Path(self._tmp.name) / "restored" / "commscoach.sqlite3"
        db.init_db(restored_path)
        restored = db.connect(restored_path)
        self.addCleanup(restored.close)
        return restored
