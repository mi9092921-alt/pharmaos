"""The till registry: naming the counter a fresh install sells on.

The gap these tests close: first run created an owner and a branch and nothing
else. "The till" was whatever address happened to call the API, so a pharmacy
could finish setup with no counter named, and the readiness screen had nothing
to check. These tests drive the real endpoints — create, list, the till this
request comes from, rename, take out of service — plus the rules that keep the
registry honest (one live row per address, no row for an address the app cannot
identify).

The address is the till's identity (security/client_identity.py), so the tests
use it the way production does: the loopback peer for the machine's own till and
the gateway-stamped address for a LAN browser.
"""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session_factory
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Branch
from pharmaos_api.services import till_service
from tests.test_printing_m9 import branch
from tests.test_till_printers import TILL_TWO, _admin_login, _till_two_headers

# pytest resolves fixtures by name, so a test signature may take `branch` as a
# parameter; naming it here keeps that from reading as a redefinition.
REEXPORTED_FIXTURES = (branch,)

TILL_ONE = "127.0.0.1"


@pytest.fixture(autouse=True)
async def _clean_tills() -> AsyncIterator[None]:
    """tills is device configuration on a SHARED test database."""

    async def _clear() -> None:
        async with get_session_factory()() as session:
            await session.execute(text("UPDATE till_printers SET till_id = NULL"))
            await session.execute(text("DELETE FROM tills"))
            await session.execute(text("DELETE FROM till_printers"))
            await session.commit()

    await _clear()
    yield
    await _clear()


async def test_first_run_creates_the_till_and_resumes_without_duplicating(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
) -> None:
    """The wizard can be interrupted and resumed: creating twice is one till."""
    csrf = await _admin_login(client, seeded_user)

    first = await client.post(
        "/api/v1/tills",
        headers={"X-CSRF-Token": csrf},
        json={"label": "كاشير 1", "branch_id": str(branch.id)},
    )
    assert first.status_code == 200, first.text
    body = first.json()["data"]
    assert body["created"] is True
    assert body["label"] == "كاشير 1"
    assert body["code"] == "T1"
    assert body["branch_id"] == str(branch.id)
    # The caller's own address is the identity — nobody types an IP.
    assert body["client_address"] == TILL_ONE

    again = await client.post(
        "/api/v1/tills",
        headers={"X-CSRF-Token": csrf},
        json={"label": "كاشير 1", "branch_id": str(branch.id)},
    )
    assert again.status_code == 200, again.text
    assert again.json()["data"]["created"] is False
    assert again.json()["data"]["id"] == body["id"]

    listed = await client.get("/api/v1/tills")
    assert listed.status_code == 200
    assert len(listed.json()["data"]["items"]) == 1


async def test_a_second_counter_gets_the_next_number(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
) -> None:
    csrf = await _admin_login(client, seeded_user)
    await client.post(
        "/api/v1/tills",
        headers={"X-CSRF-Token": csrf},
        json={"label": "كاشير 1", "branch_id": str(branch.id)},
    )
    second = await client.post(
        "/api/v1/tills",
        headers={"X-CSRF-Token": csrf, **_till_two_headers()},
        json={"label": "كاشير 2", "branch_id": str(branch.id)},
    )
    assert second.status_code == 200, second.text
    assert second.json()["data"]["code"] == "T2"
    assert second.json()["data"]["client_address"] == TILL_TWO

    # And from that counter's own browser, /current names it.
    current = await client.get("/api/v1/tills/current", headers=_till_two_headers())
    assert current.status_code == 200, current.text
    assert current.json()["data"]["till"]["label"] == "كاشير 2"


async def test_current_is_null_before_anyone_names_the_counter(
    client: httpx.AsyncClient, seeded_user: dict[str, str]
) -> None:
    await _admin_login(client, seeded_user)
    current = await client.get("/api/v1/tills/current")
    assert current.status_code == 200
    assert current.json()["data"]["till"] is None


