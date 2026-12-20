"""Catalog workbook import from the app: durable, idempotent, resumable.

The gap: the only way to import a pharmacy's workbook was

    pharmaos-api catalog-workbook --file <path>

A pharmacy owner does not run that. These tests drive the HTTP surface the setup
screen uses — upload, poll, retry — and pin the three guarantees the CLI had, so
moving the entry point did not quietly drop them:

* idempotent: the same file uploaded twice is ONE import, and the second answer
  says so instead of importing twice;
* resumable: an import the app died in the middle of is closed at boot with a
  reason, and a retry from the stored file completes it;
* quarantine, not silent acceptance: a row with no nameable licence holder never
  reaches the catalog, and the report says how many were held back.

Rows here are SAMPLE data written by the test itself (the pharmacy's workbook is
not in the tree).
"""

import asyncio
import datetime as dt
import io
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from openpyxl import Workbook
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session_factory
from pharmaos_api.errors import ErrorCode
from pharmaos_api.models import User
from pharmaos_api.services import catalog_import_jobs
from tests.test_printing_m9 import branch
from tests.test_till_printers import _admin_login

# pytest resolves fixtures by name, so a test signature may take `branch` as a
# parameter; naming it here keeps that from reading as a redefinition.
REEXPORTED_FIXTURES = (branch,)

IMPORT_COLUMNS = (
    "internal_code",
    "trade_name_en",
    "trade_name_ar",
    "scientific_name",
    "manufacturer",
    "drug_class",
    "route",
    "gtin",
    "price_egp",
    "branch",
    "batch_number",
    "expiry_date",
    "quantity",
    "purchase_price",
    "reorder_point",
    "min_stock_level",
    "max_stock_level",
    "shelf_location",
)


def _workbook_bytes(*, manufacturer: str = "Sample Manufacturing Co") -> bytes:
    """A three-row workbook: two importable rows, one with no licence holder."""
    nonce = uuid.uuid4().hex[:6].upper()
    rows = [
        {
            "internal_code": f"SAMPLE-{nonce}-1",
            "trade_name_en": f"SAMPLEPARA{nonce} 500 MG 20 TAB",
            "trade_name_ar": f"سامبل بارا {nonce}",
            "scientific_name": "Sampleparacetamol",
            "manufacturer": manufacturer,
            "drug_class": "Analgesic (sample)",
            "route": "oral",
            "gtin": "",
            "price_egp": 12.5,
            "branch": "SAMPLE BRANCH",
            "batch_number": "SAMPLE-B1",
            "expiry_date": dt.datetime(2030, 1, 1),
            "quantity": 150,
            "purchase_price": 9,
            "reorder_point": 5,
            "min_stock_level": 5,
            "max_stock_level": 50,
            "shelf_location": "SAMPLE-A1",
        },
        {
            "internal_code": f"SAMPLE-{nonce}-2",
            "trade_name_en": f"SAMPLEB{nonce} 10 TAB",
            "trade_name_ar": f"سامبل ب {nonce}",
            "scientific_name": None,
            # A placeholder manufacturer means nobody can be named as the
            # licence holder — the row must be quarantined, not accepted.
            "manufacturer": "غير معرفة",
            "drug_class": None,
            "route": None,
            "gtin": "12345678",
            "price_egp": 1,
            "branch": "SAMPLE BRANCH",
            "batch_number": "SAMPLE-B2",
            "expiry_date": dt.datetime(2030, 1, 1),
            "quantity": 10,
            "purchase_price": 1,
            "reorder_point": 1,
            "min_stock_level": 1,
            "max_stock_level": 10,
            "shelf_location": "SAMPLE-A2",
        },
        {
            "internal_code": f"SAMPLE-{nonce}-3",
            "trade_name_en": f"SAMPLEC{nonce} 30 CAP",
            "trade_name_ar": f"سامبل ج {nonce}",
            "scientific_name": "Samplecillin",
            "manufacturer": manufacturer,
            "drug_class": "Antibiotic (sample)",
            "route": "oral",
            "gtin": "12345678",
            "price_egp": 30,
            "branch": "SAMPLE BRANCH",
            "batch_number": "SAMPLE-B3",
            "expiry_date": dt.datetime(2030, 1, 1),
            "quantity": 40,
            "purchase_price": 22,
            "reorder_point": 5,
            "min_stock_level": 5,
            "max_stock_level": 40,
            "shelf_location": "SAMPLE-A3",
        },
    ]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Inventory_Import"
    sheet.append(list(IMPORT_COLUMNS))
    for row in rows:
        sheet.append([row[column] for column in IMPORT_COLUMNS])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


