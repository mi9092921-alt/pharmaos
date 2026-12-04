"""Customer PII must follow explicit branch memberships."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.errors import ApiError
from pharmaos_api.models import Customer, CustomerBranch, User
from pharmaos_api.services import sales_service
from pharmaos_api.services.sales_service import SaleLine
from tests.test_branch_isolation import World, _login
from tests.test_pos_api import _make_pos_med, _stock_tablets

pytest_plugins = ("tests.test_branch_isolation",)


@pytest.fixture
def customer_world(world: World) -> World:
    return world


async def test_customer_detail_is_hidden_from_foreign_branch(
    client, db_session: AsyncSession, customer_world: World  # type: ignore[no-untyped-def]
) -> None:
    customer = Customer(name="B-only", phone="01000000000")
    db_session.add(customer)
    await db_session.flush()
    db_session.add(CustomerBranch(customer_id=customer.id, branch_id=customer_world.branch_b))
    await db_session.commit()

    headers = await _login(client, customer_world.member_a)
    response = await client.get(f"/api/v1/customers/{customer.id}", headers=headers)
    assert response.status_code == 404


async def test_customer_list_is_limited_to_member_branches(
    client, db_session: AsyncSession, customer_world: World  # type: ignore[no-untyped-def]
) -> None:
    customer_a = Customer(name="A-only", phone="01000000001")
    customer_b = Customer(name="B-only", phone="01000000002")
    db_session.add_all([customer_a, customer_b])
    await db_session.flush()
    db_session.add_all(
        [
            CustomerBranch(customer_id=customer_a.id, branch_id=customer_world.branch_a),
            CustomerBranch(customer_id=customer_b.id, branch_id=customer_world.branch_b),
        ]
    )
    await db_session.commit()

    headers = await _login(client, customer_world.member_a)
    response = await client.get("/api/v1/customers", headers=headers)
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()["data"]}
    assert str(customer_a.id) in ids
    assert str(customer_b.id) not in ids


async def test_direct_sale_service_rejects_foreign_customer(
    db_session: AsyncSession, customer_world: World
) -> None:
    actor = (
        await db_session.execute(select(User).where(User.username == customer_world.member_a))
    ).scalar_one()
    customer = Customer(name="B-only-sale", phone="01000000003")
    db_session.add(customer)
    await db_session.flush()
    db_session.add(CustomerBranch(customer_id=customer.id, branch_id=customer_world.branch_b))
    await db_session.commit()
    customer_id = customer.id

    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, customer_world.branch_a, ids["med_id"], 20)
    with pytest.raises(ApiError) as exc:
        await sales_service.create_sale(
            db_session,
            branch_id=customer_world.branch_a,
            lines=[SaleLine(quantity=1, barcode=ids["barcode"])],
            cashier=actor,
            customer_id=customer_id,
        )
    assert exc.value.http_status == 403
    await db_session.rollback()
    invoice_count = (
        await db_session.execute(
            text("SELECT COUNT(*) FROM invoices WHERE customer_id = :c").bindparams(c=customer_id)
        )
    ).scalar_one()
    assert invoice_count == 0


async def test_direct_sale_service_rejects_unknown_customer_with_validation_error(
    db_session: AsyncSession, customer_world: World
) -> None:
    import uuid

    from pharmaos_api.errors import ErrorCode

    actor = (
        await db_session.execute(select(User).where(User.username == customer_world.member_a))
    ).scalar_one()
    ids = await _make_pos_med(db_session)
    await _stock_tablets(db_session, customer_world.branch_a, ids["med_id"], 20)
    with pytest.raises(ApiError) as exc:
        await sales_service.create_sale(
            db_session,
            branch_id=customer_world.branch_a,
            lines=[SaleLine(quantity=1, barcode=ids["barcode"])],
            cashier=actor,
            customer_id=uuid.uuid4(),
        )
    assert exc.value.http_status == 422
    assert exc.value.code == ErrorCode.VALIDATION_FAILED
    await db_session.rollback()
