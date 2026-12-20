"""G9-Mobile / G10: no financial key reaches a role that lacks `reports.financial`.

The gate is not "the app hides it": every mobile route and every dashboard card
is checked on the wire, per role, so a field that leaks shows up here rather than
on a pharmacist's screen. Two roles are probed because the check needs both
sides: `pharmacist` holds `mobile.access` without `reports.financial`, and
`branch_manager` holds both. If the manager's answer carried no financial key
either, the pharmacist's empty answer would prove nothing.

The observed shape per (role, route) is written to `tests/snapshots/
mobile_redaction.json`; when that file exists the test compares against it, so a
new field appearing on a route shows up as a diff instead of passing silently.
"""

import base64
import hashlib
import json
import pathlib
import re
import uuid

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.security.passwords import hash_password
from pharmaos_api.services import mobile_limits

SNAPSHOT = pathlib.Path(__file__).parent / "snapshots" / "mobile_redaction.json"
FINANCIAL = re.compile(
    r"(price|cost|amount|total|margin|valuation|revenue|profit|financial|egp)", re.I
)

ROUTES = [
    "/api/v1/mobile/dashboard",
    "/api/v1/mobile/overview",
    "/api/v1/mobile/alerts",
    "/api/v1/mobile/alerts/summary",
    "/api/v1/mobile/expiry",
    "/api/v1/mobile/inventory",
    "/api/v1/mobile/shortages",
    "/api/v1/mobile/notifications",
    "/api/v1/mobile/notifications/unread-count",
]


@pytest.fixture(autouse=True)
def _clean_limits() -> None:
    mobile_limits.limiter.clear()


def _signals(payload: object, path: str = "") -> list[str]:
    """Every place a financial figure could sit: a key that names one, or a card
    whose declared identity names one."""
    found: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            here = f"{path}.{key}" if path else key
            if FINANCIAL.search(key):
                found.append(here)
            if (
                key in ("key", "field", "card")
                and isinstance(value, str)
                and FINANCIAL.search(value)
            ):
                found.append(f"{here}={value}")
            found.extend(_signals(value, here))
    elif isinstance(payload, list):
        for item in payload:
            found.extend(_signals(item, f"{path}[]"))
    return sorted(set(found))


class Device:
    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.spki = self.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        self.thumbprint = hashlib.sha256(self.spki).hexdigest()
        self.id: uuid.UUID | None = None

    def sign(self, message: str) -> str:
        return (
            base64.urlsafe_b64encode(self.key.sign(message.encode(), ec.ECDSA(hashes.SHA256())))
            .decode()
            .rstrip("=")
        )


async def _role_user(db_session: AsyncSession, role_code: str) -> dict[str, str]:
    role_id = (
        await db_session.execute(
            text("SELECT id FROM roles WHERE code = :c AND NOT is_deleted"), {"c": role_code}
        )
    ).scalar_one()
    username, password = f"snap_{role_code}_{uuid.uuid4().hex[:6]}", "Sn4pshot!aa"
    user_id = (
        await db_session.execute(
            text(
                "INSERT INTO users (username, full_name, password_hash, role_id) "
                "VALUES (:u, :f, :p, :r) RETURNING id"
            ),
            {
                "u": username,
                "f": f"snapshot {role_code}",
                "p": hash_password(password),
                "r": role_id,
            },
        )
    ).scalar_one()
    await db_session.commit()
    return {"username": username, "password": password, "id": str(user_id)}


async def _mobile_token(
    client: httpx.AsyncClient, db_session: AsyncSession, user: dict[str, str]
) -> str:
    device = Device()
    device.id = (
        await db_session.execute(
            text(
                "INSERT INTO mobile_devices (public_key, key_thumbprint, state, platform) "
                "VALUES (:k, :t, 'approved', 'android') RETURNING id"
            ).bindparams(k=device.spki, t=device.thumbprint)
        )
    ).scalar_one()
    await db_session.commit()
    nonce = (
        await client.post(
            "/api/v1/auth/mobile/nonce",
            json={
                "purpose": "login",
                "key_thumbprint": device.thumbprint,
                "context_id": str(device.id),
            },
        )
    ).json()["data"]["nonce"]
    login = await client.post(
        "/api/v1/auth/mobile/login",
        json={
            "username": user["username"],
            "password": user["password"],
            "device_id": str(device.id),
            "nonce": nonce,
            "signature": device.sign(nonce),
            "app_version": "0.1.0",
        },
    )
    assert login.status_code == 200, login.text
    return str(login.json()["data"]["access_token"])