@pytest.fixture(autouse=True)
async def _clean_jobs() -> AsyncIterator[None]:
    async def _clear() -> None:
        async with get_session_factory()() as session:
            await session.execute(text("DELETE FROM catalog_import_jobs"))
            await session.commit()

    await _clear()
    yield
    await _clear()


async def _user(db_session: AsyncSession, seeded_user: dict[str, str]) -> User:
    from sqlalchemy import select

    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


async def _wait_for_job(
    client: httpx.AsyncClient, job_id: str, *, limit_seconds: float = 30.0
) -> dict[str, object]:
    """Poll the same endpoint the setup screen polls."""
    deadline = asyncio.get_running_loop().time() + limit_seconds
    while asyncio.get_running_loop().time() < deadline:
        r = await client.get(f"/api/v1/catalog/workbook-imports/{job_id}")
        assert r.status_code == 200, r.text
        job = r.json()["data"]
        if job["status"] in ("succeeded", "already_imported", "failed"):
            return job
        await asyncio.sleep(0.2)
    raise AssertionError(f"import job {job_id} did not finish within {limit_seconds}s")


async def test_upload_imports_the_workbook_and_reports_the_quarantine(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
) -> None:
    csrf = await _admin_login(client, seeded_user)
    raw = _workbook_bytes()
    r = await client.post(
        "/api/v1/catalog/workbook-imports",
        headers={"X-CSRF-Token": csrf},
        files={
            "file": (
                "أصناف.xlsx",
                raw,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert r.status_code == 202, r.text
    started = r.json()["data"]
    assert started["started"] is True
    assert started["file_name"] == "أصناف.xlsx"

    job = await _wait_for_job(client, started["id"])
    assert job["status"] == "succeeded", job
    counts = job["counts"]
    assert counts["rows_read"] == 3
    assert counts["accepted"] == 2
    assert counts["quarantined"] == 1
    assert counts["quarantine_by_reason"] == {"no_licence_holder": 1}
    assert counts["facts_ready"] > 0
    assert job["batch_code"]

    # The quarantined row is held back, not silently accepted: it is not in the
    # catalog, and the quarantine table says why.
    async with get_session_factory()() as session:
        quarantined = (
            await session.execute(
                text(
                    "SELECT reason_code, status FROM catalog_quarantine WHERE batch_id ="
                    " (SELECT id FROM catalog_batches WHERE batch_code = :b)"
                ).bindparams(b=job["batch_code"])
            )
        ).all()
    assert quarantined and quarantined[0][0] == "no_licence_holder"
    assert quarantined[0][1] == "quarantined"


async def test_the_same_file_twice_is_one_import(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
) -> None:
    """Idempotent: the owner picking the same workbook again changes nothing."""
    csrf = await _admin_login(client, seeded_user)
    raw = _workbook_bytes()
    first = await client.post(
        "/api/v1/catalog/workbook-imports",
        headers={"X-CSRF-Token": csrf},
        files={"file": ("أصناف.xlsx", raw, "application/octet-stream")},
    )
    job = await _wait_for_job(client, first.json()["data"]["id"])
    assert job["status"] == "succeeded"

    again = await client.post(
        "/api/v1/catalog/workbook-imports",
        headers={"X-CSRF-Token": csrf},
        files={"file": ("أصناف.xlsx", raw, "application/octet-stream")},
    )
    assert again.status_code == 202, again.text
    body = again.json()["data"]
    assert body["started"] is False
    assert body["id"] == job["id"]
    assert body["status"] in ("succeeded", "already_imported")

    async with get_session_factory()() as session:
        jobs = (
            await session.execute(text("SELECT count(*) FROM catalog_import_jobs"))
        ).scalar_one()
    assert jobs == 1


async def test_an_interrupted_import_is_closed_at_boot_and_retryable(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
) -> None:
    """The app died mid-import. Boot closes the job; the screen offers a retry."""
    actor = await _user(db_session, seeded_user)
    raw = _workbook_bytes()
    job, started = await catalog_import_jobs.start(
        db_session, actor=actor, file_name="أصناف.xlsx", raw=raw
    )
    assert started is True
    # Pretend the process was killed while the import was running.
    await db_session.execute(
        text("UPDATE catalog_import_jobs SET status = 'running' WHERE id = :i").bindparams(i=job.id)
    )
    await db_session.commit()

    async with get_session_factory()() as session:
        closed = await catalog_import_jobs.mark_interrupted(session)
    assert closed == 1

    await _admin_login(client, seeded_user)
    status = await client.get(f"/api/v1/catalog/workbook-imports/{job.id}")
    assert status.status_code == 200, status.text
    failed = status.json()["data"]
    assert failed["status"] == "failed"
    assert failed["error_code"] == ErrorCode.CATALOG_IMPORT_INTERRUPTED
    assert failed["retryable"] is True

    csrf = await _admin_login(client, seeded_user)
    retried = await client.post(
        f"/api/v1/catalog/workbook-imports/{job.id}/retry", headers={"X-CSRF-Token": csrf}
    )
    assert retried.status_code == 202, retried.text
    done = await _wait_for_job(client, job.id)
    assert done["status"] == "succeeded", done
    assert done["counts"]["quarantined"] == 1


async def test_retry_is_refused_when_there_is_nothing_to_retry(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
) -> None:
    csrf = await _admin_login(client, seeded_user)
    r = await client.post(
        "/api/v1/catalog/workbook-imports",
        headers={"X-CSRF-Token": csrf},
        files={"file": ("أصناف.xlsx", _workbook_bytes(), "application/octet-stream")},
    )
    job = await _wait_for_job(client, r.json()["data"]["id"])
    assert job["status"] == "succeeded"

    refused = await client.post(
        f"/api/v1/catalog/workbook-imports/{job['id']}/retry", headers={"X-CSRF-Token": csrf}
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == ErrorCode.CATALOG_IMPORT_RETRY_NOT_ALLOWED


async def test_a_corrupt_file_fails_loudly_and_keeps_the_reason(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
) -> None:
    """Not a workbook: the job fails, and the screen has a code to translate."""
    csrf = await _admin_login(client, seeded_user)
    r = await client.post(
        "/api/v1/catalog/workbook-imports",
        headers={"X-CSRF-Token": csrf},
        files={"file": ("ملف.xlsx", b"this is not a workbook", "application/octet-stream")},
    )
    assert r.status_code == 202, r.text
    job = await _wait_for_job(client, r.json()["data"]["id"])
    assert job["status"] == "failed"
    assert job["error_code"] == ErrorCode.CATALOG_IMPORT_FAILED


async def test_only_one_import_runs_at_a_time(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch,
    seeded_user: dict[str, str],
) -> None:
    """Two concurrent releases of overlapping products would fight over rows."""
    actor = await _user(db_session, seeded_user)
    await catalog_import_jobs.start(
        db_session, actor=actor, file_name="one.xlsx", raw=_workbook_bytes()
    )
    csrf = await _admin_login(client, seeded_user)
    second = await client.post(
        "/api/v1/catalog/workbook-imports",
        headers={"X-CSRF-Token": csrf},
        files={"file": ("two.xlsx", _workbook_bytes(), "application/octet-stream")},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == ErrorCode.CATALOG_IMPORT_BUSY
