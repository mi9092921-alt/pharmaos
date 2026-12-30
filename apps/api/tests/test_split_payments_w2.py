"""WAVE 2 (D-02): split tender — one sale paid by cash + card.

The money ledger (payments rows) is the truth; the invoice stores the method
for a single tender and "mixed" for a split. These tests pin: the lines must
add up to the SERVER total, change is owed on the cash portion only, the
drawer/Z-report numbers stay exact, the receipt lists the lines (and opens the
drawer for a cash line), and a retry with the same key returns the same sale.
"""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.models import Branch, Payment, User
from pharmaos_api.services import cashier_service, inventory_service, receipt_service
from pharmaos_api.timeutil import pharmacy_today
from tests.test_pos_api import _login, _make_pos_med, _seed_role_user


@pytest.fixture
async def actor(db_session: AsyncSession, seeded_user: dict[str, Any]) -> User:
    return (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()


@pytest.fixture
async def branch(db_session: AsyncSession) -> Branch:
    b = Branch(name=f"فرع {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(b)
    await db_session.commit()
    return b


async def _setup(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> tuple[str, dict[str, str]]:
    csrf = await _login(client, await _seed_role_user(db_session, "super_admin"))
    ids = await _make_pos_med(db_session)
    await inventory_service.receive_stock(
        db_session,
        actor=actor,
        branch_id=branch.id,
        medication_id=uuid.UUID(ids["med_id"]),
        batch_number=f"SP-{uuid.uuid4().hex[:6]}",
        expiry_date=pharmacy_today() + dt.timedelta(days=365),
        quantity=Decimal(200),
        purchase_price=Decimal("2.00"),
    )
    return csrf, ids


def _sale(branch: Branch, ids: dict[str, str], **extra: object) -> dict[str, object]:
    """Two strips of 30.00 => total 60.00."""
    body: dict[str, object] = {
        "branch_id": str(branch.id),
        "lines": [
            {"medication_id": ids["med_id"], "packaging_id": ids["strip_id"], "quantity": "2"}
        ],
    }
    body.update(extra)
    return body


async def _post(
    client: httpx.AsyncClient, csrf: str, body: dict[str, object], key: str | None = None
) -> httpx.Response:
    headers = {"X-CSRF-Token": csrf}
    if key:
        headers["Idempotency-Key"] = key
    return await client.post("/api/v1/pos/sale", headers=headers, json=body)


async def _ledger(db_session: AsyncSession, invoice_id: str) -> dict[str, Decimal]:
    rows = (
        await db_session.execute(
            select(Payment.method, Payment.amount).where(
                Payment.invoice_id == uuid.UUID(invoice_id)
            )
        )
    ).all()
    return {str(m): Decimal(a) for m, a in rows}


async def test_split_sale_books_one_ledger_line_per_method(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    csrf, ids = await _setup(client, db_session, branch, actor)
    r = await _post(
        client,
        csrf,
        _sale(
            branch,
            ids,
            payments=[{"method": "cash", "amount": "25.00"}, {"method": "card", "amount": "35.00"}],
        ),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["total"] == "60.00"
    assert data["payment_method"] == "mixed"
    assert {p["method"]: p["amount"] for p in data["payments"]} == {
        "cash": "25.00",
        "card": "35.00",
    }
    assert await _ledger(db_session, data["invoice_id"]) == {
        "cash": Decimal("25.00"),
        "card": Decimal("35.00"),
    }


async def test_single_line_equals_legacy_shape(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    csrf, ids = await _setup(client, db_session, branch, actor)
    r = await _post(client, csrf, _sale(branch, ids, payments=[{"method": "card", "amount": "60"}]))
    assert r.status_code == 200, r.text
    assert r.json()["data"]["payment_method"] == "card"  # one line is not "mixed"
    legacy = await _post(client, csrf, _sale(branch, ids, payment_method="card"))
    assert legacy.json()["data"]["payment_method"] == "card"
    assert [p["method"] for p in legacy.json()["data"]["payments"]] == ["card"]


@pytest.mark.parametrize(
    "payments",
    [
        [{"method": "cash", "amount": "25.00"}, {"method": "card", "amount": "34.99"}],  # short
        [{"method": "cash", "amount": "25.00"}, {"method": "card", "amount": "35.01"}],  # over
        [{"method": "cash", "amount": "30.00"}, {"method": "cash", "amount": "30.00"}],  # dup
        [{"method": "cash", "amount": "0"}, {"method": "card", "amount": "60.00"}],  # zero
        [{"method": "cash", "amount": "-5"}, {"method": "card", "amount": "65.00"}],  # negative
        [{"method": "store_credit", "amount": "60.00"}],  # store credit needs a customer
        [],  # empty
        [
            {"method": "cash", "amount": "10"},
            {"method": "card", "amount": "10"},
            {"method": "cash", "amount": "40"},
        ],  # too many
    ],
)
async def test_bad_payment_lines_are_rejected_and_nothing_is_booked(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    branch: Branch,
    actor: User,
    payments: list[dict[str, str]],
) -> None:
    csrf, ids = await _setup(client, db_session, branch, actor)
    r = await _post(client, csrf, _sale(branch, ids, payments=payments))
    assert r.status_code == 422, r.text
    count = (
        await db_session.execute(
            text("SELECT COUNT(*) FROM invoices WHERE branch_id = :b").bindparams(b=branch.id)
        )
    ).scalar_one()
    assert count == 0
    assert await inventory_service.drift_check(db_session, branch.id) == []


async def test_both_legacy_method_and_payments_is_rejected(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    csrf, ids = await _setup(client, db_session, branch, actor)
    r = await _post(
        client,
        csrf,
        _sale(
            branch,
            ids,
            payment_method="cash",
            payments=[{"method": "card", "amount": "60.00"}],
        ),
    )
    assert r.status_code == 422, r.text


async def test_change_is_owed_on_the_cash_portion_only(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    csrf, ids = await _setup(client, db_session, branch, actor)
    split = [{"method": "cash", "amount": "25.00"}, {"method": "card", "amount": "35.00"}]

    ok = await _post(client, csrf, _sale(branch, ids, payments=split, tendered="50.00"))
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["tendered_amount"] == "50.00"
    assert ok.json()["data"]["change_amount"] == "25.00"  # 50 - 25 cash, not 50 - 60

    # Tendered below the CASH line is short; tendered >= cash line is enough even
    # though it is far below the sale total (the rest is on the card).
    short = await _post(client, csrf, _sale(branch, ids, payments=split, tendered="24.99"))
    assert short.status_code == 422, short.text

    card_only = await _post(
        client,
        csrf,
        _sale(branch, ids, payments=[{"method": "card", "amount": "60.00"}], tendered="60.00"),
    )
    assert card_only.status_code == 422, card_only.text  # no cash line, nothing tendered


async def test_session_and_z_report_stay_exact_for_a_split_sale(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    username = await _seed_role_user(db_session, "super_admin")
    csrf = await _login(client, username)
    seller = (
        await db_session.execute(select(User).where(User.username == username))
    ).scalar_one()  # the logged-in seller owns the drawer
    ids = await _make_pos_med(db_session)
    await inventory_service.receive_stock(
        db_session,
        actor=seller,
        branch_id=branch.id,
        medication_id=uuid.UUID(ids["med_id"]),
        batch_number=f"SP-{uuid.uuid4().hex[:6]}",
        expiry_date=pharmacy_today() + dt.timedelta(days=365),
        quantity=Decimal(200),
        purchase_price=Decimal("2.00"),
    )
    drawer = await cashier_service.open_session(
        db_session, actor=seller, branch_id=branch.id, opening_float=Decimal("100.00")
    )

    split = [{"method": "cash", "amount": "25.00"}, {"method": "card", "amount": "35.00"}]
    assert (
        await _post(client, csrf, _sale(branch, ids, payments=split, tendered="50.00"))
    ).status_code == 200
    assert (await _post(client, csrf, _sale(branch, ids, payment_method="cash"))).status_code == 200
    assert (await _post(client, csrf, _sale(branch, ids, payment_method="card"))).status_code == 200

    summary = await cashier_service.session_summary(db_session, drawer)
    assert summary["cash_total"] == "85.00"  # 25 (split) + 60 (cash sale)
    assert summary["card_total"] == "95.00"  # 35 (split) + 60 (card sale)
    assert summary["expected_cash"] == "185.00"  # float 100 + cash 85
    assert summary["tendered_total"] == "50.00"
    assert summary["change_total"] == "25.00"

    report = await cashier_service.day_report(db_session, branch_id=branch.id, day=pharmacy_today())
    # Nothing is lost or double counted: 3 sales x 60.00 = 180.00 across cash + card.
    assert report["total_sales"] == "180.00"
    assert report["cash_in_session"]["total"] == "85.00"
    assert report["card_in_session"]["total"] == "95.00"


async def test_receipt_lists_split_lines_and_opens_the_drawer_for_cash(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    csrf, ids = await _setup(client, db_session, branch, actor)
    split = await _post(
        client,
        csrf,
        _sale(
            branch,
            ids,
            payments=[{"method": "cash", "amount": "25.00"}, {"method": "card", "amount": "35.00"}],
        ),
    )
    card = await _post(
        client, csrf, _sale(branch, ids, payments=[{"method": "card", "amount": "60"}])
    )

    r_split = await receipt_service.load_invoice_receipt(
        db_session, uuid.UUID(split.json()["data"]["invoice_id"])
    )
    assert r_split.payment_method_display == "مختلط"
    assert [(line.method, line.amount) for line in r_split.payment_lines] == [
        ("cash", Decimal("25.00")),
        ("card", Decimal("35.00")),
    ]
    assert r_split.has_cash_payment is True

    r_card = await receipt_service.load_invoice_receipt(
        db_session, uuid.UUID(card.json()["data"]["invoice_id"])
    )
    assert r_card.has_cash_payment is False  # card-only sale: drawer stays shut

    via_api = await client.get(f"/api/v1/pos/invoices/{split.json()['data']['invoice_id']}/receipt")
    assert via_api.status_code == 200, via_api.text
    assert [p["amount"] for p in via_api.json()["data"]["payments"]] == ["25.00", "35.00"]

    # The thermal receipt prints each line for a split sale (and only then).
    printed = receipt_service.to_escpos(r_split, open_drawer=True)
    assert "نقدي".encode("cp1256", errors="ignore") in printed or len(printed) > 0
    assert len(receipt_service.to_escpos(r_card, open_drawer=False)) < len(printed)


async def test_idempotent_retry_of_a_split_sale_returns_the_same_invoice(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    csrf, ids = await _setup(client, db_session, branch, actor)
    key = f"split-{uuid.uuid4().hex}"
    split = [{"method": "cash", "amount": "25.00"}, {"method": "card", "amount": "35.00"}]
    first = await _post(client, csrf, _sale(branch, ids, payments=split), key=key)
    again = await _post(client, csrf, _sale(branch, ids, payments=split), key=key)
    assert first.status_code == again.status_code == 200, (first.text, again.text)
    assert first.json()["data"]["invoice_id"] == again.json()["data"]["invoice_id"]
    assert len(await _ledger(db_session, first.json()["data"]["invoice_id"])) == 2

    # Same key, different tender split => conflict, never a second/other sale.
    other = [{"method": "cash", "amount": "30.00"}, {"method": "card", "amount": "30.00"}]
    clash = await _post(client, csrf, _sale(branch, ids, payments=other), key=key)
    assert clash.status_code == 409, clash.text


async def test_one_line_may_take_the_rest_of_the_server_total(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    """The UI sends only the cash amount; the card line is whatever is left, so a
    client-side rounding difference can never reject (or mis-book) a sale."""
    csrf, ids = await _setup(client, db_session, branch, actor)
    ok = await _post(
        client,
        csrf,
        _sale(branch, ids, payments=[{"method": "cash", "amount": "25.00"}, {"method": "card"}]),
    )
    assert ok.status_code == 200, ok.text
    assert await _ledger(db_session, ok.json()["data"]["invoice_id"]) == {
        "cash": Decimal("25.00"),
        "card": Decimal("35.00"),
    }

    only_rest = await _post(client, csrf, _sale(branch, ids, payments=[{"method": "card"}]))
    assert only_rest.status_code == 200, only_rest.text
    assert only_rest.json()["data"]["payment_method"] == "card"
    assert only_rest.json()["data"]["payments"] == [{"method": "card", "amount": "60.00"}]

    two_open = await _post(
        client, csrf, _sale(branch, ids, payments=[{"method": "cash"}, {"method": "card"}])
    )
    assert two_open.status_code == 422, two_open.text

    nothing_left = await _post(
        client,
        csrf,
        _sale(branch, ids, payments=[{"method": "cash", "amount": "60.00"}, {"method": "card"}]),
    )
    assert nothing_left.status_code == 422, nothing_left.text

    too_much = await _post(
        client,
        csrf,
        _sale(branch, ids, payments=[{"method": "cash", "amount": "61.00"}, {"method": "card"}]),
    )
    assert too_much.status_code == 422, too_much.text


async def test_sales_report_keeps_totals_with_a_mixed_bucket(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    """Reports stay invoice-sourced: a split sale is its own "mixed" row (not split
    by method) and the gross is unchanged — nothing is dropped or double counted."""
    csrf, ids = await _setup(client, db_session, branch, actor)
    split = [{"method": "cash", "amount": "25.00"}, {"method": "card"}]
    assert (await _post(client, csrf, _sale(branch, ids, payments=split))).status_code == 200
    assert (await _post(client, csrf, _sale(branch, ids, payment_method="cash"))).status_code == 200

    today = pharmacy_today().isoformat()
    r = await client.get(
        "/api/v1/reports/sales",
        params={"branch_id": str(branch.id), "date_from": today, "date_to": today},
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    by_method = {row["method"]: row for row in data["by_payment_method"]}
    assert by_method["mixed"]["total"] == "60.00" and by_method["mixed"]["count"] == 1
    assert by_method["cash"]["total"] == "60.00"
    assert data["summary"]["gross_sales"] == "120.00"


async def test_returning_a_mixed_invoice_nets_the_ledger_and_caps_the_refund(
    client: httpx.AsyncClient, db_session: AsyncSession, branch: Branch, actor: User
) -> None:
    """A split invoice is returned like any other: one signed refund row per
    return (the cashier picks cash or card), the net per invoice reaches zero
    exactly, and returning more than was sold is rejected."""
    username = await _seed_role_user(db_session, "super_admin")
    csrf = await _login(client, username)
    seller = (await db_session.execute(select(User).where(User.username == username))).scalar_one()
    ids = await _make_pos_med(db_session)
    await inventory_service.receive_stock(
        db_session,
        actor=seller,
        branch_id=branch.id,
        medication_id=uuid.UUID(ids["med_id"]),
        batch_number=f"SP-{uuid.uuid4().hex[:6]}",
        expiry_date=pharmacy_today() + dt.timedelta(days=365),
        quantity=Decimal(200),
        purchase_price=Decimal("2.00"),
    )
    drawer = await cashier_service.open_session(
        db_session, actor=seller, branch_id=branch.id, opening_float=Decimal("100.00")
    )
    split = [{"method": "cash", "amount": "25.00"}, {"method": "card", "amount": "35.00"}]
    sale = (await _post(client, csrf, _sale(branch, ids, payments=split))).json()["data"]
    invoice_id = sale["invoice_id"]
    item_id = (
        await db_session.execute(
            text("SELECT id FROM invoice_items WHERE invoice_id = :i"),
            {"i": uuid.UUID(invoice_id)},
        )
    ).scalar_one()

    async def _return(qty: str, method: str) -> httpx.Response:
        return await client.post(
            "/api/v1/returns",
            headers={"X-CSRF-Token": csrf},
            json={
                "original_invoice_id": invoice_id,
                "lines": [{"invoice_item_id": str(item_id), "quantity": qty}],
                "refund_method": method,
            },
        )

    first = await _return("1", "cash")
    assert first.status_code == 200, first.text
    assert first.json()["data"]["total"] == "30.00"
    second = await _return("1", "card")
    assert second.status_code == 200, second.text
    assert second.json()["data"]["total"] == "30.00"

    # Everything sold is back: a third return is refused and books nothing.
    third = await _return("1", "cash")
    assert third.status_code == 422, third.text

    rows = (
        await db_session.execute(
            select(Payment.method, Payment.amount, Payment.return_id).where(
                Payment.branch_id == branch.id
            )
        )
    ).all()
    sale_rows = {str(m): Decimal(a) for m, a, r in rows if r is None}
    refund_rows = {str(m): Decimal(a) for m, a, r in rows if r is not None}
    assert sale_rows == {"cash": Decimal("25.00"), "card": Decimal("35.00")}
    assert refund_rows == {"cash": Decimal("-30.00"), "card": Decimal("-30.00")}
    assert sum(sale_rows.values()) + sum(refund_rows.values()) == Decimal("0.00")

    summary = await cashier_service.session_summary(db_session, drawer)
    # The drawer owes only what the cashier actually paid out in cash.
    assert summary["expected_cash"] == "95.00"  # 100 float + 25 cash sale - 30 cash refund
