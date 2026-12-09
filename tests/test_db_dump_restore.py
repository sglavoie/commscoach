"""Tests for restore edge cases: goal checks, malformed archives and id sequences."""

from __future__ import annotations

import copy
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from commscoach import db

from .db_case import DBTestCase
from .db_dump_case import DumpStoreTestCase


class DumpRestoreTests(DumpStoreTestCase):
    def test_goal_checks_round_trip_with_ids_and_sequence(self) -> None:
        original = db.dump_to_dict(self.conn)
        self.assertEqual(
            [(row["goal_id"], row["verdict"], row["note"]) for row in original["goal_checks"]],
            [(1, "advanced", "Asked first"), (2, "neutral", None)],
        )
        self.assertEqual(original["sequences"]["goal_checks"], 2)
        restored = self._fresh_connection()

        db.load_from_dict(restored, original)

        self.assertEqual(db.dump_to_dict(restored)["goal_checks"], original["goal_checks"])
        self.assertEqual(db.goal_check_summaries(restored, [1])[1].advanced, 1)
        self.assertEqual(db.dump_row_counts(original)["goal_checks"], 2)

    def test_archive_without_goal_checks_restores_like_a_format_two_export(self) -> None:
        payload = db.dump_to_dict(self.conn)
        payload["format_version"] = 2
        payload["schema_version"] = 4
        payload.pop("goal_checks")
        payload["sequences"].pop("goal_checks")
        restored = self._fresh_connection()

        with self.assertWarns(RuntimeWarning):
            db.load_from_dict(restored, payload)

        dumped = db.dump_to_dict(restored)
        self.assertEqual(dumped["goal_checks"], [])
        self.assertEqual(len(dumped["feedback"]), 3)
        self.assertEqual(db.dump_row_counts(payload)["goal_checks"], 0)

    def test_invalid_goal_checks_are_rejected(self) -> None:
        cases = {
            "unknown verdict": (lambda d: d["goal_checks"][0].update(verdict="won"), "verdict"),
            "blank note": (lambda d: d["goal_checks"][0].update(note="  "), "note"),
            "multi-line note": (lambda d: d["goal_checks"][0].update(note="a\nb"), "note"),
            "string goal id": (lambda d: d["goal_checks"][0].update(goal_id="1"), "goal_id"),
            "missing verdict": (lambda d: d["goal_checks"][0].pop("verdict"), "verdict"),
        }
        for label, (mutate, column) in cases.items():
            with self.subTest(label):
                payload = db.dump_to_dict(self.conn)
                mutate(payload)
                with self.assertRaisesRegex(db.DumpFormatError, rf"goal_checks\[0\].*{column}"):
                    db.validate_dump(payload)

    def test_goal_check_naming_a_missing_goal_rolls_back(self) -> None:
        payload = db.dump_to_dict(self.conn)
        payload["goal_checks"][0]["goal_id"] = 999
        restored = self._fresh_connection()

        with self.assertRaises(db.DumpFormatError):
            db.load_from_dict(restored, payload)

        self.assertEqual(db.dump_to_dict(restored)["entries"], [])

    def test_missing_required_column_is_still_rejected(self) -> None:
        payload = db.dump_to_dict(self.conn)
        del payload["reviews"][0]["scope_kind"]

        with self.assertRaisesRegex(db.DumpFormatError, "missing column 'scope_kind'"):
            db.validate_dump(payload)

    def test_unknown_keys_and_columns_are_ignored(self) -> None:
        payload = db.dump_to_dict(self.conn)
        payload["future_table"] = [{"future": True}]
        payload["people"][0]["future_column"] = "ignored"
        restored = self._fresh_connection()

        db.load_from_dict(restored, payload)

        expected = copy.deepcopy(payload)
        expected.pop("future_table")
        expected["people"][0].pop("future_column")
        self.assertEqual(db.dump_to_dict(restored), expected)

    def test_absent_known_table_is_treated_as_empty(self) -> None:
        payload = db.dump_to_dict(self.conn)
        for table in (
            "people",
            "entries",
            "tags",
            "feedback",
            "reviews",
            "goals",
            "person_notes",
            "goal_checks",
        ):
            payload.pop(table)
        restored = self._fresh_connection()

        db.load_from_dict(restored, payload)

        self.assertEqual(db.dump_to_dict(restored)["people"], [])

    def test_schema_version_mismatch_warns_but_loads(self) -> None:
        payload = db.dump_to_dict(self.conn)
        payload["schema_version"] = db.SCHEMA_VERSION - 1
        restored = self._fresh_connection()

        with self.assertWarns(RuntimeWarning):
            db.load_from_dict(restored, payload)

        self.assertEqual(len(db.dump_to_dict(restored)["entries"]), 3)

    def test_bad_foreign_key_rolls_back_to_empty(self) -> None:
        payload = db.dump_to_dict(self.conn)
        payload["entries"][0]["person_ids"].append(999)
        restored = self._fresh_connection()

        with self.assertRaises(db.DumpFormatError):
            db.load_from_dict(restored, payload)

        restored_dump = db.dump_to_dict(restored)
        for table in (
            "people",
            "entries",
            "tags",
            "feedback",
            "reviews",
            "goals",
            "person_notes",
        ):
            self.assertEqual(restored_dump[table], [])

    def test_dry_run_performs_restore_checks_without_writes(self) -> None:
        payload = db.dump_to_dict(self.conn)
        restored = self._fresh_connection()

        db.load_from_dict(restored, payload, dry_run=True)

        self.assertEqual(db.dump_to_dict(restored)["entries"], [])


