"""Independent pass 2's findings on the r4 tree, pinned before the fix.

1. The web ACCESS path rejected only an exact ``aud == "pharmaos-mobile"``.
   Any other spelling of that audience sailed through as a web bearer.
2. The restore gate let a non-numeric ``postgres_major`` raise a raw ValueError
   and parsed a garbage ``schema_version`` as 0, which is always "not newer" and
   therefore accepted.
3/4. The name_key SQL side strips fewer characters than Python's ``strip()``, and
   the trigger only filled a NULL key, so a raw UPDATE kept the old key.
"""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.medication_names import STRIPPED_WHITESPACE, medication_name_key
from pharmaos_api.models import Branch, Medication, User
from pharmaos_api.security.jwt import create_token
from pharmaos_api.services import backup_service
from pharmaos_api.services.backup_service import BackupIncompatibleError
from pharmaos_api.timeutil import pharmacy_today


# --------------------------------------------------------------------------
# 1. the web access path must refuse ANY audience
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "audience",
    [
        "pharmaos-mobile ",
        ["pharmaos-mobile"],
        "PHARMAOS-MOBILE",
        "pharmaos-mobile-x",
        "something-else",
    ],
)
async def test_an_access_token_with_any_audience_is_not_a_web_token(
    client, db_session: AsyncSession, seeded_user: dict[str, str], audience: object
) -> None:
    user = (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()
    if isinstance(audience, list):
        token = create_token(
            user_id=user.id,
            token_version=user.token_version,
            token_type="access",
            role_code="super_admin",
            extra_claims={"aud": audience},
        )
    else:
        token = create_token(
            user_id=user.id,
            token_version=user.token_version,
            token_type="access",
            role_code="super_admin",
            audience=audience,
        )
    r = await client.get("/api/v1/branches", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.text


async def test_a_plain_web_access_token_still_works(
    client, db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    user = (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()
    token = create_token(
        user_id=user.id,
        token_version=user.token_version,
        token_type="access",
        role_code="super_admin",
    )
    r = await client.get("/api/v1/branches", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text


async def test_a_cashier_gets_the_permission_refusal_before_any_amount_detail(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    """Item 8: with the total check first, 422-vs-403 told an unprivileged caller
    where the sale total was. The refusal must be the first thing they hit, and
    it must not carry a number."""
    import datetime as dt

    from pharmaos_api.errors import ApiError, ErrorCode
    from pharmaos_api.models import Medication, MedicationPackaging, Role
    from pharmaos_api.services import inventory_service, sales_service
    from pharmaos_api.services.sales_service import SaleLine

    role = (await db_session.execute(select(Role).where(Role.code == "cashier"))).scalar_one()
    cashier = User(
        username=f"cashier_{uuid.uuid4().hex[:8]}",
        full_name="كاشير",
        password_hash="x",
        role_id=role.id,
    )
    db_session.add(cashier)
    branch = Branch(name=f"مراجعة {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(branch)
    await db_session.commit()

    unit_id = (
        await db_session.execute(
            text(
                "INSERT INTO units (name_ar) VALUES ('علبة') "
                "ON CONFLICT (name_ar) DO UPDATE SET name_ar=EXCLUDED.name_ar RETURNING id"
            )
        )
    ).scalar_one()
    await db_session.commit()
    med = Medication(trade_name=f"Perm {uuid.uuid4().hex[:6]}", trade_name_ar="صنف")
    db_session.add(med)
    await db_session.flush()
    box = MedicationPackaging(
        medication_id=med.id,
        level=1,
        unit_id=unit_id,
        name_ar="علبة",
        qty_in_parent=None,
        selling_price=Decimal("114.00"),
        is_default_sale=True,
    )
    db_session.add(box)
    await db_session.flush()
    barcode = f"627{uuid.uuid4().int % 10**10:010d}"
    from pharmaos_api.models import MedicationBarcode

    db_session.add(MedicationBarcode(medication_id=med.id, packaging_id=box.id, barcode=barcode))
    await db_session.commit()
    admin = (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()
    await inventory_service.receive_stock(
        db_session,
        actor=admin,
        branch_id=branch.id,
        medication_id=med.id,
        batch_number=f"B-{uuid.uuid4().hex[:6]}",
        expiry_date=pharmacy_today() + dt.timedelta(days=365),
        quantity=Decimal("5"),
        purchase_price=Decimal("1.00"),
    )

    # An amount ABOVE the 114.00 gross: the old order answered 422 with the total
    # in the message before the permission was ever consulted.
    with pytest.raises(ApiError) as raised:
        await sales_service.create_sale(
            db_session,
            branch_id=branch.id,
            lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
            cashier=cashier,
            manual_discount=Decimal("500.00"),
        )
    assert raised.value.code == ErrorCode.PERMISSION_DENIED
    body = str(raised.value)
    assert "114" not in body and "500" not in body and "22.80" not in body


async def test_a_dirty_header_row_still_refunds_exactly_what_was_paid(
    db_session: AsyncSession, seeded_user: dict[str, str]
) -> None:
    """Item 6: migration 000300 lists (and does not repair) rows whose stored
    subtotal disagrees with their line items. On such a row the header formula
    refunded short; the ratio must be measured against the LINE rows."""
    import datetime as dt

    from pharmaos_api.models import (
        Invoice,
        InvoiceItem,
        Medication,
        MedicationBarcode,
        MedicationPackaging,
    )
    from pharmaos_api.services import (
        config_service,
        inventory_service,
        return_service,
        sales_service,
    )
    from pharmaos_api.services.return_service import ReturnLine
    from pharmaos_api.services.sales_service import SaleLine

    admin = (
        await db_session.execute(select(User).where(User.username == seeded_user["username"]))
    ).scalar_one()
    branch = Branch(name=f"مراجعة {uuid.uuid4().hex[:6]}", country_code="EG", currency_code="EGP")
    db_session.add(branch)
    await db_session.commit()
    unit_id = (
        await db_session.execute(
            text(
                "INSERT INTO units (name_ar) VALUES ('علبة') "
                "ON CONFLICT (name_ar) DO UPDATE SET name_ar=EXCLUDED.name_ar RETURNING id"
            )
        )
    ).scalar_one()
    await db_session.commit()
    med = Medication(trade_name=f"Dirty {uuid.uuid4().hex[:6]}", trade_name_ar="صنف")
    db_session.add(med)
    await db_session.flush()
    box = MedicationPackaging(
        medication_id=med.id,
        level=1,
        unit_id=unit_id,
        name_ar="علبة",
        qty_in_parent=None,
        selling_price=Decimal("114.00"),
        is_default_sale=True,
    )
    db_session.add(box)
    await db_session.flush()
    barcode = f"628{uuid.uuid4().int % 10**10:010d}"
    db_session.add(MedicationBarcode(medication_id=med.id, packaging_id=box.id, barcode=barcode))
    await db_session.commit()
    await inventory_service.receive_stock(
        db_session,
        actor=admin,
        branch_id=branch.id,
        medication_id=med.id,
        batch_number=f"B-{uuid.uuid4().hex[:6]}",
        expiry_date=pharmacy_today() + dt.timedelta(days=365),
        quantity=Decimal("5"),
        purchase_price=Decimal("1.00"),
    )
    await config_service.upsert_settings(
        db_session,
        actor=admin,
        branch_id=branch.id,
        values={"pharmacy_name": "صيدلية", "max_discount_percent": Decimal("20")},
    )
    invoice = await sales_service.create_sale(
        db_session,
        branch_id=branch.id,
        lines=[SaleLine(quantity=Decimal(1), barcode=barcode)],
        cashier=admin,
        manual_discount=Decimal("11.40"),
    )
    assert invoice.total == Decimal("102.60")

    # Simulate the legacy split 000300 reports: header keeps the pre-discount
    # subtotal and tax while the line rows are net. Triggers are bypassed for the
    # write, exactly as rows written before the invariant existed were.
    await db_session.execute(text("SET LOCAL session_replication_role = replica"))
    await db_session.execute(
        text("UPDATE invoices SET subtotal = :s, tax_amount = :t WHERE id = :i"),
        {"s": Decimal("100.00"), "t": Decimal("14.00"), "i": invoice.id},
    )
    await db_session.execute(text("SET LOCAL session_replication_role = origin"))
    await db_session.commit()
    dirty = (
        await db_session.execute(
            select(Invoice)
            .where(Invoice.id == invoice.id)
            .execution_options(populate_existing=True)  # the raw UPDATE bypassed the ORM
        )
    ).scalar_one()
    assert dirty.subtotal + dirty.tax_amount != dirty.total  # the dirty row is real

    item = (
        await db_session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id))
    ).scalar_one()
    credit = await return_service.create_return(
        db_session,
        actor=admin,
        original_invoice_id=invoice.id,
        lines=[ReturnLine(invoice_item_id=item.id, quantity=item.quantity)],
    )
    assert credit.total == invoice.total


# --------------------------------------------------------------------------
# 2. the restore gate fails closed, with its own error, on garbage metadata
# --------------------------------------------------------------------------
def test_a_non_numeric_postgres_major_is_a_clean_refusal() -> None:
    with pytest.raises(BackupIncompatibleError):
        backup_service._check_compatibility({"postgres_major": "17abc"}, our_pg_major=17)


def test_a_garbage_schema_version_is_a_clean_refusal() -> None:
    with pytest.raises(BackupIncompatibleError):
        backup_service._check_compatibility({"schema_version": "not-a-version"}, our_pg_major=17)


def test_a_missing_schema_version_is_a_clean_refusal() -> None:
    with pytest.raises(BackupIncompatibleError):
        backup_service._check_compatibility({"postgres_major": 17}, our_pg_major=17)


def test_an_empty_schema_version_is_a_clean_refusal() -> None:
    with pytest.raises(BackupIncompatibleError):
        backup_service._check_compatibility(
            {"postgres_major": 17, "schema_version": ""}, our_pg_major=17
        )


def test_a_null_schema_version_is_a_clean_refusal() -> None:
    with pytest.raises(BackupIncompatibleError):
        backup_service._check_compatibility(
            {"postgres_major": 17, "schema_version": None}, our_pg_major=17
        )


def test_a_whitespace_only_schema_version_keeps_its_own_refusal() -> None:
    """Unchanged behaviour: whitespace is still "unreadable", not "missing"."""
    with pytest.raises(BackupIncompatibleError) as raised:
        backup_service._check_compatibility(
            {"postgres_major": 17, "schema_version": "   "}, our_pg_major=17
        )
    assert "unreadable" in str(raised.value)


def test_a_matching_backup_still_passes_the_gate() -> None:
    backup_service._check_compatibility(
        {"postgres_major": 17, "schema_version": backup_service.SUPPORTED_SCHEMA_VERSION},
        our_pg_major=17,
    )


# --------------------------------------------------------------------------
# 3/4. the SQL key and the Python key agree; the trigger recomputes
# --------------------------------------------------------------------------
_WHITESPACE_SAMPLES = [
    "\u2003Em Space",  # EM SPACE
    "\u3000Ideographic",  # IDEOGRAPHIC SPACE
    "\u2009Thin",  # THIN SPACE
    "\u202fNarrow Nbsp",  # NARROW NO-BREAK SPACE
    "\u0085Next Line",  # NEL
    "\x1fUnit Sep",  # INFORMATION SEPARATOR ONE
    "\u00a0Nbsp",
    "\tTabbed",
]


@pytest.mark.parametrize("sample", _WHITESPACE_SAMPLES)
async def test_the_sql_key_matches_the_python_key(db_session: AsyncSession, sample: str) -> None:
    sql_key = (
        await db_session.execute(text("SELECT medication_name_key_sql(:v)"), {"v": sample})
    ).scalar_one()
    assert sql_key == medication_name_key(sample)


async def test_every_stripped_character_agrees_between_sql_and_python(
    db_session: AsyncSession,
) -> None:
    """The drift guard: the SQL strip set and Python's must be the same set."""
    assert STRIPPED_WHITESPACE, "the constant must list the characters"
    for ch in STRIPPED_WHITESPACE:
        sample = f"{ch}Drift {ord(ch)}"
        sql_key = (
            await db_session.execute(text("SELECT medication_name_key_sql(:v)"), {"v": sample})
        ).scalar_one()
        assert sql_key == medication_name_key(sample), f"U+{ord(ch):04X} disagrees"


async def test_the_sql_strip_set_holds_nothing_the_python_constant_does_not(
    db_session: AsyncSession,
) -> None:
    """Drift guard: the SQL strip set and Python's must agree, in both directions.

    The loop above proves every character Python strips is stripped by SQL. It says
    nothing about the reverse - a character the SQL function strips that Python does
    not - so the two sets can drift apart that way without a red test. This closes
    that side: it sweeps a range of candidates through the function, collects the
    code points the function actually strips, and fails if any of them is outside
    ``STRIPPED_WHITESPACE``, naming it.

    This is a guard on the current pair of implementations, not evidence about an
    earlier one. A body whose strip set is narrower than Python's passes here, and so
    does a body that only became wrong on an older server major: on PostgreSQL 17
    ``E'\\v'`` is vertical tab, so 20261208000800's set is a subset of Python's and
    this test passes on it. On 16 and below that same line held the letter v, and
    there this test reports U+0076 - which is how the assertion was shown not to be
    vacuous.
    """
    rows = await db_session.execute(
        text(
            "WITH candidates AS ("
            " SELECT generate_series(1, 591) AS cp"  # U+0001 .. U+024F
            " UNION ALL SELECT generate_series(8192, 8207)"  # EN QUAD .. HAIR SPACE
            " UNION ALL SELECT generate_series(8232, 8239)"  # LINE SEP .. NNBSP
            " UNION ALL SELECT 5760"  # OGHAM SPACE MARK
            " UNION ALL SELECT 8287"  # MEDIUM MATHEMATICAL SPACE
            " UNION ALL SELECT 12288"  # IDEOGRAPHIC SPACE
            " UNION ALL SELECT 65279"  # ZERO WIDTH NO-BREAK SPACE
            ") SELECT cp FROM candidates"
            " WHERE medication_name_key_sql(chr(cp) || 'Drift')"
            " = medication_name_key_sql('Drift')"
            " OR medication_name_key_sql('Drift' || chr(cp))"
            " = medication_name_key_sql('Drift')"
            " ORDER BY cp"
        )
    )
    stripped_by_sql = {int(cp) for (cp,) in rows}
    allowed = {ord(ch) for ch in STRIPPED_WHITESPACE}
    extra = sorted(stripped_by_sql - allowed)
    if extra:
        named = ", ".join(f"U+{cp:04X}" for cp in extra)
        raise AssertionError(f"the SQL name key strips characters Python does not: {named}")


async def test_a_raw_insert_of_a_unicode_space_name_collides_with_the_app_name(
    db_session: AsyncSession,
) -> None:
    visible = f"Collide {uuid.uuid4().hex[:6]}"
    med = Medication(trade_name=visible, trade_name_ar="صنف")
    db_session.add(med)
    await db_session.commit()

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text("INSERT INTO medications (trade_name, trade_name_ar) " "VALUES (:v, 'صنف')"),
            {"v": "\u2003" + visible},
        )
    await db_session.rollback()


async def test_a_raw_update_of_trade_name_recomputes_the_key(
    db_session: AsyncSession,
) -> None:
    first = f"Before {uuid.uuid4().hex[:6]}"
    second = f"After {uuid.uuid4().hex[:6]}"
    med = Medication(trade_name=first, trade_name_ar="صنف")
    db_session.add(med)
    await db_session.commit()

    await db_session.execute(
        text("UPDATE medications SET trade_name = :v WHERE id = :i"),
        {"v": second, "i": med.id},
    )
    await db_session.commit()
    key = (
        await db_session.execute(
            text("SELECT name_key FROM medications WHERE id = :i"), {"i": med.id}
        )
    ).scalar_one()
    assert key == medication_name_key(second)
