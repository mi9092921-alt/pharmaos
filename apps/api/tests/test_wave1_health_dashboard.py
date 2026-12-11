"""Wave 1 §5 — the owner's operational health dashboard, end to end.

The screen is only worth having if its numbers are real: database state,
backup (both destinations), disk, the two external queues, ETA/EDA service
state, printer, version and recent operational errors — and if a cashier cannot
see it.
"""

import json
from pathlib import Path

import httpx
import pytest

from pharmaos_api.config import get_settings
from pharmaos_api.services import backup_service
from tests.test_alerts_m6 import _login, _seed_role_user


async def _login_user(client: httpx.AsyncClient, user: dict[str, str]) -> str:
    """seeded_user carries its own password; _login() is for role-seeded users."""
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": user["username"], "password": user["password"]},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["csrf_token"]


@pytest.fixture
def backup_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "backups"
    target.mkdir()
    monkeypatch.setenv("BACKUP_PATH", str(target))
    monkeypatch.delenv("BACKUP_SECONDARY_PATH", raising=False)
    get_settings.cache_clear()
    yield target
    get_settings.cache_clear()


async def test_owner_sees_a_complete_report(
    client: httpx.AsyncClient, seeded_user: dict, backup_path: Path
) -> None:
    # One real backup so the backup section has something true to report.
    backup_service.create_backup_job(backup_path, cloud=False)

    csrf = await _login_user(client, seeded_user)
    response = await client.get("/api/v1/system/operational-health")
    assert response.status_code == 200, response.text
    data = response.json()["data"]

    assert set(data) >= {
        "app",
        "database",
        "backup",
        "disk",
        "external_operations",
        "services",
        "printer",
        "recent_errors",
        "verdicts",
        "overall",
    }
    assert data["database"]["status"] == "ready"
    assert data["database"]["schema_version"] == backup_service.SUPPORTED_SCHEMA_VERSION
    assert data["app"]["version"]
    assert data["backup"]["primary"]["backup_count"] >= 1
    assert data["backup"]["primary"]["newest_checksum_ok"] is True
    assert data["backup"]["state"] == "ok"
    assert data["disk"]["backups"]["free_bytes"] is not None
    assert data["external_operations"]["total_pending"] >= 0
    assert data["services"]["eta"]["mode"] in {"simulator", "credentials_configured"}
    assert data["printer"]["configured"] is False  # no printer in a test device
    assert isinstance(data["recent_errors"], list)
    assert data["overall"] in {"ok", "critical"}
    assert csrf  # login performed the CSRF dance for later mutations


async def test_a_failed_backup_shows_up_as_a_verdict(
    client: httpx.AsyncClient, seeded_user: dict, backup_path: Path
) -> None:
    (backup_path / backup_service.STATUS_FILENAME).write_text(
        json.dumps(
            {
                "status": "failure",
                "completed_at": "2026-12-09T02:00:00+00:00",
                "backup_file": None,
                "error": "pg_dump failed (rc=1): disk full",
            }
        ),
        encoding="utf-8",
    )
    await _login_user(client, seeded_user)
    response = await client.get("/api/v1/system/operational-health")
    assert response.status_code == 200, response.text
    data = response.json()["data"]

    codes = {issue["code"] for issue in data["backup"]["issues"]}
    assert "backup_job_failed" in codes
    verdict_codes = {verdict["code"] for verdict in data["verdicts"]}
    assert "backup_job_failed" in verdict_codes
    assert data["overall"] == "critical"


async def test_cashier_cannot_read_the_health_dashboard(
    client: httpx.AsyncClient, db_session
) -> None:  # type: ignore[no-untyped-def]
    await _login(client, await _seed_role_user(db_session, "cashier"))
    response = await client.get("/api/v1/system/operational-health")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "E-AUTH-002"


async def test_compliance_service_state_is_visible_to_the_pharmacy_staff(
    client: httpx.AsyncClient, db_session
) -> None:  # type: ignore[no-untyped-def]
    manager = await _seed_role_user(db_session, "branch_manager")
    await _login(client, manager)
    response = await client.get("/api/v1/compliance/services")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["eta"]["mode"] in {"simulator", "credentials_configured"}
    assert data["eda"]["mode"] in {"simulator", "channel_configured"}
    assert "queues" in data
    assert data["queues"]["total_pending"] >= 0

    # A pharmacist may report T&T and must not be blind to a blocked ETA queue.
    pharmacist = await _seed_role_user(db_session, "pharmacist")
    await _login(client, pharmacist)
    assert (await client.get("/api/v1/compliance/services")).status_code == 200

    cashier = await _seed_role_user(db_session, "cashier")
    await _login(client, cashier)
    denied = await client.get("/api/v1/compliance/services")
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "E-AUTH-002"