class SequenceResetTests(unittest.TestCase):
    def test_empty_but_previously_used_target_still_continues_at_dump_max(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "source.sqlite3"
            target_path = Path(tmp) / "target.sqlite3"
            db.init_db(source_path)
            db.init_db(target_path)
            with (
                closing(db.connect(source_path)) as source,
                closing(db.connect(target_path)) as target,
            ):
                first = db.create_entry(source, "source")
                for index in range(5):
                    db.create_entry(target, f"old {index}")
                target.execute("DELETE FROM entries")
                target.commit()

                db.load_from_dict(target, db.dump_to_dict(source))
                created = db.create_entry(target, "new")

                self.assertEqual(created.id, first.id + 1)

    def test_ids_of_rows_deleted_before_the_dump_are_not_reused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "source.sqlite3"
            target_path = Path(tmp) / "target.sqlite3"
            db.init_db(source_path)
            db.init_db(target_path)
            with (
                closing(db.connect(source_path)) as source,
                closing(db.connect(target_path)) as target,
            ):
                db.create_entry(source, "kept")
                deleted = db.create_entry(source, "deleted later")
                source.execute("DELETE FROM entries WHERE id = ?", (deleted.id,))
                source.commit()

                db.load_from_dict(target, db.dump_to_dict(source))
                created = db.create_entry(target, "new")

                self.assertEqual(created.id, deleted.id + 1)


class RestoreValidationTests(DBTestCase):
    def _restore(self, payload: dict) -> object:
        restored_path = Path(self._tmp.name) / "restored" / "commscoach.sqlite3"
        db.init_db(restored_path)
        restored = db.connect(restored_path)
        self.addCleanup(restored.close)
        db.load_from_dict(restored, payload)
        return restored

    def _payload_with_entry(self, **overrides: object) -> dict:
        db.create_entry(self.conn, "body")
        payload = db.dump_to_dict(self.conn)
        payload["entries"][0].update(overrides)
        return payload

    def test_offset_timestamps_are_normalized_to_utc(self) -> None:
        payload = self._payload_with_entry(occurred_at="2026-03-01T21:00:00-05:00")
        restored = self._restore(payload)
        (occurred_at,) = restored.execute("SELECT occurred_at FROM entries").fetchone()
        self.assertEqual(occurred_at, "2026-03-02T02:00:00+00:00")

    def test_unparseable_or_naive_timestamps_are_rejected(self) -> None:
        for value in ("last tuesday", "2026-03-01T21:00:00", 42):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(db.DumpFormatError, r"entries\[0\]\.occurred_at"),
            ):
                db.validate_dump(self._payload_with_entry(occurred_at=value))

    def test_timestamps_unprintable_in_some_timezone_are_rejected(self) -> None:
        for value in ("0001-01-01T00:00:00+00:00", "9999-12-31T12:00:00+00:00"):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(db.DumpFormatError, r"occurred_at is out of range"),
            ):
                db.validate_dump(self._payload_with_entry(occurred_at=value))

    def test_out_of_range_id_is_a_clean_error_and_rolls_back(self) -> None:
        payload = self._payload_with_entry(id=2**70)
        restored_path = Path(self._tmp.name) / "restored" / "commscoach.sqlite3"
        db.init_db(restored_path)
        with closing(db.connect(restored_path)) as restored:
            with self.assertRaises(db.DumpFormatError):
                db.load_from_dict(restored, payload)
            self.assertFalse(restored.in_transaction)
            self.assertEqual(db.dump_to_dict(restored)["entries"], [])


if __name__ == "__main__":
    unittest.main()
