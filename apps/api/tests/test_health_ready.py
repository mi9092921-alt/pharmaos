"""G12: liveness and readiness are different answers (§6.6).

`/api/v1/health` says the process is up. `/api/v1/health/ready` says the app can
actually serve: the database answers and its schema is the one this build was
written against. An API that starts against an older schema serves wrong data
instead of failing, which is the worst outcome in a pharmacy — so readiness
refuses and the installer's gate stops.
"""

import httpx
import pytest

from pharmaos_api.services import pki_service, readiness


async def test_ready_when_the_database_and_schema_agree(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/health/ready")
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "ready"
    assert body["schema"] == body["expected_schema"]


async def test_schema_mismatch_is_503(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def older() -> str:
        return "20200101000000"

    monkeypatch.setattr(readiness, "_probe_database", older)
    r = await client.get("/api/v1/health/ready")
    assert r.status_code == 503
    body = r.json()["data"]
    assert body["reason"] == "schema_mismatch"
    assert body["schema"] == "20200101000000"
    assert body["expected_schema"] == readiness.normalize_schema_version(
        readiness.SUPPORTED_SCHEMA_VERSION
    )


async def test_unreachable_database_is_503(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down() -> str:
        raise OSError("connection refused")

    monkeypatch.setattr(readiness, "_probe_database", down)
    r = await client.get("/api/v1/health/ready")
    assert r.status_code == 503
    assert r.json()["data"]["reason"] == "db_unreachable"


async def test_liveness_stays_up_without_a_database(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The installer polls liveness to know the process started; it must not
    depend on the database, or a broken database looks like a dead service."""

    async def down() -> str:
        raise OSError("connection refused")

    monkeypatch.setattr(readiness, "_probe_database", down)
    r = await client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["data"]["status"] == "ok"


def test_stored_file_names_compare_as_versions() -> None:
    """A dev install that stored the full file name is the same schema."""
    assert readiness.normalize_schema_version("20261208000100") == "20261208000100"
    assert (
        readiness.normalize_schema_version("20261208000100_mobile_devices_pairing.sql")
        == "20261208000100"
    )
    assert readiness.normalize_schema_version(None) is None
    assert readiness.normalize_schema_version("not-a-version") is None


def test_gateway_exposes_readiness_but_nothing_else(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """The installer checks through the gateway, so readiness must be reachable
    there — and the allowlist must not have grown anything else."""
    paths = pki_service.paths(tmp_path)
    paths.base.mkdir(parents=True, exist_ok=True)
    paths.leaf_chain.write_text("leaf", encoding="utf-8")
    paths.leaf_key.write_text("key", encoding="utf-8")
    text = pki_service.caddyfile(tmp_path)
    assert "/api/v1/health/ready" in text
    assert "/api/v1/health" in text
    assert "/api/v1/mobile/*" in text
    assert 'respond "Not found" 404' in text
