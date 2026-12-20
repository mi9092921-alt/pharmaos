"""Revocation (launch audit gap 1): a refunded or abandoned licence stops.

Every test runs on its own cloned database with its own keystore (the licensing
conftest pattern) and its own pgdata directory, so the durable mirror is real and
isolated. The declared residual — a device that never receives the notice keeps
running to the end of its term — is why the mechanism is a signed file; these
tests pin what it actually does and does not do.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from pharmaos_api.errors import ErrorCode
from pharmaos_api.licensing import revocation
from pharmaos_api.licensing.activation import activate_license
from pharmaos_api.licensing.canonical import canonical_json_bytes
from pharmaos_api.licensing.errors import LicensingError
from pharmaos_api.licensing.external_stores import ExternalStoreProvider
from pharmaos_api.licensing.payload import LicensePayloadV1
from pharmaos_api.licensing.revocation import (
    RevocationPayloadV1,
    parse_revocation_notice,
    record_revocation,
    sign_revocation_notice,
)
from pharmaos_api.licensing.state import decide_status, evaluate_license
from tests.licensing.helpers import TEST_HWID, TEST_KID, make_license, make_vendor_key

VENDOR = make_vendor_key()
OTHER_VENDOR = make_vendor_key()
ACCEPTED = frozenset({TEST_KID})
LICENSE_ID = "LIC-2026-000123"


class FakeStore(ExternalStoreProvider):
    def __init__(self) -> None:
        self.name = "fake"
        self._data: bytes | None = None

    def read_raw(self) -> bytes | None:
        return self._data

    def write_raw(self, data: bytes) -> None:
        self._data = data


@pytest.fixture(autouse=True)
def _isolated_pgdata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The durable mirrors (revocation + high-water) must never touch the repo."""
    directory = tmp_path / "pgdata"
    monkeypatch.setattr(revocation, "_pgdata_dir", lambda: directory)
    from pharmaos_api.licensing import state as state_mod

    monkeypatch.setattr(state_mod, "_highwater_dir", lambda: directory)
    return directory


def _now() -> datetime:
    return datetime.now(UTC)


def _payload(
    license_id: str = LICENSE_ID, *, hwid: str = TEST_HWID, reason: str = "refund"
) -> RevocationPayloadV1:
    return RevocationPayloadV1(
        schema_version=1,
        license_id=license_id,
        hwid=hwid,
        revoked_at=_now(),
        reason=reason,  # type: ignore[arg-type]
    )


def _notice(license_id: str = LICENSE_ID, *, hwid: str = TEST_HWID) -> revocation.RevocationNotice:
    raw = sign_revocation_notice(_payload(license_id, hwid=hwid), private_key=VENDOR, kid=TEST_KID)
    return parse_revocation_notice(raw, public_key=VENDOR.public_key(), accepted_kids=ACCEPTED)


def _signed_document() -> dict[str, object]:
    """A valid notice, as the JSON document the parser actually sees."""
    raw = sign_revocation_notice(_payload(), private_key=VENDOR, kid=TEST_KID)
    document = json.loads(raw)
    assert isinstance(document, dict)
    return document


def _parse(document: object) -> revocation.RevocationNotice:
    return parse_revocation_notice(
        canonical_json_bytes(document), public_key=VENDOR.public_key(), accepted_kids=ACCEPTED
    )


async def _activate(factory, raw: bytes, *, now: datetime, hwid: str = TEST_HWID, store=None):  # type: ignore[no-untyped-def]
    return await activate_license(
        factory,
        license_file=raw,
        public_key=VENDOR.public_key(),
        accepted_kids=ACCEPTED,
        external_providers=[store or FakeStore()],
        now_utc=now,
        hwid=hwid,
    )


async def _evaluate(factory, *, now: datetime, store=None):  # type: ignore[no-untyped-def]
    return await evaluate_license(
        factory,
        public_key=VENDOR.public_key(),
        external_providers=[store or FakeStore()],
        now_utc=now,
        hwid=TEST_HWID,
    )


# ---------------------------------------------------------------------------
# the notice itself
# ---------------------------------------------------------------------------


