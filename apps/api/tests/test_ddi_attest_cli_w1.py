"""WAVE 1 (R-01): the `ddi-attest-review` command re-authenticates the reviewer with
their own password, refuses non-clinical roles, and records evidence."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api import cli
from pharmaos_api.models import DdiDatasetVersion, Role, User
from pharmaos_api.security.passwords import hash_password

PW = "T3st@user!"


async def _user(db_session: AsyncSession, role_code: str) -> User:
    role = (await db_session.execute(select(Role).where(Role.code == role_code))).scalar_one()
    user = User(
        username=f"{role_code}_{uuid.uuid4().hex[:8]}",
        full_name="م",
        password_hash=hash_password(PW),
        role_id=role.id,
    )
    db_session.add(user)
    await db_session.commit()
    return user


async def _dataset(db_session: AsyncSession, reviewer: User) -> DdiDatasetVersion:
    row = DdiDatasetVersion(
        dataset_id=f"cli-{uuid.uuid4().hex[:6]}",
        dataset_version=f"cli-{uuid.uuid4().hex[:10]}",
        release_status="CLINICALLY_APPROVED",
        pharmacist_reviewer_id=reviewer.id,
        reviewed_at=datetime.now(UTC),
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def test_wrong_password_is_refused(db_session: AsyncSession, capsys):
    pharmacist = await _user(db_session, "pharmacist")
    row = await _dataset(db_session, pharmacist)
    code = await cli._ddi_attest_review(pharmacist.username, "wrong", row.dataset_version, "EV-1")
    assert code == 1
    assert "authentication failed" in capsys.readouterr().err
    await db_session.refresh(row)
    assert row.review_attestation == "unverified"


async def test_non_clinical_role_is_refused(db_session: AsyncSession, capsys):
    cashier = await _user(db_session, "cashier")
    row = await _dataset(db_session, cashier)
    code = await cli._ddi_attest_review(cashier.username, PW, row.dataset_version, "EV-1")
    assert code == 1
    assert "refused" in capsys.readouterr().err
    await db_session.refresh(row)
    assert row.review_attestation == "unverified"


async def test_pharmacist_attests_with_own_password(db_session: AsyncSession, capsys):
    auto = await _user(db_session, "super_admin")
    pharmacist = await _user(db_session, "pharmacist")
    row = await _dataset(db_session, auto)
    code = await cli._ddi_attest_review(
        pharmacist.username, PW, row.dataset_version, "Review sheet RS-1"
    )
    assert code == 0
    assert "attested" in capsys.readouterr().out
    await db_session.refresh(row)
    assert row.review_attestation == "attested"
    assert row.pharmacist_reviewer_id == pharmacist.id
    assert row.review_evidence_ref == "Review sheet RS-1"
