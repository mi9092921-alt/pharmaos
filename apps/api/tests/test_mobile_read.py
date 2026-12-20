"""Mobile read surface (R1) — plan Rev 5.9 §6.

Service-level tests for the pieces the mobile contract actually promises:
redaction by permission, fixed ordering with the `id` tiebreaker + `has_more`,
branch resolution (E-MOB-006 with the accessible list), the low-stock threshold
(same expression as the web) and the barcode sellable-stock definition.
"""

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import Branch, Medication, User
from pharmaos_api.services import mobile_read
from pharmaos_api.timeutil import pharmacy_today


@pytest.fixture
async def actor(db_session: AsyncSession, seeded_user: dict) -> User:
    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


async def _med(db_session: AsyncSession, name: str) -> Medication:
    med = Medication(trade_name=name, trade_name_ar=name)
    db_session.add(med)
    await db_session.commit()
    return med


async def _batch(
    db_session: AsyncSession,
    branch_id: uuid.UUID,
    medication_id: uuid.UUID,
    *,
    qty: str,
    days: int,
    status: str = "active",
) -> uuid.UUID:
    row = await db_session.execute(
        text(
            "INSERT INTO medication_batches (branch_id, medication_id, batch_number, "
            "expiry_date, quantity, purchase_price, status) VALUES "
            "(:b, :m, :n, :e, :q, :p, :s) RETURNING id"
        ).bindparams(
            b=branch_id,
            m=medication_id,
            n=f"B{uuid.uuid4().hex[:6]}",
            e=pharmacy_today() + dt.timedelta(days=days),
            q=Decimal(qty),
            p=Decimal("10.0000"),
            s=status,
        )
    )
    await db_session.commit()
    return row.scalar_one()


def test_redaction_is_deny_by_default() -> None:
    params = {
        "reason": "shift",
        "invoice_number": "INV-9",
        "discount": "25.00",
        "amount": "500.00",
        "severity": "critical",
    }
    hidden = mobile_read.redact_params(params, can_see_financial=False)
    assert hidden == {"reason": "shift", "severity": "critical"}
    assert mobile_read.redact_params(params, can_see_financial=True) == params


async def test_alerts_pagination_uses_id_tiebreaker(
    db_session: AsyncSession, branch: Branch
) -> None:
    for _ in range(3):
        await db_session.execute(
            text(
                "INSERT INTO alerts (branch_id, rule_key, severity, message_key, params, "
                "status, dedup_key) VALUES (:b, 'low_stock', 'warning', 'alert.low_stock', "
                "'{}'::jsonb, 'active', :d)"
            ).bindparams(b=branch.id, d=uuid.uuid4().hex)
        )
    await db_session.commit()
    first = await mobile_read.alerts(
        db_session, None, branch.id, status=None, severity=None, limit=2, skip=0
    )
    assert len(first["items"]) == 2 and first["has_more"] is True
    second = await mobile_read.alerts(
        db_session, None, branch.id, status=None, severity=None, limit=2, skip=2
    )
    assert len(second["items"]) == 1 and second["has_more"] is False
    ids = [i["id"] for i in first["items"] + second["items"]]
    assert len(set(ids)) == 3  # no duplicate row inside or across the page boundary


async def test_unknown_filter_value_is_rejected(db_session: AsyncSession, branch: Branch) -> None:
    with pytest.raises(ApiError) as exc:
        await mobile_read.alerts(
            db_session, None, branch.id, status="bogus", severity=None, limit=25, skip=0
        )
    assert exc.value.code == ErrorCode.VALIDATION_FAILED


async def test_branch_resolution_requires_a_choice_when_several(
    db_session: AsyncSession, actor: User
) -> None:
    for _ in range(2):
        db_session.add(
            Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
        )
    await db_session.commit()
    # seeded_user is super_admin (global) — make it branch-scoped for this test.
    await db_session.execute(
        text(
            "UPDATE users SET role_id = (SELECT id FROM roles WHERE code = 'pharmacist') "
            "WHERE id = :u"
        ).bindparams(u=actor.id)
    )
    await db_session.commit()
    await db_session.refresh(actor, ["role"])
    with pytest.raises(ApiError) as exc:
        await mobile_read.resolve_branch(db_session, actor, None)
    assert exc.value.code == ErrorCode.MOB_BRANCH_REQUIRED
    choices = exc.value.details["available_branches"]
    assert choices and all("branch_id" in c and "name" in c for c in choices)


async def test_inventory_low_stock_and_financial_field(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med = await _med(db_session, f"MobileMed {uuid.uuid4().hex[:6]}")
    await _batch(db_session, branch.id, med.id, qty="3", days=200)
    await db_session.execute(
        text(
            "INSERT INTO branch_inventory (branch_id, medication_id, cached_quantity, "
            "reorder_point) VALUES (:b, :m, 3, 5)"
        ).bindparams(b=branch.id, m=med.id)
    )
    await db_session.commit()
    page = await mobile_read.inventory(
        db_session, actor, branch.id, status=None, q=None, limit=25, skip=0
    )
    row = next(i for i in page["items"] if i["medication_id"] == str(med.id))
    assert row["is_low_stock"] is True and row["status"] == "low"
    assert "valuation" in row  # super_admin holds reports.financial


async def test_barcode_returns_sellable_stock_and_ignores_expired(
    db_session: AsyncSession, actor: User, branch: Branch
) -> None:
    med = await _med(db_session, f"BarcodeMed {uuid.uuid4().hex[:6]}")
    code = f"62{uuid.uuid4().int % 10**10:010d}"
    await db_session.execute(
        text("INSERT INTO medication_barcodes (medication_id, barcode) VALUES (:m, :c)").bindparams(
            m=med.id, c=code
        )
    )
    await _batch(db_session, branch.id, med.id, qty="7", days=120)
    await _batch(db_session, branch.id, med.id, qty="4", days=-3)  # expired: not sellable
    await db_session.commit()
    card = await mobile_read.barcode_lookup(db_session, actor, branch.id, code)
    assert Decimal(card["sellable_stock"]) == Decimal("7")
    assert card["expired_line"] is True
    assert card["nearest_expiry"] == (pharmacy_today() + dt.timedelta(days=120)).isoformat()