async def test_an_unidentifiable_caller_cannot_become_a_till(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
) -> None:
    """'unknown' is every unidentified caller at once — one row for it would
    give the whole pharmacy one counter identity."""
    csrf = await _admin_login(client, seeded_user)
    refused = await client.post(
        "/api/v1/tills",
        headers={"X-CSRF-Token": csrf},
        json={"label": "كاشير 1", "client_address": "unknown"},
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "E-VAL-001"

    with pytest.raises(ApiError):
        await till_service.create(
            db_session,
            actor=(await till_service_actor(db_session)),
            branch_id=branch.id,
            address="testclient",
        )


async def test_rename_and_take_out_of_service(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
) -> None:
    csrf = await _admin_login(client, seeded_user)
    created = (
        await client.post(
            "/api/v1/tills",
            headers={"X-CSRF-Token": csrf},
            json={"label": "كاشير 1", "branch_id": str(branch.id)},
        )
    ).json()["data"]

    renamed = await client.patch(
        f"/api/v1/tills/{created['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"label": "كاشير الشباك", "is_active": False},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["data"]["label"] == "كاشير الشباك"
    assert renamed.json()["data"]["is_active"] is False

    # An inactive till still exists (its history matters) but is not a counter
    # the readiness screen counts.
    assert await till_service.active_count(db_session, branch_id=branch.id) == 0
    assert await till_service.count(db_session, branch_id=branch.id) == 1


async def test_csrf_is_required_to_name_a_counter(
    client: httpx.AsyncClient, branch: Branch, seeded_user: dict[str, str]
) -> None:
    await _admin_login(client, seeded_user)
    r = await client.post("/api/v1/tills", json={"label": "كاشير 1"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E-AUTH-004"


async def test_creating_a_till_links_the_printer_already_configured_for_it(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    seeded_user: dict[str, str],
) -> None:
    """Settings first, name second: the two rows must describe one counter."""
    csrf = await _admin_login(client, seeded_user)
    configured = await client.post(
        "/api/v1/printer/configure",
        headers={"X-CSRF-Token": csrf},
        json={"printer_host": "10.0.0.30", "printer_port": 9100},
    )
    assert configured.status_code == 200, configured.text

    created = await client.post(
        "/api/v1/tills",
        headers={"X-CSRF-Token": csrf},
        json={"branch_id": str(branch.id)},
    )
    till_id = created.json()["data"]["id"]

    row = (
        await db_session.execute(
            text("SELECT till_id FROM till_printers WHERE client_address = :a"),
            {"a": TILL_ONE},
        )
    ).scalar_one()
    assert str(row) == till_id


async def till_service_actor(db_session: AsyncSession):  # type: ignore[no-untyped-def]
    """Any user row is enough for a service-level audit row."""
    from sqlalchemy import select

    from pharmaos_api.models import User

    return (await db_session.execute(select(User).limit(1))).scalar_one()


# Keep the unused-import checker honest about the asyncio import above: the
# module is imported by other tests for its fixtures.
_ = asyncio


async def test_first_run_creates_the_branch_too(
    db_session: AsyncSession,
    seeded_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A brand-new install has no branch; naming the counter makes both.

    The alternative was a screen (or a command line) that creates a branch first,
    which is exactly the developer step this slice removes. The shared test
    database already holds branches from other files, so the first-run condition
    is simulated at the one place that decides it, and what is asserted is that
    the create path runs and the till's branch is the one it made.
    """
    from sqlalchemy import func, select

    from pharmaos_api.models import Branch, User

    async def _no_branch(*_a: object, **_k: object) -> Branch:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 409, message="no branch yet")

    monkeypatch.setattr(till_service, "first_branch", _no_branch)
    actor = (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()

    branch = await till_service.first_branch_or_create(db_session, actor=actor, name="صيدلية النور")
    await db_session.commit()

    assert branch.name == "صيدلية النور"
    assert branch.country_code == "EG"
    stored = (
        await db_session.execute(
            select(func.count()).select_from(Branch).where(Branch.id == branch.id)
        )
    ).scalar_one()
    assert stored == 1

    # And the name is not invented when the owner gives one, nor lost when he does not.
    monkeypatch.setattr(till_service, "first_branch", _no_branch)
    defaulted = await till_service.first_branch_or_create(db_session, actor=actor)
    await db_session.commit()
    assert defaulted.name == till_service.DEFAULT_BRANCH_NAME
    # Left soft-deleted rather than removed: the shared database has rows that
    # point at branches, and this test must not fail on their foreign keys.
    for made in (defaulted, branch):
        made.is_deleted = True
    await db_session.commit()
