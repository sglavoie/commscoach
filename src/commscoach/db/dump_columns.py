"""Column layouts and typing rules shared by dump export and restore."""

from __future__ import annotations

# Text the write paths refuse to store blank, so an archive cannot either.
_REQUIRED_TEXT_COLUMNS: dict[str, tuple[str, ...]] = {
    "entries": ("body",),
    "feedback": ("body",),
    "reviews": ("body",),
    "goals": ("title",),
    "person_notes": ("body",),
}

_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "people": ("id", "handle", "name", "is_self", "created_at", "updated_at"),
    "entries": (
        "id",
        "body",
        "source",
        "occurred_at",
        "created_at",
        "updated_at",
    ),
    "tags": ("id", "name"),
    "feedback": ("id", "entry_id", "body", "created_at", "updated_at"),
    "reviews": (
        "id",
        "body",
        "scope_kind",
        "scope_limit",
        "scope_person_id",
        "scope_person_handle",
        "scope_tag",
        "scope_since",
        "scope_until",
        "created_at",
        "updated_at",
    ),
    "goals": (
        "id",
        "title",
        "detail",
        "status",
        "person_id",
        "review_id",
        "outcome",
        "closed_at",
        "created_at",
        "updated_at",
    ),
    "person_notes": ("person_id", "body", "created_at", "updated_at"),
    # Added in format version 3; earlier archives have no such key.
    "goal_checks": ("id", "feedback_id", "goal_id", "verdict", "note", "created_at"),
}

# Columns added after a table was already exported by a released format
# version. Archives written before then simply lack the key, so restore treats
# it as NULL rather than rejecting the row for a missing column.
_OPTIONAL_TABLE_COLUMNS: dict[str, frozenset[str]] = {
    "reviews": frozenset(
        {
            "scope_person_id",
            "scope_person_handle",
            "scope_tag",
            "scope_since",
            "scope_until",
        }
    ),
}

# Timestamp columns restored as timezone-aware UTC ISO-8601 strings, and the
# review scope bounds, which may also be bare legacy UTC dates.
_TIMESTAMP_COLUMNS = frozenset({"created_at", "updated_at", "occurred_at", "closed_at"})
_DATE_BOUND_COLUMNS = frozenset({"scope_since", "scope_until"})

# Integer columns checked before insert, so a stringly typed id fails with its
# location instead of a bare constraint error. Nullable ones may also be null.
_INTEGER_COLUMNS: dict[str, tuple[str, ...]] = {
    "people": ("id",),
    "entries": ("id",),
    "tags": ("id",),
    "feedback": ("id", "entry_id"),
    "reviews": ("id",),
    "goals": ("id",),
    "person_notes": ("person_id",),
    "goal_checks": ("id", "feedback_id", "goal_id"),
}
_NULLABLE_INTEGER_COLUMNS: dict[str, tuple[str, ...]] = {
    "reviews": ("scope_limit", "scope_person_id"),
    "goals": ("person_id", "review_id"),
}

_AUTOINCREMENT_TABLES = (
    "people",
    "entries",
    "tags",
    "feedback",
    "reviews",
    "goals",
    "goal_checks",
)
_ALL_DATA_TABLES = (*_TABLE_COLUMNS, "entry_tags", "entry_people", "review_entries")
