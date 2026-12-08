"""The one durable fact a restore must leave behind (plan §5.4).

A restore replaces the database with an older copy, so anything the API needs to
remember about "a restore happened" cannot live in that database: it would be
restored too, or overwritten. The marker is a file in the pgdata directory,
outside the restored contents, written before the swap and cleared only after the
post-restore review has actually run.

Deliberately dependency-free: both the backup service and the API boot path
import it, and neither should drag the other in.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

MARKER_NAME = ".restore-review-pending"


def marker_path(pgdata_dir: Path) -> Path:
    return pgdata_dir / MARKER_NAME


def mark_pending(pgdata_dir: Path) -> Path:
    """Write the marker. Called before the swap, so a crash mid-restore keeps it."""
    path = marker_path(pgdata_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(datetime.now(UTC).isoformat(), encoding="utf-8")
    return path


def is_pending(pgdata_dir: Path) -> bool:
    return marker_path(pgdata_dir).is_file()


def clear(pgdata_dir: Path) -> None:
    marker_path(pgdata_dir).unlink(missing_ok=True)