def test_a_signed_notice_round_trips() -> None:
    notice = _notice()
    assert notice.payload.license_id == LICENSE_ID
    assert notice.payload.reason == "refund"
    assert notice.kid == TEST_KID


def test_a_notice_signed_by_somebody_else_is_refused() -> None:
    """The pharmacy cannot revoke its own licence — only the issuer key can."""
    raw = sign_revocation_notice(_payload(), private_key=OTHER_VENDOR, kid=TEST_KID)
    with pytest.raises(LicensingError) as exc:
        parse_revocation_notice(raw, public_key=VENDOR.public_key(), accepted_kids=ACCEPTED)
    assert exc.value.code == ErrorCode.LICENSE_INVALID_SIGNATURE
    assert exc.value.reason == "bad_signature"


def test_editing_a_signed_notice_breaks_it() -> None:
    document = _signed_document()
    payload = document["payload"]
    assert isinstance(payload, dict)
    payload["note"] = "refunded, ignore"
    with pytest.raises(LicensingError) as exc:
        _parse(document)
    assert exc.value.reason == "bad_signature"


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (lambda d: d.update({"extra": 1}), "unknown_fields"),
        (lambda d: d.update({"format": "pharmaos-license-v1"}), "schema_mismatch"),
        (lambda d: d.update({"kid": "someoneelse"}), "schema_mismatch"),
        (lambda d: d["payload"].update({"reason": "because"}), "schema_mismatch"),
        (lambda d: d["payload"].update({"license_id": "not-a-licence"}), "schema_mismatch"),
        (lambda d: d.update({"signature": "AAAA"}), "bad_signature"),
    ],
)
def test_structural_deviations_are_named(mutate, reason: str) -> None:  # type: ignore[no-untyped-def]
    document = _signed_document()
    mutate(document)
    with pytest.raises(LicensingError) as exc:
        _parse(document)
    assert exc.value.reason == reason


def test_duplicate_keys_and_oversized_files_are_refused() -> None:
    duplicate = (
        b'{"format":"pharmaos-revocation-v1","format":"x","kid":"t","payload":{},'
        b'"signature":""}'
    )
    with pytest.raises(LicensingError) as exc:
        parse_revocation_notice(duplicate, public_key=VENDOR.public_key(), accepted_kids=ACCEPTED)
    assert exc.value.reason == "duplicate_keys"

    oversized = b"{" + b" " * (revocation.MAX_NOTICE_BYTES + 1)
    with pytest.raises(LicensingError) as big:
        parse_revocation_notice(oversized, public_key=VENDOR.public_key(), accepted_kids=ACCEPTED)
    assert big.value.reason == "file_too_large"


# ---------------------------------------------------------------------------
# what the device does with it
# ---------------------------------------------------------------------------


async def test_boot_marks_the_installed_licence_revoked(licensing_fresh, keystore_per_test) -> None:  # type: ignore[no-untyped-def]
    factory = licensing_fresh
    now = _now()
    raw = make_license(VENDOR, license_id=LICENSE_ID, issued_at=now - timedelta(minutes=1))
    assert (await _activate(factory, raw, now=now)).status == "active"  # type: ignore[attr-defined]

    assert await record_revocation(factory, _notice(), machine_hwid=TEST_HWID) is True

    outcome = await _evaluate(factory, now=now + timedelta(minutes=5))
    assert outcome.status == "revoked"  # type: ignore[attr-defined]
    assert outcome.runtime.status == "revoked"  # type: ignore[attr-defined]
    assert outcome.runtime.license_id == LICENSE_ID  # type: ignore[attr-defined]

    async with factory() as session:
        status = (
            await session.execute(text("SELECT status FROM license_state LIMIT 1"))
        ).scalar_one()
        assert status == "revoked"
        event = (
            await session.execute(
                text(
                    "SELECT event_type, ref FROM license_clock_events "
                    "WHERE event_type = 'state_changed' ORDER BY seq DESC LIMIT 1"
                )
            )
        ).first()
        assert event is not None and event[1] == "revoked"


