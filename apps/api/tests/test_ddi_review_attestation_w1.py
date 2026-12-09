"""WAVE 1 (R-01): a dataset row can claim CLINICALLY_APPROVED (the release migration
had to satisfy chk_approved_has_reviewer) without any evidence of a real review.
`review_attestation` separates the claim from the evidence: default 'unverified',
'attested' only via attest_dataset_review with role + non-empty evidence.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError
from pharmaos_api.models import DdiDatasetVersion, Role, User
from pharmaos_api.security.passwords import hash_password
from pharmaos_api.services import ddi_service


async def _user(db_session: AsyncSession, role_code: str) -> User:
    role = (await db_session.execute(select(Role).where(Role.code == role_code))).scalar_one()
    user = User(
        username=f"{role_code}_{uuid.uuid4().hex[:8]}",
        full_name="م",
        password_hash=hash_password("T3st@user!"),
        role_id=role.id,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user, attribute_names=["role"])
    return user


async def _approved_row(
    db_session: AsyncSession, reviewer: User, *, status: str = "CLINICALLY_APPROVED"
) -> DdiDatasetVersion:
    row = DdiDatasetVersion(
        dataset_id=f"test-{uuid.uuid4().hex[:6]}",
        dataset_version=f"t-{uuid.uuid4().hex[:10]}",
        release_status=status,
        # what the release migration did: a reviewer picked automatically
        pharmacist_reviewer_id=reviewer.id if status == "CLINICALLY_APPROVED" else None,
        reviewed_at=datetime.now(UTC) if status == "CLINICALLY_APPROVED" else None,
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def test_new_dataset_rows_default_to_unverified(db_session: AsyncSession):
    auto = await _user(db_session, "super_admin")
    row = await _approved_row(db_session, auto)
    await db_session.refresh(row)
    # A CLINICALLY_APPROVED row with a reviewer id is still NOT an attested review.
    assert row.release_status == "CLINICALLY_APPROVED"
    assert row.review_attestation == "unverified"
    assert row.review_evidence_ref is None


async def test_attestation_requires_a_clinical_role(db_session: AsyncSession):
    auto = await _user(db_session, "super_admin")
    row = await _approved_row(db_session, auto)
    cashier = await _user(db_session, "cashier")
    with pytest.raises(ApiError) as exc:
        await ddi_service.attest_dataset_review(
            db_session, actor=cashier, dataset_version=row.dataset_version, evidence_ref="SHEET-1"
        )
    assert exc.value.http_status == 403


@pytest.mark.parametrize("evidence", ["", "   ", None])
async def test_attestation_requires_evidence(db_session: AsyncSession, evidence):
    pharmacist = await _user(db_session, "pharmacist")
    row = await _approved_row(db_session, pharmacist)
    with pytest.raises(ApiError) as exc:
        await ddi_service.attest_dataset_review(
            db_session,
            actor=pharmacist,
            dataset_version=row.dataset_version,
            evidence_ref=evidence,  # type: ignore[arg-type]
        )
    assert exc.value.http_status == 422
    await db_session.refresh(row)
    assert row.review_attestation == "unverified"


async def test_attestation_records_actor_time_and_evidence(db_session: AsyncSession):
    auto = await _user(db_session, "super_admin")
    pharmacist = await _user(db_session, "pharmacist")
    row = await _approved_row(db_session, auto)  # reviewer was auto-picked

    await ddi_service.attest_dataset_review(
        db_session,
        actor=pharmacist,
        dataset_version=row.dataset_version,
        evidence_ref="  Review sheet RS-2026-12-04  ",
    )
    await db_session.refresh(row)
    assert row.review_attestation == "attested"
    assert row.review_evidence_ref == "Review sheet RS-2026-12-04"
    assert row.pharmacist_reviewer_id == pharmacist.id  # replaced the auto-picked reviewer
    assert row.reviewed_at is not None


async def test_only_an_approved_dataset_can_be_attested(db_session: AsyncSession):
    pharmacist = await _user(db_session, "pharmacist")
    row = await _approved_row(db_session, pharmacist, status="TESTABLE_NOT_RELEASE_READY")
    with pytest.raises(ApiError) as exc:
        await ddi_service.attest_dataset_review(
            db_session, actor=pharmacist, dataset_version=row.dataset_version, evidence_ref="X"
        )
    assert exc.value.http_status == 422


async def test_unknown_version_is_404(db_session: AsyncSession):
    pharmacist = await _user(db_session, "pharmacist")
    with pytest.raises(ApiError) as exc:
        await ddi_service.attest_dataset_review(
            db_session, actor=pharmacist, dataset_version="no-such-version", evidence_ref="X"
        )
    assert exc.value.http_status == 404


async def test_database_rejects_attested_without_evidence(db_session: AsyncSession):
    auto = await _user(db_session, "super_admin")
    row = await _approved_row(db_session, auto)
    with pytest.raises(IntegrityError):
        await db_session.execute(
            update(DdiDatasetVersion)
            .where(DdiDatasetVersion.id == row.id)
            .values(review_attestation="attested")  # no evidence / no reviewed_at
        )
        await db_session.commit()
    await db_session.rollback()


async def test_active_dataset_review_reports_unverified_state(db_session: AsyncSession):
    auto = await _user(db_session, "super_admin")
    row = await _approved_row(db_session, auto)
    previous = (
        (
            await db_session.execute(
                select(DdiDatasetVersion.id).where(DdiDatasetVersion.is_active.is_(True))
            )
        )
        .scalars()
        .all()
    )
    try:
        await db_session.execute(
            text("UPDATE ddi_dataset_versions SET is_active = FALSE WHERE is_active")
        )
        await db_session.execute(
            update(DdiDatasetVersion).where(DdiDatasetVersion.id == row.id).values(is_active=True)
        )
        await db_session.commit()

        state = await ddi_service.get_active_dataset_review(db_session)
        assert state is not None
        assert state["dataset_version"] == row.dataset_version
        assert state["release_status"] == "CLINICALLY_APPROVED"
        assert state["review_attestation"] == "unverified"  # claim without evidence
    finally:
        await db_session.execute(
            update(DdiDatasetVersion).where(DdiDatasetVersion.id == row.id).values(is_active=False)
        )
        if previous:
            await db_session.execute(
                update(DdiDatasetVersion)
                .where(DdiDatasetVersion.id.in_(previous))
                .values(is_active=True)
            )
        await db_session.commit()
