"""DB-backed check: an audit row written inside a request carries the client the
gateway vouched for, not the loopback peer.

The unit tests in test_client_identity.py pin the resolver. This file proves the
wiring end to end: the real app, its real middleware stack, the real
audit_service and a real Postgres row. Two probe routes are mounted on a fresh
app because what is under test is the middleware -> contextvar -> audit fallback
path, not any one endpoint.
"""

import uuid

import httpx
import pytest
from sqlalchemy import select

from pharmaos_api.audit import AuditAction
from pharmaos_api.db import get_session_factory
from pharmaos_api.models import AuditLog
from pharmaos_api.security import client_identity
from pharmaos_api.services import audit_service

SECRET = "gw-secret-db-probe"  # noqa: S105  (test fixture, not a credential)
TILL_ADDRESS = "10.0.0.57"
CALLER_ADDRESS = "192.0.2.9"


@pytest.fixture(autouse=True)
def gateway_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_identity, "_gateway_token", lambda: SECRET)


def _app_with_probes():  # type: ignore[no-untyped-def]
    from fastapi import Depends
    from sqlalchemy.ext.asyncio import AsyncSession

    from pharmaos_api.db import get_session
    from pharmaos_api.main import create_app

    app = create_app(license_scheduler=False)

    @app.get("/__probe/audit")
    async def probe(session: AsyncSession = Depends(get_session)) -> dict[str, str]:
        marker = uuid.uuid4().hex
        await audit_service.record(
            session,
            AuditAction.SETTINGS_CHANGED,
            actor=None,
            branch_id=None,
            entity_type="client-identity-probe",
            entity_id=None,
            metadata={"marker": marker},
        )
        await session.commit()
        return {"marker": marker}

    @app.get("/__probe/audit-with-address")
    async def probe_with_address(session: AsyncSession = Depends(get_session)) -> dict[str, str]:
        marker = uuid.uuid4().hex
        await audit_service.record(
            session,
            AuditAction.SETTINGS_CHANGED,
            actor=None,
            branch_id=None,
            entity_type="client-identity-probe",
            entity_id=None,
            ip_address=CALLER_ADDRESS,
            metadata={"marker": marker},
        )
        await session.commit()
        return {"marker": marker}

    return app


async def _get(path: str, headers: dict[str, str] | None = None) -> str:
    app = _app_with_probes()
    transport = httpx.ASGITransport(app=app)  # default client: 127.0.0.1 (loopback)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r = await client.get(path, headers=headers or {})
        assert r.status_code == 200, r.text
        return r.json()["marker"]


async def _row_for(marker: str) -> AuditLog:
    async with get_session_factory()() as session:
        return (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.entity_type == "client-identity-probe",
                    AuditLog.metadata_["marker"].astext == marker,
                )
            )
        ).scalar_one()


async def test_a_gateway_vouched_request_audits_the_till_address() -> None:
    marker = await _get(
        "/__probe/audit",
        headers={
            client_identity.GATEWAY_TOKEN_HEADER: SECRET,
            client_identity.TILL_CLIENT_HEADER: TILL_ADDRESS,
        },
    )
    row = await _row_for(marker)
    assert str(row.ip_address) == TILL_ADDRESS


async def test_without_the_gateway_headers_the_audit_row_keeps_the_peer() -> None:
    marker = await _get("/__probe/audit")
    row = await _row_for(marker)
    assert str(row.ip_address) == "127.0.0.1"


async def test_a_wrong_gateway_token_is_not_believed() -> None:
    marker = await _get(
        "/__probe/audit",
        headers={
            client_identity.GATEWAY_TOKEN_HEADER: "not-the-secret",
            client_identity.TILL_CLIENT_HEADER: TILL_ADDRESS,
        },
    )
    row = await _row_for(marker)
    assert str(row.ip_address) == "127.0.0.1"


async def test_a_caller_supplied_address_is_never_overwritten() -> None:
    marker = await _get(
        "/__probe/audit-with-address",
        headers={
            client_identity.GATEWAY_TOKEN_HEADER: SECRET,
            client_identity.TILL_CLIENT_HEADER: TILL_ADDRESS,
        },
    )
    row = await _row_for(marker)
    assert str(row.ip_address) == CALLER_ADDRESS
