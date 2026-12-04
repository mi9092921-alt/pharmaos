"""F-011: oversize uploads are refused without buffering the whole body."""

import httpx
import pytest

from pharmaos_api.services import catalog_io_service as catalog_io
from pharmaos_api.uploads import read_capped


class _FakeFile:
    def __init__(self, total: int) -> None:
        self.remaining = total
        self.read_calls = 0
        self.bytes_served = 0

    async def read(self, n: int = -1) -> bytes:
        self.read_calls += 1
        k = min(n, self.remaining)
        self.remaining -= k
        self.bytes_served += k
        return b"x" * k


class _Req:
    def __init__(self, cl: str | None) -> None:
        self.headers = {} if cl is None else {"content-length": cl}


async def test_stops_reading_once_cap_exceeded() -> None:
    f = _FakeFile(50 * 1024 * 1024)
    with pytest.raises(Exception, match="too large|VALIDATION"):
        await read_capped(_Req(None), f, 1024 * 1024)  # type: ignore[arg-type]
    assert f.bytes_served <= 1024 * 1024 + 64 * 1024  # never pulled the 50MB


async def test_content_length_rejects_before_any_read() -> None:
    f = _FakeFile(10)
    with pytest.raises(Exception, match="too large|VALIDATION"):
        await read_capped(_Req("999999999"), f, 1024)  # type: ignore[arg-type]
    assert f.read_calls == 0


async def test_small_file_is_returned_whole() -> None:
    assert len(await read_capped(_Req("100"), _FakeFile(100), 1024)) == 100  # type: ignore[arg-type]


async def test_endpoint_rejects_oversize_catalog_upload(
    client: httpx.AsyncClient, seeded_user: dict[str, str]
) -> None:
    login = await client.post(
        "/api/v1/auth/login",
        json={"username": seeded_user["username"], "password": seeded_user["password"]},
    )
    big = b"a,b\n" + b"1,2\n" * ((catalog_io.CATALOG_IMPORT_MAX_BYTES // 4) + 10)
    csrf = login.json()["data"]["csrf_token"]
    r = await client.post(
        "/api/v1/catalog/import",
        data={"branch_id": "00000000-0000-0000-0000-000000000001", "dry_run": "true"},
        files={"file": ("x.csv", big, "text/csv")},
        headers={"X-CSRF-Token": csrf},
    )
    assert r.status_code == 422
