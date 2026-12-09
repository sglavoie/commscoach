"""Tests for SQLite schema v4, idempotent init, and connection settings.

These tests use temporary DB files exclusively so the default user DB is never
mutated.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from commscoach import db, paths
from commscoach.db import schema as db_schema
from tests.db_schema_case import (
    EXPECTED_TABLES,
    NOW,
    index_names,
    table_names,
)


class InitDbSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "data" / "commscoach.sqlite3"

    def test_init_creates_all_tables(self) -> None:
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            self.assertTrue(EXPECTED_TABLES.issubset(table_names(conn)))

    def test_init_creates_expected_indexes(self) -> None:
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            indexes = index_names(conn)
            effective_index_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'idx_entries_effective_at'"
            ).fetchone()["sql"]
        for required in (
            "idx_people_handle_lower",
            "idx_people_one_self",
            "idx_entries_effective_at",
            "idx_entries_created_at",
            "idx_entry_tags_tag_id",
            "idx_entry_people_person_id",
            "idx_feedback_entry_id",
            "idx_feedback_created_at",
            "idx_reviews_created_at",
            "idx_reviews_scope",
            "idx_reviews_scope_person_id",
            "idx_reviews_scope_tag",
            "idx_review_entries_entry_id",
            "idx_review_entries_review_position",
            "idx_goals_status",
            "idx_goals_person_id",
            "idx_goals_review_id",
        ):
            self.assertIn(required, indexes)
        self.assertIn("COALESCE(occurred_at, created_at) DESC", effective_index_sql)

    def test_filter_queries_use_their_indexes(self) -> None:
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            for sql, index in (
                ("SELECT id FROM reviews WHERE scope_tag = ?", "idx_reviews_scope_tag"),
            ):
                with self.subTest(index=index):
                    plan = " ".join(
                        row["detail"] for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}", ("x",))
                    )
                    self.assertIn(index, plan)

    def test_init_drops_indexes_no_query_can_use(self) -> None:
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            conn.execute(
                "CREATE INDEX idx_entries_source_nocase ON entries (source COLLATE NOCASE)"
            )
            conn.commit()
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
        self.assertNotIn("idx_entries_source_nocase", names)

    def test_init_stamps_schema_version(self) -> None:
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(db.SCHEMA_VERSION, 5)
            self.assertEqual(db.get_schema_version(conn), 5)

    def test_init_adds_no_tables_beyond_the_expected_set(self) -> None:
        db.init_db(self.db_path)
        self.assertEqual(db_schema.EXPECTED_TABLES, frozenset(EXPECTED_TABLES))

    def test_init_feature_detects_fts5_and_creates_sync_triggers(self) -> None:
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(
                conn.execute("SELECT value FROM _meta WHERE key = 'fts5'").fetchone()["value"],
                "1",
            )
            self.assertIn("entries_fts", table_names(conn))
            self.assertNotIn("entries_fts", db_schema.EXPECTED_TABLES)
            fts_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'entries_fts'"
            ).fetchone()["sql"]
            triggers = {
                row["name"]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
            }
            update_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'entries_fts_after_update'"
            ).fetchone()["sql"]
            db.validate_schema(conn)
            entry = db.create_entry(conn, "Quarterly planning", tags=("work",))
            db.update_entry(conn, entry.id, tags=["ops"])
            self.assertEqual(
                [e.id for e in db.search_entries(conn, query="quarterly", mode="fts")], [entry.id]
            )
        self.assertIn("AFTER UPDATE OF body ON entries", update_sql)
        self.assertIn("content='entries'", fts_sql)
        self.assertIn("content_rowid='id'", fts_sql)
        self.assertIn("tokenize='unicode61 remove_diacritics 2'", fts_sql)
        self.assertEqual(
            triggers,
            {
                "entries_fts_after_insert",
                "entries_fts_after_delete",
                "entries_fts_after_update",
            },
        )

    def test_init_stamps_fts5_zero_when_probe_fails(self) -> None:
        with mock.patch.object(db_schema, "_probe_fts5", return_value=False):
            db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(
                conn.execute("SELECT value FROM _meta WHERE key = 'fts5'").fetchone()["value"],
                "0",
            )
            self.assertNotIn("entries_fts", table_names(conn))
            match = db.create_entry(conn, "Quarterly planning")
            self.assertEqual(
                [entry.id for entry in db.search_entries(conn, query="arter")],
                [match.id],
            )

    def test_init_repairs_fts_triggers_before_backfilling_entry_bodies(self) -> None:
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            entry = db.create_entry(conn, "body")
            conn.execute("UPDATE entries SET occurred_at = 'whenever' WHERE id = ?", (entry.id,))
            # As on a build that cannot load the FTS table, while its triggers remain.
            conn.execute("DROP TABLE entries_fts")
            conn.execute("DELETE FROM _meta WHERE key = 'occurred_at_utc_backfill_v2'")
            conn.commit()
        with mock.patch.object(db_schema, "_probe_fts5", return_value=False):
            db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            self.assertIn("whenever", db.get_entry(conn, entry.id).body)

    def test_init_backfills_fts_once_when_counts_differ(self) -> None:
        paths.ensure_data_dir(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            conn.executescript(db_schema.SCHEMA_V1_SQL)
            conn.execute(
                "INSERT INTO entries (body, source, occurred_at, created_at, updated_at)"
                " VALUES ('legacy searchable body', NULL, NULL, ?, ?)",
                (NOW, NOW),
            )
            conn.commit()

        with mock.patch.object(
            db_schema, "_rebuild_fts5", wraps=db_schema._rebuild_fts5
        ) as rebuild:
            db.init_db(self.db_path)
            db.init_db(self.db_path)

        rebuild.assert_called_once()
        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(
                [entry.body for entry in db.search_entries(conn, query="searchable")],
                ["legacy searchable body"],
            )

    def test_init_rebuilds_fts_after_edits_made_without_fts5(self) -> None:
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            entry = db.create_entry(conn, "budget discussion")
        with mock.patch.object(db_schema, "_probe_fts5", return_value=False):
            db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            db.update_entry(conn, entry.id, body="hiring discussion")

        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(
                [found.id for found in db.search_entries(conn, query="hiring")],
                [entry.id],
            )
            self.assertEqual(db.search_entries(conn, query="budget"), ())

    def test_init_rolls_back_every_step_when_one_fails(self) -> None:
        paths.ensure_data_dir(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            conn.executescript(db_schema.SCHEMA_V1_SQL)
            conn.execute("INSERT INTO _meta (key, value) VALUES ('schema_version', '1')")
            conn.execute(
                "INSERT INTO entries (body, source, occurred_at, created_at, updated_at)"
                " VALUES ('legacy', NULL, '2026-06-20T14:00:00-04:00', ?, ?)",
                (NOW, NOW),
            )
            conn.commit()

        with (
            mock.patch.object(db_schema, "_configure_fts5", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
        ):
            db.init_db(self.db_path)

        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(db.get_schema_version(conn), 1)
            self.assertEqual(
                conn.execute("SELECT occurred_at FROM entries").fetchone()[0],
                "2026-06-20T14:00:00-04:00",
            )
            self.assertNotIn("goals", table_names(conn))
            (foreign_keys,) = conn.execute("PRAGMA foreign_keys").fetchone()
            self.assertEqual(foreign_keys, 1)

    def test_init_holds_the_write_lock_before_its_first_read(self) -> None:
        db.init_db(self.db_path)
        attempts: list[str] = []
        apply_steps = db_schema._apply_schema_steps

        def contend(conn: sqlite3.Connection) -> None:
            with closing(sqlite3.connect(self.db_path, timeout=0)) as other:
                try:
                    other.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    attempts.append(str(exc))
                else:
                    other.rollback()
                    attempts.append("acquired")
            apply_steps(conn)

        with mock.patch.object(db_schema, "_apply_schema_steps", side_effect=contend):
            db.init_db(self.db_path)
        self.assertEqual(attempts, ["database is locked"])
