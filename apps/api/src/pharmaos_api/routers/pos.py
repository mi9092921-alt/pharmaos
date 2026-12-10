"""POS endpoints (P1-M8 full point of sale · P1-M9 receipt printing).

Every endpoint carries a permission dependency (CLAUDE.md mandatory rule).
- /scan resolves an exact barcode OR a 2D GS1 DataMatrix (Egyptian packs) and
  returns ALL sellable packaging levels so the UI can switch units locally.
- /sale accepts explicit medication_id + packaging_id per line (unit switching
  and name-search lines) in addition to the plain-barcode skeleton shape.
- /invoices/{id}/receipt + /invoices/{id}/print serve the SAME composed receipt
  (receipt_service) as JSON for browser printing and as raw ESC/POS to the
  thermal printer — with the drawer pulse for cash sales.
"""

import asyncio
import contextlib
import logging
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.config import get_settings as get_app_settings
from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission, user_has_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import InvoiceItem, Medication, MedicationPackaging, User
from pharmaos_api.printing.capabilities import resolve_printer
from pharmaos_api.printing.escpos import render_receipt, send_raw
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import (
    catalog_service,
    customer_service,
    ddi_service,
    discount_service,
    inventory_service,
    receipt_service,
    sales_service,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/pos", tags=["pos"])


def _level_smallest_unit_factor(packaging: list[MedicationPackaging], level: int) -> Decimal | None:
    """Compute how many smallest units one unit of ``level`` contains."""
    factor = Decimal(1)
    for deeper in packaging:
        if deeper.level > level:
            if deeper.qty_in_parent is None:
                return None
            factor *= Decimal(deeper.qty_in_parent)
    return factor


@router.get("/search")
async def search_catalog(
    branch_id: uuid.UUID = Query(),
    search: str = Query(min_length=2, max_length=120),
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_permission("inventory.view")),
) -> dict[str, object]:
    """Name search for POS: catalog results overlaid with branch stock."""
    rows = await inventory_service.search_pos_catalog(session, branch_id=branch_id, search=search)
    return success_envelope(rows, meta={"page": 1, "total": len(rows), "per_page": len(rows)})


@router.get("/stock")
async def pos_stock(
    branch_id: uuid.UUID = Query(),
    medication_ids: list[uuid.UUID] = Query(default_factory=list),
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_permission("inventory.view")),
) -> dict[str, object]:
    """Sellable stock (in smallest unit) for the given branch and medications."""
    stock = await inventory_service.get_sellable_stock_map(
        session, branch_id=branch_id, medication_ids=medication_ids
    )
    return success_envelope({med_id: str(qty) for med_id, qty in stock.items()})


@router.get("/scan")
async def scan(
    barcode: str = Query(min_length=1, max_length=120),
    branch_id: uuid.UUID | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_permission("inventory.view")),
) -> dict[str, object]:
    """Barcode / GS1 lookup — the fastest POS path (target < 50ms).

    `levels` carries every sellable packaging level (box/strip/tablet) with its
    price and smallest-unit factor so the cart can switch units and check stock
    without another round-trip.
    `shelf_location` and `available_quantity` are branch-scoped extras (None
    when no branch is given) — the catalog stays the source of truth for the
    medication itself.
    """
    result = await sales_service.resolve_scan_code(session, barcode)
    packaging = await catalog_service.get_packaging(session, result.medication_id)
    shelf: str | None = None
    available_quantity: str | None = None
    if branch_id is not None:
        shelf = await inventory_service.get_shelf(
            session, branch_id=branch_id, medication_id=result.medication_id
        )
        stock_map = await inventory_service.get_sellable_stock_map(
            session, branch_id=branch_id, medication_ids=[result.medication_id]
        )
        available_quantity = str(stock_map[str(result.medication_id)])
    return success_envelope(
        {
            "medication_id": str(result.medication_id),
            "trade_name": result.trade_name,
            "trade_name_ar": result.trade_name_ar,
            "packaging_id": str(result.packaging_id),
            "packaging_name_ar": result.packaging_name_ar,
            "level": result.level,
            "selling_price": str(result.selling_price),
            "requires_prescription": result.requires_prescription,
            "controlled_substance": result.controlled_substance,
            "shelf_location": shelf,
            "available_quantity": available_quantity,
            "levels": [
                {
                    "id": str(p.id),
                    "level": p.level,
                    "name_ar": p.name_ar,
                    "selling_price": str(p.selling_price),
                    "is_default_sale": p.is_default_sale,
                    "smallest_unit_factor": (
                        str(factor)
                        if (factor := _level_smallest_unit_factor(packaging, p.level)) is not None
                        else None
                    ),
                }
                for p in packaging
                if p.is_sellable
            ],
        }
    )


