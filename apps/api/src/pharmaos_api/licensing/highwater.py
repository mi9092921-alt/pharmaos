"""The licence high-water mark, mirrored outside the database (audit finding).

The high-water mark is what stops a clock rollback from un-expiring a licence:
status is decided against `max(now, high_water)`. It lived only in the database
(license_state.high_water_utc and the head of the license_clock_events chain),
so restoring an older backup rolled it back with everything else and a restore
could un-expire a licence the owner had let lapse.

This mirrors it to a file in the pgdata directory, outside the restored
contents, exactly like the restore-review marker (services/restore_marker.py):
the database copy is the working value, the file is the durable fact. On every
evaluation the effective high-water is the LATER of the two, and a database
value behind the file is reported as a rollback incident instead of silently
winning.

Deliberately dependency-free: the licensing evaluation imports it and nothing
else should need to.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

FILE_NAME = ".license-highwater"


def path(pgdata_dir: Path) -> Path:
    return pgdata_dir / FILE_NAME


def read(pgdata_dir: Path) -> datetime | None:
    """The durable high-water, or None when the file is absent or unreadable."""
    try:
        raw = path(pgdata_dir).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def record(pgdata_dir: Path, value: datetime | None) -> None:
    """Advance the durable high-water to `value`. It is NEVER lowered: a lower
    value means the database was restored from an older backup, which is exactly
    what this file exists to survive."""
    if value is None:
        return
    current = read(pgdata_dir)
    if current is not None and current >= value:
        return
    target = path(pgdata_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(value.isoformat(), encoding="utf-8")