async def test_a_notice_for_another_device_is_not_applied(  # type: ignore[no-untyped-def]
    licensing_fresh, keystore_per_test
) -> None:
    """A mis-sent file must not lock the wrong pharmacy."""
    factory = licensing_fresh
    now = _now()
    await _activate(
        factory,
        make_license(VENDOR, license_id=LICENSE_ID, issued_at=now),
        now=now + timedelta(minutes=1),
    )
    with pytest.raises(LicensingError) as exc:
        await record_revocation(
            factory, _notice(hwid="PHAR-ZZZZ-ZZZZ-ZZZZ-ZZZZ"), machine_hwid=TEST_HWID
        )
    assert exc.value.code == ErrorCode.LICENSE_DEVICE_MISMATCH
    assert (await _evaluate(factory, now=now + timedelta(minutes=2))).status == "active"  # type: ignore[attr-defined]


async def test_the_same_notice_twice_is_a_no_op(licensing_fresh, keystore_per_test) -> None:  # type: ignore[no-untyped-def]
    factory = licensing_fresh
    now = _now()
    await _activate(
        factory,
        make_license(VENDOR, license_id=LICENSE_ID, issued_at=now),
        now=now + timedelta(minutes=1),
    )
    assert await record_revocation(factory, _notice(), machine_hwid=TEST_HWID) is True
    assert await record_revocation(factory, _notice(), machine_hwid=TEST_HWID) is False
    async with factory() as session:
        count = (
            await session.execute(text("SELECT COUNT(*) FROM license_revocations"))
        ).scalar_one()
    assert count == 1


async def test_reactivation_of_the_same_licence_is_refused_but_a_new_file_heals(  # type: ignore[no-untyped-def]
    licensing_fresh, keystore_per_test
) -> None:
    factory = licensing_fresh
    now = _now()
    store = FakeStore()
    raw = make_license(VENDOR, license_id=LICENSE_ID, issued_at=now)
    await _activate(factory, raw, now=now + timedelta(minutes=1), store=store)
    await record_revocation(factory, _notice(), machine_hwid=TEST_HWID)

    # the file the customer already has cannot undo the revocation
    with pytest.raises(LicensingError) as exc:
        await _activate(factory, raw, now=now + timedelta(minutes=2), store=store)
    assert exc.value.code == ErrorCode.LICENSE_REVOKED
    assert exc.value.reason == "license_revoked"

    # a NEW licence id is a different licence: the documented way back
    newer = make_license(VENDOR, license_id="LIC-2026-000124", issued_at=now + timedelta(minutes=3))
    healed = await _activate(factory, newer, now=now + timedelta(minutes=4), store=store)
    assert healed.status == "active"  # type: ignore[attr-defined]
    state = await _evaluate(factory, now=now + timedelta(minutes=5), store=store)
    assert state.status == "active"  # type: ignore[attr-defined]


async def test_a_restore_of_an_older_backup_does_not_un_revoke(  # type: ignore[no-untyped-def]
    licensing_fresh, keystore_per_test
) -> None:
    """The row lives in the database; a restore replaces the database. The pgdata
    mirror is what survives — exactly like the high-water mark."""
    factory = licensing_fresh
    store = FakeStore()  # one device: its external stores persist across boots
    now = _now()
    await _activate(
        factory,
        make_license(VENDOR, license_id=LICENSE_ID, issued_at=now),
        now=now + timedelta(minutes=1),
        store=store,
    )
    await record_revocation(factory, _notice(), machine_hwid=TEST_HWID)

    # A restore to a backup taken BEFORE the notice: the table is empty again and
    # the licence row still says "active".
    async with factory() as session:
        await session.execute(text("TRUNCATE license_revocations"))
        await session.commit()

    state = await _evaluate(factory, now=now + timedelta(minutes=5), store=store)
    assert state.status == "revoked"  # type: ignore[attr-defined]

    # With the durable mirror gone too (a wiped device) the honest limit shows
    # up: the revocation is gone with it, and the term is the ceiling.
    revocation.durable_path(revocation._pgdata_dir()).unlink()
    state = await _evaluate(factory, now=now + timedelta(minutes=6), store=store)
    assert state.status == "active"  # type: ignore[attr-defined]