class SaleLineIn(BaseModel):
    """barcode alone, barcode + packaging_id (unit switch), or
    medication_id + packaging_id (name-search line) — validated in the service."""

    barcode: str | None = Field(default=None, min_length=1, max_length=120)
    medication_id: uuid.UUID | None = None
    packaging_id: uuid.UUID | None = None
    quantity: Decimal = Field(gt=0, le=Decimal("100000"), decimal_places=3)
    # P2-M8: required when the resolved medication has requires_prescription=True.
    prescription_item_id: uuid.UUID | None = None


class PaymentLineIn(BaseModel):
    method: str = Field(pattern="^(cash|card|credit|store_credit)$")
    # Omit on (at most) one line to take the rest of the server-computed total.
    amount: Decimal | None = Field(default=None, gt=0, le=Decimal("10000000"))


class SaleIn(BaseModel):
    branch_id: uuid.UUID
    lines: list[SaleLineIn] = Field(min_length=1, max_length=200)
    # Single-method sale (legacy shape). Omit when sending `payments`.
    payment_method: str | None = Field(default=None, pattern="^(cash|card)$")
    # WAVE 2: split tender — one line per method; must add up to the sale total.
    payments: list[PaymentLineIn] | None = Field(default=None, min_length=1, max_length=4)
    # M10 — cash received from the customer (change persists on the invoice).
    tendered: Decimal | None = Field(default=None, ge=0, le=Decimal("10000000"))
    # P2-M3: 2D-scanned pack serials dispensed in this sale (EDA track & trace).
    serials: list[str] = Field(default_factory=list, max_length=1000)
    # P2-M5: optional customer for loyalty accrual + purchase history.
    customer_id: uuid.UUID | None = None
    # P2-M5 (review C3): loyalty points to redeem as a discount (needs customer_id).
    redeem_points: int = Field(default=0, ge=0, le=10_000_000)
    # Feature 2: a cashier-granted discount on this sale, in currency. The branch
    # setting max_discount_percent caps it; 0 (the schema default) allows none.
    manual_discount: Decimal | None = Field(default=None, ge=0, le=Decimal("10000000"))
    # DDI-M5: single-use acknowledgment token bound to check_hash.
    ddi_ack_token: str | None = Field(default=None, max_length=128)
    # F-004: client-generated retry key; a repeat returns the original invoice.
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=80)
    # The total the screen showed when the cashier took the money. The sale
    # carries no prices (the server prices at submit), so without this a price
    # that moved under a full cart posts silently and the difference only shows
    # up at the drawer count. Optional: a client that does not send it is
    # unaffected, and tendered-only cash sales still compare against `tendered`.
    expected_total: Decimal | None = Field(default=None, ge=0, le=Decimal("10000000"))
    # WAVE 2 / D-05: manual percentage discount off the gross total. Above the
    # caller's own authority it needs `discount_approval_token` from
    # POST /pos/discount-approval (never a password in the sale payload).
    discount_percent: Decimal | None = Field(default=None, gt=0, le=Decimal("100"))
    discount_approval_token: str | None = Field(default=None, max_length=128)


class DiscountApprovalIn(BaseModel):
    branch_id: uuid.UUID
    discount_percent: Decimal = Field(gt=0, le=Decimal("100"))
    approver_username: str = Field(min_length=1, max_length=100)
    approver_password: str = Field(min_length=1, max_length=256)


class DdiBasketItemIn(BaseModel):
    medication_id: str
    packaging_id: str
    quantity: Decimal = Field(gt=0, le=Decimal("100000"), decimal_places=3)


class DdiCheckIn(BaseModel):
    """Basket identifiers for the local offline DDI pre-check."""

    branch_id: uuid.UUID | None = None
    basket_items: list[DdiBasketItemIn] = Field(default_factory=list, max_length=200)
    medication_ids: list[str] = Field(default_factory=list, max_length=200)
    ingredient_ids: list[str] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def require_basket(self) -> "DdiCheckIn":
        if not self.medication_ids and not self.ingredient_ids and not self.basket_items:
            raise ValueError(
                "At least one medication_id, ingredient_id, or basket_item is required."
            )
        return self


