"""Test fixtures.

QA SAFETY GUARD (first code in this file — before pytest/app imports):
  - TEST_DATABASE_URL is REQUIRED (no default). A missing value aborts the
    whole session before any connection is opened.
  - The URL must point at 127.0.0.1/localhost, port 55444, and a database
    whose name contains "_qa_". Anything else aborts the session.
  This guarantees pytest can never run against a live or shared database.

DB-backed tests run against a real PostgreSQL 17 with the project migrations
applied (TEST_DATABASE_URL). Unit tests (passwords/JWT/CSRF) need no DB.
Keys use the non-production dev-store fallback in a temp directory.
"""

import os
from urllib.parse import urlparse

_QA_EXPECTED_PORT = 55444
_QA_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


def _qa_guard_test_db() -> str:
    raw = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not raw:
        raise SystemExit(
            "REFUSING TO RUN PYTEST: TEST_DATABASE_URL is missing or blank "
            "(no default — set it to the isolated QA database)."
        )
    try:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").strip()
        port = parsed.port
        db = (parsed.path or "").lstrip("/").strip()
    except ValueError as exc:
        raise SystemExit(
            f"REFUSING TO RUN PYTEST: TEST_DATABASE_URL is not a valid URL ({exc})."
        ) from None
    if host not in _QA_ALLOWED_HOSTS:
        raise SystemExit(
            f"REFUSING TO RUN PYTEST: TEST_DATABASE_URL host must be one of "
            f"{sorted(_QA_ALLOWED_HOSTS)} (got {host!r})."
        )
    if port != _QA_EXPECTED_PORT:
        raise SystemExit(
            f"REFUSING TO RUN PYTEST: TEST_DATABASE_URL port must be {_QA_EXPECTED_PORT} "
            f"(got {port!r})."
        )
    if "_qa_" not in db:
        raise SystemExit(
            f"REFUSING TO RUN PYTEST: TEST_DATABASE_URL database must contain '_qa_' "
            f"(got {db!r})."
        )
    return raw


_TEST_DB = _qa_guard_test_db()
os.environ["DATABASE_URL"] = _TEST_DB

import uuid  # noqa: E402
from collections.abc import AsyncIterator, Iterator  # noqa: E402

import pytest  # noqa: E402

# Test environment MUST be set before importing app modules (settings cache).
os.environ.setdefault("PHARMAOS_ENV", "test")
# The account-lockout tests need >5 login calls in one minute; the transport
# rate limit (5/min/IP) is exercised by its own dedicated test instead.
os.environ.setdefault("LOGIN_RATE_LIMIT_PER_MINUTE", "1000")


