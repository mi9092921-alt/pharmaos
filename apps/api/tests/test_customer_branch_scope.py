"""Customer PII must follow explicit branch memberships."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Customer, CustomerBranch
from tests.test_branch_isolation import World, _login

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
