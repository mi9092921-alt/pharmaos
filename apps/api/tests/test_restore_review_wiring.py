"""The post-restore review is actually reached by a restore (plan §5.4, G13).

The review itself was already tested; what was missing is the path from
`restore_to_cluster` to it. A restore replaces the database with an older copy,
so the reminder cannot live in that database. The marker is a file in pgdata,
written before the swap and cleared only after the review ran; the API boot path
applies it before serving anything.

These tests check both halves: the marker mechanics against a real database, and
the ordering in the source, because a review that runs after the first request is
the same as no review at all.
"""

import pathlib
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.services import mobile_auth, restore_marker

API = pathlib.Path(__file__).resolve().parents[1]
BACKUP = API / "src" / "pharmaos_api" / "services" / "backup_service.py"
MAIN = API / "src" / "pharmaos_api" / "main.py"


@pytest.fixture
async def approved_device(db_session: AsyncSession, seeded_user: dict) -> dict[str, str]:
    """A device and a live session exactly as a restore finds them: approved."""
    thumb = f"thumb-before-restore-{uuid.uuid4().hex[:8]}"
    jti = f"jti-before-restore-{uuid.uuid4().hex[:8]}"
    device_id = (
        await db_session.execute(
            text(
                "INSERT INTO mobile_devices (public_key, key_thumbprint, state, platform, model) "
                "VALUES (:k, :t, 'approved', 'android', 'Pixel before restore') RETURNING id"
            ).bindparams(k=b"spki", t=thumb)
        )
    ).scalar_one()
    user_id = (
        await db_session.execute(
            text("SELECT id FROM users WHERE username = :u"), {"u": seeded_user["username"]}
        )
    ).scalar_one()
    await db_session.execute(
        text(
            "INSERT INTO device_sessions (user_id, device_id, platform, family_id, "
            "refresh_jti_hash, state, expires_at) "
            "VALUES (:u, :d, 'android', gen_random_uuid(), :jti, 'active', "
            "NOW() + INTERVAL '30 days')"
        ),
        {"u": user_id, "d": device_id, "jti": jti},
    )
    await db_session.commit()
    return {"device_id": str(device_id), "jti": jti}


def test_marker_roundtrip(tmp_path: pathlib.Path) -> None:
    assert restore_marker.is_pending(tmp_path) is False
    restore_marker.mark_pending(tmp_path)
    assert restore_marker.is_pending(tmp_path) is True
    restore_marker.clear(tmp_path)
    assert restore_marker.is_pending(tmp_path) is False
    # clearing twice is fine: the boot path may run after a rollback cleared it
    restore_marker.clear(tmp_path)


async def test_no_marker_means_no_review(
    tmp_path: pathlib.Path, db_session: AsyncSession, approved_device: dict[str, str]
) -> None:
    """An ordinary boot must not park devices — that would lock the pharmacy out."""
    counts = await mobile_auth.apply_pending_restore_review(db_session, tmp_path)
    assert counts is None
    state = (
        await db_session.execute(
            text("SELECT state FROM mobile_devices WHERE id = :d"),
            {"d": approved_device["device_id"]},
        )
    ).scalar_one()
    assert state == "approved"


async def test_pending_marker_parks_devices_and_clears_itself(
    tmp_path: pathlib.Path, db_session: AsyncSession, approved_device: dict[str, str]
) -> None:
    restore_marker.mark_pending(tmp_path)

    counts = await mobile_auth.apply_pending_restore_review(db_session, tmp_path)

    assert counts is not None
    assert counts["devices"] >= 1
    assert counts["sessions"] >= 1
    assert restore_marker.is_pending(tmp_path) is False, "a review that ran must not run again"

    state = (
        await db_session.execute(
            text("SELECT state FROM mobile_devices WHERE id = :d"),
            {"d": approved_device["device_id"]},
        )
    ).scalar_one()
    assert state == "pending_reapproval"

    sessions = (
        await db_session.execute(
            text("SELECT state FROM device_sessions WHERE refresh_jti_hash = :j"),
            {"j": approved_device["jti"]},
        )
    ).scalar_one()
    assert sessions == "revoked"


def test_restore_marks_before_the_cluster_goes_down() -> None:
    """The marker is written before the live cluster is stopped, so a crash mid-swap
    still leaves it for the next boot."""
    source = BACKUP.read_text(encoding="utf-8")
    body = source[source.index("def restore_to_cluster") :]
    mark_at = body.index("_mark_restore_review_pending(pgdata_dir)")
    stop_at = body.index("_stop_cluster(pgdata_dir, tolerate_not_running=True)")
    assert mark_at < stop_at, "the marker must exist before the live data is moved"
    assert "_clear_restore_review_marker(pgdata_dir)" in body, "a rolled-back restore owes nothing"


def test_boot_applies_the_review_before_serving() -> None:
    """Ordering, not presence: the review must precede the background tasks and the
    yield that lets the app answer requests."""
    source = MAIN.read_text(encoding="utf-8")
    lifespan = source[source.index("async def _lifespan") :]
    review_at = lifespan.index("await _apply_pending_restore_review()")
    yield_at = lifespan.index("yield")
    assert review_at < yield_at
    assert review_at < lifespan.index("asyncio.create_task")
