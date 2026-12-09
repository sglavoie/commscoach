"""Tests for the lossless database dump and restore format."""

from __future__ import annotations

import copy
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest import mock

from commscoach import db
from commscoach.db import dump as dump_mod

from .db_dump_case import STAMP, DumpStoreTestCase


class DumpRoundTripTests(DumpStoreTestCase):
    def test_round_trip_preserves_every_table_and_link(self) -> None:
        original = db.dump_to_dict(self.conn)
        restored = self._fresh_connection()

        db.load_from_dict(restored, original)

        self.assertEqual(db.dump_to_dict(restored), original)

    def test_unaddressable_handles_tags_and_string_ids_are_rejected(self) -> None:
        cases = {
            "blank handle": lambda d: d["people"][0].update(handle="  "),
            "untrimmed handle": lambda d: d["people"][0].update(handle=" me"),
            "uppercase tag": lambda d: d["tags"][0].update(name="UPPER"),
            "untrimmed tag": lambda d: d["tags"][0].update(name="upper "),
            "string id": lambda d: d["entries"][0].update(id="7"),
            "string goal person": lambda d: d["goals"][0].update(person_id="1"),
            "blank entry body": lambda d: d["entries"][0].update(body=" \n"),
            "blank feedback body": lambda d: d["feedback"][0].update(body=""),
            "blank review body": lambda d: d["reviews"][0].update(body="  "),
            "null note body": lambda d: d["person_notes"][0].update(body=None),
            "blank goal title": lambda d: d["goals"][0].update(title="\t"),
        }
        for label, mutate in cases.items():
            with self.subTest(label):
                payload = db.dump_to_dict(self.conn)
                mutate(payload)
                restored = self._fresh_connection()
                with self.assertRaises(db.DumpFormatError):
                    db.load_from_dict(restored, payload)

    def test_handles_differing_only_by_non_ascii_case_are_rejected(self) -> None:
        payload = db.dump_to_dict(self.conn)
        payload["people"][0].update(handle="Émile")
        payload["people"][1].update(handle="émile")
        restored = self._fresh_connection()
        with self.assertRaisesRegex(db.DumpFormatError, r"people\[1\]\.handle"):
            db.load_from_dict(restored, payload)
        self.assertEqual(db.dump_to_dict(restored)["people"], [])

    def test_review_entry_positions_survive(self) -> None:
        original = db.dump_to_dict(self.conn)
        restored = self._fresh_connection()
        db.load_from_dict(restored, original)

        positions = restored.execute(
            "SELECT entry_id, position FROM review_entries ORDER BY position"
        ).fetchall()

        expected = original["reviews"][0]["entries"]
        self.assertEqual(
            [(row["entry_id"], row["position"]) for row in positions],
            [(row["entry_id"], row["position"]) for row in expected],
        )

    def test_post_restore_entry_id_continues_from_max_plus_one(self) -> None:
        original = db.dump_to_dict(self.conn)
        restored = self._fresh_connection()
        db.load_from_dict(restored, original)

        created = db.create_entry(restored, "after restore")

        self.assertEqual(
            created.id,
            max(row["id"] for row in original["entries"]) + 1,
        )

    def test_non_empty_database_is_refused_and_untouched(self) -> None:
        original = db.dump_to_dict(self.conn)
        before = copy.deepcopy(original)

        with self.assertRaises(db.DatabaseNotEmptyError):
            db.load_from_dict(self.conn, original)

        self.assertEqual(db.dump_to_dict(self.conn), before)

    def test_emptiness_is_checked_under_the_write_lock(self) -> None:
        data = db.dump_to_dict(self.conn)
        target = Path(self._tmp.name) / "target.sqlite3"
        db.init_db(target)
        with closing(db.connect(target)) as conn, closing(db.connect(target)) as rival:
            rival.execute("PRAGMA busy_timeout = 0")
            real = dump_mod._database_has_data

            def check_then_race(checked_conn):
                # Another writer must not slip in between the check and the restore.
                with self.assertRaises(sqlite3.OperationalError):
                    rival.execute("BEGIN IMMEDIATE")
                return real(checked_conn)

            with mock.patch.object(dump_mod, "_database_has_data", side_effect=check_then_race):
                db.load_from_dict(conn, data)

    def test_newer_format_version_is_a_hard_error(self) -> None:
        payload = db.dump_to_dict(self.conn)
        payload["format_version"] = db.FORMAT_VERSION + 1

        with self.assertRaisesRegex(db.DumpFormatError, "unsupported dump format"):
            db.validate_dump(payload)

    def test_current_format_version_is_three(self) -> None:
        self.assertEqual(db.FORMAT_VERSION, 3)
        self.assertEqual(db.dump_to_dict(self.conn)["format_version"], 3)

    def test_round_trip_preserves_every_review_scope_column(self) -> None:
        # The CRUD layer cannot write these yet, so drive the columns directly.
        person_id = self.conn.execute("SELECT id FROM people WHERE handle = 'alex'").fetchone()[
            "id"
        ]
        self.conn.execute(
            "INSERT INTO reviews (body, scope_kind, scope_limit,"
            " scope_person_id, scope_person_handle, created_at, updated_at)"
            " VALUES ('about alex', 'person', NULL, ?, 'alex', ?, ?)",
            (person_id, STAMP, STAMP),
        )
        self.conn.execute(
            "INSERT INTO reviews (body, scope_kind, scope_tag,"
            " created_at, updated_at)"
            " VALUES ('conflict theme', 'tag', 'conflict', ?, ?)",
            (STAMP, STAMP),
        )
        self.conn.execute(
            "INSERT INTO reviews (body, scope_kind, scope_since, scope_until,"
            " created_at, updated_at)"
            " VALUES ('june', 'range', '2026-06-01', '2026-06-30', ?, ?)",
            (STAMP, STAMP),
        )
        self.conn.commit()
        original = db.dump_to_dict(self.conn)
        restored = self._fresh_connection()

        db.load_from_dict(restored, original)

        self.assertEqual(db.dump_to_dict(restored), original)
        scoped = {review["body"]: review for review in db.dump_to_dict(restored)["reviews"]}
        self.assertEqual(scoped["about alex"]["scope_person_handle"], "alex")
        self.assertEqual(scoped["conflict theme"]["scope_tag"], "conflict")
        self.assertEqual(scoped["june"]["scope_since"], "2026-06-01")
        self.assertEqual(scoped["june"]["scope_until"], "2026-06-30")

    def test_review_scope_tags_are_normalized_or_rejected(self) -> None:
        # A scope may name a tag deleted since, so no tags row carries it along.
        self.conn.execute(
            "INSERT INTO reviews (body, scope_kind, scope_tag, created_at, updated_at)"
            " VALUES ('old theme', 'tag', '#Conflict', ?, ?)",
            (STAMP, STAMP),
        )
        self.conn.commit()
        payload = db.dump_to_dict(self.conn)
        restored = self._fresh_connection()
        db.load_from_dict(restored, payload)
        (review,) = db.list_reviews(restored, scope_kind="tag", tag="conflict")
        self.assertEqual(review.scope_tag, "conflict")

        for value in ("#", "  ", 7):
            payload["reviews"][-1]["scope_tag"] = value
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(db.DumpFormatError, r"reviews\[\d+\]\.scope_tag"),
            ):
                db.validate_dump(payload)

    def test_format_version_one_archive_restores_with_null_scope_columns(self) -> None:
        # Hand-built: exactly what a pre-v4 export produced, with no scope
        # columns beyond scope_kind/scope_limit on the reviews rows.
        payload = db.dump_to_dict(self.conn)
        payload["format_version"] = 1
        payload["schema_version"] = 3
        for review in payload["reviews"]:
            for column in (
                "scope_person_id",
                "scope_person_handle",
                "scope_tag",
                "scope_since",
                "scope_until",
            ):
                del review[column]
        restored = self._fresh_connection()

        with self.assertWarns(RuntimeWarning):
            db.load_from_dict(restored, payload)

        rows = restored.execute(
            "SELECT scope_kind, scope_limit, scope_person_id,"
            " scope_person_handle, scope_tag, scope_since, scope_until"
            " FROM reviews ORDER BY id"
        ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            dict(rows[0]),
            {
                "scope_kind": "latest",
                "scope_limit": 3,
                "scope_person_id": None,
                "scope_person_handle": None,
                "scope_tag": None,
                "scope_since": None,
                "scope_until": None,
            },
        )
