"""Tests for idempotent init, default paths and legacy schema migrations."""

from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from commscoach import db, paths
from commscoach.db import schema as db_schema
from tests.db_schema_case import (
    EXPECTED_TABLES,
    NOW,
    index_names,
    table_names,
)
from tests.timezone_case import local_timezone


class InitDbSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "data" / "commscoach.sqlite3"

    def test_init_returns_resolved_path(self) -> None:
        returned = db.init_db(self.db_path)
        self.assertEqual(returned, self.db_path)
        self.assertTrue(returned.is_file())

    def test_init_applies_data_dir_and_file_permissions(self) -> None:
        db.init_db(self.db_path)
        data_mode = stat.S_IMODE(self.db_path.parent.stat().st_mode)
        file_mode = stat.S_IMODE(self.db_path.stat().st_mode)
        self.assertEqual(data_mode, 0o700)
        self.assertEqual(file_mode, 0o600)

    def test_init_refuses_a_foreign_sqlite_file_and_leaves_it_untouched(self) -> None:
        paths.ensure_data_dir(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("CREATE TABLE invoices (id INTEGER PRIMARY KEY, total REAL)")
            conn.execute("INSERT INTO invoices (total) VALUES (12.5)")
            conn.commit()
        os.chmod(self.db_path, 0o644)

        with self.assertRaisesRegex(db.DBError, "did not create"):
            db.init_db(self.db_path)

        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(table_names(conn), {"invoices"})
        self.assertEqual(stat.S_IMODE(self.db_path.stat().st_mode), 0o644)

    def test_init_is_idempotent(self) -> None:
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            conn.execute(
                "INSERT INTO people (handle, name, is_self, created_at, updated_at)"
                " VALUES (?, ?, 0, ?, ?)",
                ("alice", "Alice", NOW, NOW),
            )
            conn.commit()

        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            (count,) = conn.execute("SELECT COUNT(*) FROM people").fetchone()
            self.assertEqual(count, 1)
            self.assertEqual(db.get_schema_version(conn), db.SCHEMA_VERSION)
            (meta_count,) = conn.execute(
                "SELECT COUNT(*) FROM _meta WHERE key = 'schema_version'"
            ).fetchone()
            self.assertEqual(meta_count, 1)

    def test_init_migrates_v1_database_without_data_loss(self) -> None:
        paths.ensure_data_dir(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            conn.executescript(db_schema.SCHEMA_V1_SQL)
            conn.execute("CREATE INDEX idx_entries_occurred_at ON entries (occurred_at)")
            conn.execute("INSERT INTO _meta (key, value) VALUES ('schema_version', '1')")
            conn.execute(
                "INSERT INTO people (handle, name, is_self, created_at, updated_at)"
                " VALUES (?, ?, 1, ?, ?)",
                ("me", "Me", NOW, NOW),
            )
            conn.execute(
                "INSERT INTO entries (body, source, occurred_at, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    "original entry",
                    "email",
                    "2026-06-20T14:00:00-04:00",
                    NOW,
                    NOW,
                ),
            )
            conn.execute(
                "INSERT INTO entries (body, source, occurred_at, created_at, updated_at)"
                " VALUES (?, NULL, ?, ?, ?)",
                ("unparseable entry", "legacy-value", NOW, NOW),
            )
            conn.commit()

        db.init_db(self.db_path)

        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(db.get_schema_version(conn), db.SCHEMA_VERSION)
            self.assertTrue(EXPECTED_TABLES.issubset(table_names(conn)))
            person = conn.execute("SELECT handle, name FROM people").fetchone()
            entries = conn.execute(
                "SELECT body, source, occurred_at FROM entries ORDER BY id"
            ).fetchall()
            self.assertEqual(dict(person), {"handle": "me", "name": "Me"})
            self.assertEqual(
                dict(entries[0]),
                {
                    "body": "original entry",
                    "source": "email",
                    "occurred_at": "2026-06-20T18:00:00+00:00",
                },
            )
            # Unparsable text moves into the body so stats, filters, and
            # export/import keep working, and nothing is lost.
            self.assertIsNone(entries[1]["occurred_at"])
            self.assertEqual(
                entries[1]["body"],
                "unparseable entry\n\n(Originally recorded occurrence time: legacy-value)",
            )
            indexes = index_names(conn)
            self.assertIn("idx_entries_effective_at", indexes)
            self.assertNotIn("idx_entries_occurred_at", indexes)

    def test_init_reads_legacy_relative_occurrence_against_creation_time(self) -> None:
        paths.ensure_data_dir(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            conn.executescript(db_schema.SCHEMA_V1_SQL)
            conn.execute("INSERT INTO _meta (key, value) VALUES ('schema_version', '1')")
            conn.execute(
                "INSERT INTO entries (body, source, occurred_at, created_at, updated_at)"
                " VALUES ('legacy', NULL, 'yesterday 9am', ?, ?)",
                ("2026-06-20T16:00:00+00:00", "2026-06-20T16:00:00+00:00"),
            )
            conn.commit()

        with local_timezone("UTC"):
            db.init_db(self.db_path)

        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(
                conn.execute("SELECT occurred_at FROM entries").fetchone()[0],
                "2026-06-19T09:00:00+00:00",
            )

    def test_init_migrates_v2_database_without_data_loss(self) -> None:
        paths.ensure_data_dir(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            conn.executescript(db_schema.SCHEMA_V1_SQL)
            conn.executescript(db_schema.SCHEMA_V2_SQL)
            conn.execute("INSERT INTO _meta (key, value) VALUES ('schema_version', '2')")
            conn.execute(
                "INSERT INTO entries (body, source, occurred_at, created_at, updated_at)"
                " VALUES ('kept entry', NULL, NULL, ?, ?)",
                (NOW, NOW),
            )
            conn.execute(
                "INSERT INTO reviews"
                " (body, scope_kind, scope_limit, created_at, updated_at)"
                " VALUES ('kept review', 'latest', 1, ?, ?)",
                (NOW, NOW),
            )
            conn.commit()

        db.init_db(self.db_path)

        with closing(db.connect(self.db_path)) as conn:
            self.assertEqual(db.get_schema_version(conn), db.SCHEMA_VERSION)
            self.assertTrue(EXPECTED_TABLES.issubset(table_names(conn)))
            self.assertEqual(
                conn.execute("SELECT body FROM entries").fetchone()["body"],
                "kept entry",
            )
            self.assertEqual(
                conn.execute("SELECT body FROM reviews").fetchone()["body"],
                "kept review",
            )

    def test_init_resolves_default_path_when_none(self) -> None:
        fake_db = Path(self._tmp.name) / "from-env.sqlite3"
        prev = os.environ.get(paths.ENV_VAR)
        os.environ[paths.ENV_VAR] = str(fake_db)
        try:
            returned = db.init_db()
        finally:
            if prev is None:
                del os.environ[paths.ENV_VAR]
            else:
                os.environ[paths.ENV_VAR] = prev
        self.assertEqual(returned, fake_db)
        self.assertTrue(fake_db.is_file())