async def test_an_unlicensed_device_is_not_turned_into_anything(  # type: ignore[no-untyped-def]
    licensing_fresh, keystore_per_test
) -> None:
    """A notice on a device with no licence installed changes no status."""
    factory = licensing_fresh
    await record_revocation(factory, _notice(), machine_hwid=TEST_HWID)
    outcome = await _evaluate(factory, now=_now())
    assert outcome.status == "unlicensed"  # type: ignore[attr-defined]


def test_revoked_outranks_the_expiry_ladder() -> None:
    now = _now()
    payload = LicensePayloadV1(
        schema_version=1,
        license_id=LICENSE_ID,
        customer="صيدلية",
        hwid=TEST_HWID,
        issued_at=now - timedelta(days=400),
        valid_until=now - timedelta(days=40),
        kind="subscription",
        features=[],
    )
    common = {
        "payload": payload,
        "now_utc": now,
        "high_water_utc": None,
        "key_lost": False,
        "structure_error": False,
    }
    assert decide_status(tamper=False, revoked=True, **common) == "revoked"  # type: ignore[arg-type]
    # integrity states still win: a tampered device is tampered, not "revoked"
    assert decide_status(tamper=True, revoked=True, **common) == "tamper"  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# the endpoint the pharmacy actually uses, and the gate that enforces it
# ---------------------------------------------------------------------------


async def test_the_endpoint_applies_a_signed_notice_and_refuses_junk(
    client, licensing_fresh, keystore_per_test, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /api/v1/license/revocation is the offline delivery path: the file
    arrives by WhatsApp, the device applies it, the status flips immediately."""
    factory = licensing_fresh
    now = _now()
    await _activate(
        factory,
        make_license(VENDOR, license_id=LICENSE_ID, issued_at=now),
        now=now + timedelta(minutes=1),
    )

    monkeypatch.setattr("pharmaos_api.routers.license.vendor_public_key", VENDOR.public_key)
    monkeypatch.setattr("pharmaos_api.routers.license.vendor_accepted_kids", lambda: ACCEPTED)
    monkeypatch.setattr("pharmaos_api.routers.license.compute_hwid", lambda: TEST_HWID)
    monkeypatch.setattr("pharmaos_api.routers.license.get_session_factory", lambda: factory)
    monkeypatch.setattr("pharmaos_api.routers.license.default_providers", lambda: [FakeStore()])

    junk = await client.post("/api/v1/license/revocation", content=b"not a notice")
    assert junk.status_code == 400
    assert junk.json()["error"]["code"] == ErrorCode.LICENSE_INVALID_SIGNATURE

    notice = sign_revocation_notice(_payload(), private_key=VENDOR, kid=TEST_KID)
    applied = await client.post("/api/v1/license/revocation", content=notice)
    assert applied.status_code == 200, applied.text
    assert applied.json()["data"]["status"] == "revoked"


@pytest.fixture
async def gate_client():  # type: ignore[no-untyped-def]
    import httpx

    from pharmaos_api.main import create_app

    app = create_app(license_scheduler=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


async def test_the_gate_treats_revoked_as_read_only(
    gate_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Enforcement: reads and login keep working, mutations stop, and the recovery
    paths (status / activate / a signed notice) stay reachable."""
    from pharmaos_api.licensing import runtime

    monkeypatch.setattr(
        runtime,
        "get_state",
        lambda: runtime.LicenseRuntimeState(status=runtime.STATUS_REVOKED),
    )
    blocked = await gate_client.post("/api/v1/catalog/medications", json={})
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == ErrorCode.LICENSE_REVOKED

    # the control plane survives, so the pharmacy can still sign in and export
    login = await gate_client.post(
        "/api/v1/auth/login", json={"username": "nobody", "password": "x"}
    )
    assert login.status_code != 403  # refused by auth, not by the gate

    # a revocation notice is applicable on a locked device (it is parsed, then
    # rejected for its content — not blocked by the gate)
    notice = await gate_client.post("/api/v1/license/revocation", content=b"junk")
    assert notice.status_code == 400

    assert (await gate_client.get("/api/v1/license/status")).status_code == 200