class DdiAckIn(BaseModel):
    branch_id: uuid.UUID
    fingerprint_kind: str = Field(pattern="^(full_check|basket_only)$")
    fingerprint: str = Field(min_length=64, max_length=64)
    kind: str = Field(pattern="^(alerts_ack|check_skipped)$")
    highest_severity: str | None = None
    decisions: list[dict[str, object]] = Field(default_factory=list, max_length=200)
    dataset_version: str | None = None


@router.post("/ddi-check")
async def check_drug_interactions(
    body: DdiCheckIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("sales.create")),
) -> dict[str, object]:
    """Run the local offline DDI check before completing a basket.

    Only approved interactions can populate ``alerts``. Candidate evidence is
    returned separately as ``review_required`` and never becomes a clinical
    warning. Unknown mappings are incomplete, not a negative result.
    """
    enforce_csrf(request)
    settings = get_app_settings()
    raw_med_ids = body.medication_ids or [item.medication_id for item in body.basket_items]
    database_medication_ids: list[uuid.UUID] = []
    fixture_medication_ids: list[str] = []
    for medication_id_text in raw_med_ids:
        try:
            database_medication_ids.append(uuid.UUID(medication_id_text))
        except ValueError:
            fixture_medication_ids.append(medication_id_text)
    reviewed_mappings = await ddi_service.load_reviewed_medication_ingredients(
        session, database_medication_ids
    )
    mapped_medication_ids = set(reviewed_mappings)
    ingredient_ids = list(body.ingredient_ids)
    unresolved_database_mappings: list[str] = []
    for medication_uuid in database_medication_ids:
        mapped = reviewed_mappings.get(medication_uuid)
        if mapped:
            ingredient_ids.extend(mapped)
        else:
            unresolved_database_mappings.append(str(medication_uuid))

    # Acceptance mode can bridge a POS medication to an ingredient using only
    # an exact local catalog name. This is deliberately not a production
    # clinical mapping: it never creates a DB approval row, never uses fuzzy
    # matching, and the sale endpoint remains independent/non-blocking.
    test_resolved_medication_ids: list[str] = []
    if settings.ddi_test_mode and database_medication_ids:
        unresolved_ids = [
            medication_uuid
            for medication_uuid in database_medication_ids
            if medication_uuid not in mapped_medication_ids
        ]
        if unresolved_ids:
            medications = list(
                (
                    await session.execute(
                        select(Medication).where(
                            Medication.id.in_(unresolved_ids),
                            Medication.is_deleted.is_(False),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for medication in medications:
                names = [
                    value
                    for value in (
                        medication.scientific_name,
                        medication.trade_name,
                        medication.trade_name_ar,
                    )
                    if isinstance(value, str) and value.strip()
                ]
                resolved = ddi_service.resolve_ingredient_names(
                    settings.ddi_dataset_dir or None, names
                )
                if resolved:
                    ingredient_ids.extend(resolved)
                    medication_id_text = str(medication.id)
                    test_resolved_medication_ids.append(medication_id_text)
                    unresolved_database_mappings = [
                        value
                        for value in unresolved_database_mappings
                        if value != medication_id_text
                    ]
    result = ddi_service.check_basket(
        settings.ddi_dataset_dir or None,
        medication_ids=[*fixture_medication_ids, *unresolved_database_mappings],
        ingredient_ids=ingredient_ids,
        source_medication_ids=raw_med_ids,
        allow_test_warnings=settings.ddi_test_mode,
        branch_id=body.branch_id,
        basket_items=[
            (item.medication_id, item.packaging_id, item.quantity) for item in body.basket_items
        ],
    )
    result["mapped_medication_ids"] = [
        str(medication_id) for medication_id in sorted(mapped_medication_ids)
    ]
    result["test_resolved_medication_ids"] = test_resolved_medication_ids
    unidentified = result.get("unidentified")
    if isinstance(unidentified, list) and unidentified:
        med_uuids: list[uuid.UUID] = []
        for entry in unidentified:
            if isinstance(entry, dict) and entry.get("kind") == "medication":
                with contextlib.suppress(ValueError):
                    med_uuids.append(uuid.UUID(str(entry.get("id", ""))))
        if med_uuids:
            med_rows = (
                await session.execute(
                    select(Medication.id, Medication.trade_name_ar, Medication.trade_name).where(
                        Medication.id.in_(med_uuids),
                        Medication.is_deleted.is_(False),
                    )
                )
            ).all()
            names_by_id = {str(mid): (ar or en) for mid, ar, en in med_rows}
            for entry in unidentified:
                if isinstance(entry, dict) and entry.get("kind") == "medication":
                    med_name = names_by_id.get(str(entry.get("id", "")))
                    if med_name:
                        entry["name"] = med_name
    if result.get("alerts"):
        await ddi_service.record_ddi_audit(
            session,
            event_type="DDI_ALERTS_SHOWN",
            branch_id=body.branch_id,
            actor_id=current_user.id,
            fingerprint=result.get("check_hash"),
            dataset_version=result.get("dataset_version"),
            payload={
                "alerts_count": len(result["alerts"]),
                "highest_severity": ddi_service.highest_severity(result["alerts"]),
            },
        )
        await session.commit()
    return success_envelope(result)


@router.get("/ddi-override-reasons")
async def get_ddi_override_reasons(
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_permission("sales.create")),
) -> dict[str, object]:
    """List active coded override reasons for the POS DDI confirmation modal."""
    reasons = await ddi_service.list_override_reasons(session)
    return success_envelope({"reasons": reasons})


@router.post("/ddi-ack")
async def acknowledge_ddi_fast(
    body: DdiAckIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("sales.create")),
) -> dict[str, object]:
    """Fast acknowledgment path for moderate/minor alerts or check_skipped (§ 4.5)."""
    enforce_csrf(request)
    has_ack = await user_has_permission(session, current_user, "ddi.acknowledge")
    if body.kind == "alerts_ack" and ddi_service.requires_reauth(
        body.highest_severity, has_ack_permission=has_ack
    ):
        raise ApiError(ErrorCode.DDI_PERMISSION_DENIED, 403)
    if body.kind == "alerts_ack" and not has_ack:
        raise ApiError(ErrorCode.DDI_PERMISSION_DENIED, 403)
    ack = await ddi_service.issue_ack_token(
        session,
        branch_id=body.branch_id,
        session_user_id=current_user.id,
        issued_by=current_user.id,
        fingerprint_kind=body.fingerprint_kind,
        fingerprint=body.fingerprint,
        kind=body.kind,
        decisions=body.decisions,
        dataset_version=body.dataset_version,
    )
    await session.commit()
    return success_envelope(ack)


@router.post("/discount-approval")
async def issue_discount_approval(
    body: DiscountApprovalIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("sales.create")),
) -> dict[str, object]:
    """A manager authorises ONE discount for the requesting cashier (single-use,
    10 minutes, bound to branch + requester + exact percent). The manager's password
    is verified here and never stored or logged."""
    enforce_csrf(request)
    result = await discount_service.issue_approval(
        session,
        requester=current_user,
        branch_id=body.branch_id,
        percent=body.discount_percent,
        approver_username=body.approver_username,
        approver_password=body.approver_password,
    )
    return success_envelope(result)


@router.post("/sale")
async def create_sale(
    body: SaleIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("sales.create")),
) -> dict[str, object]:
    """Complete a sale: FEFO batch deduction + movements + invoice, atomically."""
    enforce_csrf(request)
    # F-004: the body field is length-validated by SaleIn; the header is not, so apply
    # the same 8..80 rule here (an over-long key would hit VARCHAR(80) as a DB error).
    raw_idem_key = body.idempotency_key or request.headers.get("idempotency-key")
    idem_key = raw_idem_key.strip() if raw_idem_key is not None else None
    if idem_key is not None and not 8 <= len(idem_key) <= 80:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid Idempotency-Key.")
    if body.payments is not None and body.payment_method is not None:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="Send either payment_method or payments, not both.",
        )
    try:
        invoice = await sales_service.create_sale(
            session,
            branch_id=body.branch_id,
            lines=[
                sales_service.SaleLine(
                    quantity=x.quantity,
                    barcode=x.barcode,
                    medication_id=x.medication_id,
                    packaging_id=x.packaging_id,
                    prescription_item_id=x.prescription_item_id,
                )
                for x in body.lines
            ],
            cashier=current_user,
            payment_method=body.payment_method or "cash",
            payments=(
                [sales_service.PaymentLine(method=p.method, amount=p.amount) for p in body.payments]
                if body.payments is not None
                else None
            ),
            tendered=body.tendered,
            expected_total=body.expected_total,
            serials=body.serials,
            customer_id=body.customer_id,
            redeem_points=body.redeem_points,
            manual_discount=body.manual_discount,
            ddi_ack_token=body.ddi_ack_token,
            idempotency_key=idem_key,
            discount_percent=body.discount_percent,
            discount_approval_token=body.discount_approval_token,
        )
    except DBAPIError as exc:
        # Wave 1 §1: PostgreSQL dying mid-sale (terminated backend, cluster
        # restart, disk error) discards the open transaction with the
        # connection, so nothing partial is ever recorded. The cashier must see
        # a clean, retryable failure — never a 200 for a sale that was not
        # committed, and never a raw stack trace.
        raise ApiError(ErrorCode.DB_UNAVAILABLE, 503) from exc
    items = (
        (await session.execute(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id)))
        .scalars()
        .all()
    )
    return success_envelope(
        {
            "invoice_id": str(invoice.id),
            "invoice_number": invoice.invoice_number,
            "currency_code": invoice.currency_code,
            "subtotal": str(invoice.subtotal),
            "discount_amount": str(invoice.discount_amount),
            "tax_amount": str(invoice.tax_amount),
            "total": str(invoice.total),
            "points_redeemed": body.redeem_points if invoice.customer_id is not None else 0,
            "payment_method": invoice.payment_method,
            "payments": [
                {"method": line.method, "amount": str(line.amount)}
                for line in await receipt_service.load_payment_lines(session, invoice.id)
            ],
            "tendered_amount": (
                str(invoice.tendered_amount) if invoice.tendered_amount is not None else None
            ),
            "change_amount": (
                str(invoice.change_amount) if invoice.change_amount is not None else None
            ),
            "cash_session_id": (
                str(invoice.cash_session_id) if invoice.cash_session_id is not None else None
            ),
            "customer_id": str(invoice.customer_id) if invoice.customer_id is not None else None,
            "points_earned": (
                customer_service.points_for_amount(invoice.total)
                if invoice.customer_id is not None
                else None
            ),
            "items": [
                {
                    "medication_id": str(item.medication_id),
                    "batch_id": str(item.batch_id),
                    "quantity": str(item.quantity),
                    "qty_smallest": str(item.qty_smallest),
                    "line_total": str(item.line_total),
                }
                for item in items
            ],
        }
    )