@pytest.fixture(scope="session", autouse=True)
def _isolated_keystore(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Point the dev-store fallback at ONE temp dir for the whole session and force
    the fallback (no OS keyring in CI). Session scope keeps the encryption key
    STABLE across tests — mirroring the real OS keystore, where a value encrypted
    by one operation is decryptable by another (a per-test key would not be)."""
    from pathlib import Path

    from pharmaos_api.security import keystore

    def _no_backend(*_a: object, **_k: object) -> None:
        raise keystore.KeyringError("no backend")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(keystore, "_DEV_STORE_DIR", Path(tmp_path_factory.mktemp("devkeys")))
        mp.setattr(keystore.keyring, "get_password", _no_backend)
        mp.setattr(keystore.keyring, "set_password", _no_backend)
        mp.setattr(keystore.keyring, "delete_password", _no_backend)
        if hasattr(keystore.keyring, "get_credential"):
            mp.setattr(keystore.keyring, "get_credential", _no_backend)
        yield


@pytest.fixture(autouse=True)
def _reset_licence_high_water() -> None:
    """The durable licence high-water mark lives in the data dir and NEVER
    lowers (that is what stops a restore from un-expiring a licence), so one
    test's future-dated licence would leave the next test looking at a rollback
    and reporting tamper. Each test starts from a fresh device instead."""
    from pharmaos_api.config import default_data_dir
    from pharmaos_api.licensing import highwater

    highwater.path(default_data_dir() / "pgdata").unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def _reset_mobile_rate_limits() -> None:
    """Every test starts with empty mobile rate-limit windows.

    The limits are real per-IP windows (20 nonces/minute, ...) held in one process
    for the whole session, so a suite that runs many mobile flows in one process
    accumulates hits across files and starts answering 429 to a test that has done
    nothing wrong. Resetting per test keeps the limits honest (the dedicated limit
    tests still fill their own windows) and keeps the suite order-independent.
    """
    from pharmaos_api.services import mobile_limits

    mobile_limits.limiter.clear()


@pytest.fixture
async def db_session() -> AsyncIterator[object]:
    from pharmaos_api.db import get_session_factory

    async with get_session_factory()() as session:
        yield session


@pytest.fixture
async def seeded_user(db_session) -> dict[str, str]:  # type: ignore[no-untyped-def]
    """A fresh active user with a known password and the super_admin role."""
    from sqlalchemy import select

    from pharmaos_api.cli import SUPER_ADMIN_ROLE_CODE, SUPER_ADMIN_ROLE_NAME_AR
    from pharmaos_api.models import Role, User
    from pharmaos_api.security.passwords import hash_password

    role = (
        await db_session.execute(select(Role).where(Role.code == SUPER_ADMIN_ROLE_CODE))
    ).scalar_one_or_none()
    if role is None:
        role = Role(code=SUPER_ADMIN_ROLE_CODE, name_ar=SUPER_ADMIN_ROLE_NAME_AR, is_system=True)
        db_session.add(role)
        await db_session.flush()

    username = f"admin_{uuid.uuid4().hex[:10]}"
    password = "Sup3r@dmin!"
    user = User(
        username=username,
        full_name="مدير الاختبار",
        password_hash=hash_password(password),
        role_id=role.id,
    )
    db_session.add(user)
    await db_session.commit()
    return {"username": username, "password": password, "id": str(user.id)}


@pytest.fixture(autouse=True)
def _active_license(monkeypatch: pytest.MonkeyPatch) -> None:
    """Existing test suite assumes active license; gate tests override this."""
    from pharmaos_api.licensing import runtime

    monkeypatch.setattr(
        runtime,
        "get_state",
        lambda: runtime.LicenseRuntimeState(
            status=runtime.STATUS_ACTIVE,
            hwid="PHAR-TEST-0000-0000-0000",
        ),
    )


@pytest.fixture
async def client() -> AsyncIterator[object]:
    import httpx

    from pharmaos_api.main import create_app

    app = create_app(license_scheduler=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


# ---------------------------------------------------------------------------
# F-001 branch isolation — test-suite compatibility shim.
#
# The production rule is: super_admin is global, every other user needs an explicit
# `user_branches` row. The pre-F-001 suite creates users and branches directly in the
# DB without memberships. These QA-database-only triggers grant every user
# membership of every live branch (the pre-F-001 behaviour), so the legacy tests keep
# testing what they test. tests/test_branch_isolation.py uses the `strict_branches`
# fixture, which DISABLES the triggers to exercise the real rule. They are created
# only in the `_qa_` test database (guarded at the top of this file).
# ---------------------------------------------------------------------------
_QA_SHIM_SQL = """
CREATE OR REPLACE FUNCTION qa_grant_user_branches() RETURNS trigger AS $f$
BEGIN
    IF TG_TABLE_NAME = 'users' THEN
        INSERT INTO user_branches (user_id, branch_id)
        SELECT NEW.id, b.id FROM branches b WHERE NOT b.is_deleted
        ON CONFLICT (user_id, branch_id) DO NOTHING;
    ELSIF TG_TABLE_NAME = 'customers' THEN
        INSERT INTO customer_branches (customer_id, branch_id)
        SELECT NEW.id, b.id FROM branches b WHERE NOT b.is_deleted AND b.is_active
        ON CONFLICT (customer_id, branch_id) DO NOTHING;
    ELSE
        INSERT INTO user_branches (user_id, branch_id)
        SELECT u.id, NEW.id FROM users u WHERE NOT u.is_deleted
        ON CONFLICT (user_id, branch_id) DO NOTHING;
    END IF;
    RETURN NEW;
END $f$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_qa_users_grant ON users;
CREATE TRIGGER trg_qa_users_grant AFTER INSERT ON users
    FOR EACH ROW EXECUTE FUNCTION qa_grant_user_branches();
DROP TRIGGER IF EXISTS trg_qa_branches_grant ON branches;
CREATE TRIGGER trg_qa_branches_grant AFTER INSERT ON branches
    FOR EACH ROW EXECUTE FUNCTION qa_grant_user_branches();
DROP TRIGGER IF EXISTS trg_qa_customers_grant ON customers;
CREATE TRIGGER trg_qa_customers_grant AFTER INSERT ON customers
    FOR EACH ROW EXECUTE FUNCTION qa_grant_user_branches();
"""


def _run_sql(sql: str) -> None:
    import asyncio

    import asyncpg

    async def _go() -> None:
        conn = await asyncpg.connect(_TEST_DB)
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(_go())


@pytest.fixture(scope="session", autouse=True)
def _qa_branch_membership_shim() -> None:
    _run_sql(_QA_SHIM_SQL)


@pytest.fixture
def strict_branches() -> Iterator[None]:
    """Disable the compatibility shim: memberships are exactly what a test inserts."""
    _run_sql(
        "ALTER TABLE users DISABLE TRIGGER trg_qa_users_grant;"
        "ALTER TABLE branches DISABLE TRIGGER trg_qa_branches_grant;"
        "ALTER TABLE customers DISABLE TRIGGER trg_qa_customers_grant;"
    )
    try:
        yield
    finally:
        _run_sql(
            "ALTER TABLE users ENABLE TRIGGER trg_qa_users_grant;"
            "ALTER TABLE branches ENABLE TRIGGER trg_qa_branches_grant;"
            "ALTER TABLE customers ENABLE TRIGGER trg_qa_customers_grant;"
        )