async def _probe(
    client: httpx.AsyncClient, token: str, branch_id: uuid.UUID
) -> dict[str, dict[str, object]]:
    headers = {"Authorization": f"Bearer {token}"}
    seen: dict[str, dict[str, object]] = {}
    for route in ROUTES:
        r = await client.get(route, params={"branch_id": str(branch_id)}, headers=headers)
        if r.status_code == 200:
            body = r.json().get("data")
            seen[route] = {"status": 200, "signals": _signals(body)}
        else:
            seen[route] = {"status": r.status_code, "signals": []}
    return seen


@pytest.fixture
async def branch_id(db_session: AsyncSession) -> uuid.UUID:
    bid = (
        await db_session.execute(text("SELECT id FROM branches WHERE NOT is_deleted LIMIT 1"))
    ).scalar_one_or_none()
    if bid is None:
        # Seed the branch this file needs instead of reading whichever one an
        # earlier module left behind: on a freshly migrated QA database the
        # snapshot had nothing to probe and the file errored on a bare SELECT.
        bid = (
            await db_session.execute(
                text(
                    "INSERT INTO branches (name, country_code, currency_code) "
                    "VALUES ('Redaction snapshot QA branch', 'EG', 'EGP') RETURNING id"
                )
            )
        ).scalar_one()
        await db_session.commit()
    # One STOCKED medication in this branch before any route is probed: the snapshot
    # pins `items[].valuation` on /mobile/inventory for the manager, and an empty
    # inventory (a freshly migrated QA database) would make that pin vacuous instead
    # of failing — the gate must not depend on rows an earlier run happened to leave.
    med_id = (
        await db_session.execute(
            text(
                # Idempotent: this fixture runs once per test in one shared QA
                # database, and uq_medications_name_key makes a second identical
                # insert a duplicate. Reuse the row instead of failing the gate.
                "INSERT INTO medications (trade_name, trade_name_ar, is_medicine) "
                "VALUES ('snapshot stocked item', 'صنف لقطة', true) "
                "ON CONFLICT (name_key) WHERE is_deleted = false "
                "DO UPDATE SET trade_name = EXCLUDED.trade_name RETURNING id"
            )
        )
    ).scalar_one()
    await db_session.execute(
        text(
            "INSERT INTO branch_inventory (branch_id, medication_id, cached_quantity) "
            "VALUES (:b, :m, 5) "
            "ON CONFLICT (branch_id, medication_id) DO UPDATE SET cached_quantity = 5"
        ).bindparams(b=bid, m=med_id)
    )
    await db_session.commit()
    return bid  # type: ignore[no-any-return]


async def test_a_pharmacist_never_sees_a_financial_key(
    client: httpx.AsyncClient, db_session: AsyncSession, branch_id: uuid.UUID
) -> None:
    user = await _role_user(db_session, "pharmacist")
    token = await _mobile_token(client, db_session, user)
    seen = await _probe(client, token, branch_id)

    leaks = {route: entry["signals"] for route, entry in seen.items() if entry["signals"]}
    assert leaks == {}, f"financial keys reached a role without reports.financial: {leaks}"
    # the dashboard is the one place a card would hide: it must answer at all
    assert seen["/api/v1/mobile/dashboard"]["status"] == 200


async def test_a_manager_does_see_them_so_the_check_has_teeth(
    client: httpx.AsyncClient, db_session: AsyncSession, branch_id: uuid.UUID
) -> None:
    user = await _role_user(db_session, "branch_manager")
    token = await _mobile_token(client, db_session, user)
    seen = await _probe(client, token, branch_id)
    assert any(entry["signals"] for entry in seen.values()), (
        "no route carried a financial key even for a role that holds reports.financial — "
        "the pharmacist assertion above would be vacuous"
    )


async def test_the_shape_of_each_route_per_role_is_pinned(
    client: httpx.AsyncClient, db_session: AsyncSession, branch_id: uuid.UUID
) -> None:
    observed: dict[str, dict[str, object]] = {}
    for role_code in ("pharmacist", "branch_manager"):
        user = await _role_user(db_session, role_code)
        token = await _mobile_token(client, db_session, user)
        observed[role_code] = await _probe(client, token, branch_id)

    if not SNAPSHOT.exists():
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(json.dumps(observed, indent=2, sort_keys=True) + "\n")
        pytest.fail(f"snapshot written to {SNAPSHOT} — review it, then commit it as the guard")

    expected = json.loads(SNAPSHOT.read_text())
    assert observed == expected, (
        "the mobile surface changed shape for a role; review the diff and update "
        f"{SNAPSHOT.name} only if the new shape is intended"
    )
