"""An outside review of the shipped tree reported two holes. Both are reproduced
here with a real test so a regression is loud:

1. POST /auth/refresh accepted a MOBILE refresh token and minted a web session,
   bypassing device binding, the device session check and the mobile surface's
   field rules.
2. SUPPORTED_SCHEMA_VERSION lagged the newest migration, so /health/ready and the
   backup restore gate compared against a schema that no longer exists.
"""

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import User
from pharmaos_api.security.jwt import create_token
from pharmaos_api.services import auth_service
from pharmaos_api.services.backup_service import SUPPORTED_SCHEMA_VERSION

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"


@pytest.fixture
async def actor(db_session: AsyncSession, seeded_user: dict) -> User:
    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


async def test_web_refresh_refuses_a_mobile_refresh_token(
    db_session: AsyncSession, actor: User
) -> None:
    """The hole: a token minted for the mobile app opened a full web session."""
    mobile_refresh = create_token(
        user_id=actor.id,
        token_version=actor.token_version,
        token_type="refresh",
        role_code=None,
        audience="pharmaos-mobile",
    )
    with pytest.raises(ApiError) as raised:
        await auth_service.refresh_tokens(db_session, mobile_refresh)
    assert raised.value.code == ErrorCode.UNAUTHORIZED


async def test_web_refresh_refuses_a_revoked_devices_mobile_refresh_token(
    db_session: AsyncSession, actor: User
) -> None:
    """The scenario that matters: the phone is revoked, its mobile_token_version
    moved, and the stolen refresh token is put in the web refresh cookie. The
    token still carries a valid token_version for the USER, so only the audience
    guard stops it — a device state check on the web path would not."""
    revoked_device_token = create_token(
        user_id=actor.id,
        token_version=actor.token_version,
        token_type="refresh",
        role_code=None,
        audience="pharmaos-mobile",
        extra_claims={"dsid": "00000000-0000-0000-0000-000000000000", "mtv": 1},
    )
    with pytest.raises(ApiError) as raised:
        await auth_service.refresh_tokens(db_session, revoked_device_token)
    assert raised.value.code == ErrorCode.UNAUTHORIZED


async def test_web_refresh_still_rotates_a_web_refresh_token(
    db_session: AsyncSession, actor: User
) -> None:
    """The fix must not lock the web out of its own refresh path."""
    web_refresh = create_token(
        user_id=actor.id,
        token_version=actor.token_version,
        token_type="refresh",
        role_code=None,
    )
    user, access, refresh = await auth_service.refresh_tokens(db_session, web_refresh)
    assert user.id == actor.id
    assert access and refresh and access != web_refresh


async def test_a_mobile_access_token_cannot_authorize_a_web_route(
    db_session: AsyncSession, actor: User
) -> None:
    """The reverse direction was already closed; this pins it so it stays closed."""
    from pharmaos_api.deps import get_current_user
    from pharmaos_api.errors import ApiError as _ApiError

    class _Request:
        headers = {
            "Authorization": "Bearer "
            + create_token(
                user_id=actor.id,
                token_version=actor.token_version,
                token_type="access",
                role_code=None,
                audience="pharmaos-mobile",
            )
        }
        cookies: dict[str, str] = {}
        state = type("S", (), {})()
        scope: dict[str, object] = {}

    with pytest.raises(_ApiError) as raised:
        await get_current_user(_Request(), db_session)  # type: ignore[arg-type]
    assert raised.value.code == ErrorCode.UNAUTHORIZED


def test_supported_schema_version_is_the_newest_migration() -> None:
    """The constant is what /health/ready and the restore gate compare against, so
    it must name the newest migration on disk, not the one from the day it was set."""
    versions = sorted(p.name.split("_")[0] for p in MIGRATIONS_DIR.glob("*.sql"))
    assert versions, "no migrations found"
    newest = versions[-1]
    assert newest == SUPPORTED_SCHEMA_VERSION