# ------------------------- receipt printing (P1-M9) -------------------------


def _receipt_json(r: receipt_service.InvoiceReceipt, *, thermal_ready: bool) -> dict[str, object]:
    return {
        "invoice_id": str(r.invoice_id),
        "invoice_number": r.invoice_number,
        "created_at": r.created_at.isoformat(),
        "created_at_display": r.created_at.strftime("%Y-%m-%d %H:%M"),
        "payment_method": r.payment_method,
        "payment_method_display": r.payment_method_display,
        "payments": [
            {"method": line.method, "display": line.display, "amount": str(line.amount)}
            for line in r.payment_lines
        ],
        "currency_code": r.currency_code,
        "currency_symbol": r.currency_symbol,
        "subtotal": str(r.subtotal),
        "discount": str(r.discount),
        "tax": str(r.tax),
        "total": str(r.total),
        "tendered_amount": str(r.tendered) if r.tendered is not None else None,
        "change_amount": str(r.change_due) if r.change_due is not None else None,
        "branch_name": r.branch_name,
        "pharmacy_name": r.pharmacy_name,
        "address": r.address,
        "phone": r.phone,
        "license_number": r.license_number,
        "tax_registration_no": r.tax_registration_no,
        "thank_you_message": r.thank_you_message,
        "return_policy": r.return_policy,
        "paper_size": r.paper_size,
        "show_qr_code": r.show_qr_code,
        "show_pharmacist_signature": r.show_pharmacist_signature,
        "qr_content": r.qr_content,
        "eta_uuid": r.eta_uuid,
        "ereceipt_state": r.ereceipt_state,
        "thermal_ready": thermal_ready,
        "lines": [
            {
                "name": line.name,
                "unit_name": line.unit_name,
                "quantity": str(line.quantity),
                "unit_price": str(line.unit_price),
                "line_total": str(line.line_total),
            }
            for line in r.lines
        ],
    }


@router.get("/invoices/{invoice_id}/receipt")
async def invoice_receipt(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_permission("sales.view")),
) -> dict[str, object]:
    """Composed receipt as JSON — feeds the browser-print fallback and previews.

    `thermal_ready` tells the POS whether a direct ESC/POS print can succeed
    (80mm paper + a configured printer) without attempting one.
    """
    receipt = await receipt_service.load_invoice_receipt(session, invoice_id)
    cfg = get_app_settings()
    thermal_ready = receipt.paper_size == receipt_service.THERMAL_PAPER and bool(cfg.printer_host)
    return success_envelope(_receipt_json(receipt, thermal_ready=thermal_ready))


class PrintIn(BaseModel):
    """Optional overrides. printer_host/port default to the device .env config;
    open_drawer defaults to "the sale has a cash line" (the drawer opens only
    when cash actually changes hands — not for card-only sales or reprints)."""

    printer_host: str | None = Field(default=None, min_length=1, max_length=255)
    printer_port: int | None = Field(default=None, ge=1, le=65535)
    open_drawer: bool | None = None


@router.post("/invoices/{invoice_id}/print")
async def print_invoice(
    invoice_id: uuid.UUID,
    body: PrintIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_permission("sales.create")),
) -> dict[str, object]:
    """Print the invoice receipt to the ESC/POS printer (+ drawer pulse for cash).

    Thermal printing requires the branch paper size to be 80mm (E-PRN-003
    otherwise — the UI falls back to browser printing for A4/A5). The network
    send runs in a worker thread so the event loop never blocks on the socket.
    """
    enforce_csrf(request)
    receipt = await receipt_service.load_invoice_receipt(session, invoice_id)
    if receipt.paper_size != receipt_service.THERMAL_PAPER:
        raise ApiError(ErrorCode.PAPER_NOT_THERMAL, 409)

    cfg = get_app_settings()
    host = body.printer_host or cfg.printer_host
    if not host:
        raise ApiError(ErrorCode.PRINTER_NOT_CONFIGURED, 409)
    # Hardening (M11): a configured PRODUCTION device prints only to ITS printer —
    # a request-supplied host would otherwise be a LAN port-probe oracle
    # (E-PRN-002 vs. success reveals open ports to any sales.create holder).
    # Unconfigured devices keep the override for first-time setup/diagnostics.
    if (
        cfg.is_production
        and cfg.printer_host
        and body.printer_host
        and body.printer_host != cfg.printer_host
    ):
        raise ApiError(
            ErrorCode.VALIDATION_FAILED, 422, message="Printer host is fixed on this device."
        )
    port = body.printer_port or cfg.printer_port

    open_drawer = body.open_drawer if body.open_drawer is not None else receipt.has_cash_payment
    # Render through render_receipt, not build_receipt: the rendered object is
    # the only place the missing-glyph report survives. A drug name carrying a
    # codepoint the glyph table lacks is drawn as a visible box, so the sale and
    # the print both still succeed, but the counter has to be told, or the box
    # reaches the customer with nobody noticing.
    rendered = render_receipt(
        receipt_service.to_receipt_data(receipt),
        open_drawer=open_drawer,
        printer=resolve_printer(cfg.printer_model),
    )
    payload = rendered.payload
    missing_glyphs = [hex(codepoint) for codepoint in sorted(rendered.unsupported)]
    if missing_glyphs:
        logger.warning(
            "receipt for invoice %s printed with %d unsupported glyph(s): %s",
            invoice_id,
            len(missing_glyphs),
            ", ".join(missing_glyphs),
        )
    try:
        await asyncio.to_thread(
            send_raw, payload, host=host, port=port, timeout=cfg.printer_timeout_seconds
        )
    except OSError as exc:
        raise ApiError(ErrorCode.PRINTER_UNREACHABLE, 503) from exc
    return success_envelope(
        {
            "printed": True,
            "drawer": open_drawer,
            "bytes": len(payload),
            "missing_glyphs": missing_glyphs,
        }
    )
