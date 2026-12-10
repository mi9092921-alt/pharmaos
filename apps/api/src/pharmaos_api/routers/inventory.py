"""Inventory endpoints (P1-M7): stock-on-hand, batches, receiving, adjustments,
batch status (quarantine/recall), minimal suppliers, and the derived-cache
integrity view.

Permission tiers per the CLAUDE.md matrix:
  view    = inventory.view (all roles)
  receive = inventory.purchase (super_admin, branch_manager)
  adjust / quarantine / rebuild = inventory.adjust (super_admin, branch_manager,
            pharmacist)
Mutations enforce CSRF; lists are paginated (<=100). Batches remain the ONLY
quantity truth — every mutation flows through inventory_service so a movement is
written and the derived cache stays in the same transaction.
"""

import datetime as dt
import io
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.branch_access import request_scope
from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission, user_has_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import MedicationBatch, User
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import inventory_service as svc
from pharmaos_api.services import pack_serial_service
from pharmaos_api.services.financial_redaction import (
    FINANCIAL_PERMISSION,
    can_see_financial,
    redact_fields,
)
from pharmaos_api.uploads import read_capped

router = APIRouter(prefix="/api/v1", tags=["inventory"])

_view = Depends(require_permission("inventory.view"))
_receive = Depends(require_permission("inventory.purchase"))
_adjust = Depends(require_permission("inventory.adjust"))
_edit = Depends(require_permission("inventory.edit"))
# Decision D53: cost, purchase price and margin are financial data on every
# channel. An action that WRITES a purchase price is behind the same permission
# as reading one — the role that sets cost is the role that answers for margin.
_financial = Depends(require_permission(FINANCIAL_PERMISSION))

# The money fields these payloads carry. The rule that decides who may see them
# lives in services/financial_redaction.py; this is only the list of names this
# module's own responses use, so a cashier still gets stock without cost.
_COST_FIELDS = frozenset(
    {
        "purchase_price",
        "cost",
        "margin",
        "value",
        "total_value",
        "sellable_value",
        "locked_value",
        "expired_value",
    }
)


def hide_cost_fields(
    payload: object, *, can_fin: bool, extra_fields: tuple[str, ...] = ()
) -> object:
    """Blank every money field on a delivered payload for a caller without the
    financial permission (decision D53). Delegates the blanking itself to the
    shared `redact_fields`; nested dicts and lists are walked so one call covers
    a report's rows and its totals alike."""
    if can_fin:
        return payload
    money = _COST_FIELDS | set(extra_fields)
    if isinstance(payload, dict):
        present = tuple(key for key in payload if key in money)
        redacted = (
            redact_fields(payload, fields=present, can_see_financial=False)
            if present
            else dict(payload)
        )
        return {
            key: (
                value
                if key in money
                else hide_cost_fields(value, can_fin=False, extra_fields=extra_fields)
            )
            for key, value in (redacted if redacted is not None else payload).items()
        }
    if isinstance(payload, list):
        return [
            hide_cost_fields(item, can_fin=False, extra_fields=extra_fields) for item in payload
        ]
    return payload


def _batch(b: MedicationBatch) -> dict[str, object]:
    return {
        "id": str(b.id),
        "branch_id": str(b.branch_id),
        "medication_id": str(b.medication_id),
        "batch_number": b.batch_number,
        "expiry_date": b.expiry_date.isoformat(),
        "quantity": str(b.quantity),
        "purchase_price": str(b.purchase_price),
        "supplier_id": str(b.supplier_id) if b.supplier_id else None,
        "status": b.status,
        "received_at": b.received_at.isoformat(),
    }


class ReceiveIn(BaseModel):
    branch_id: uuid.UUID
    medication_id: uuid.UUID
    batch_number: str = Field(min_length=1, max_length=50)
    expiry_date: dt.date
    quantity: Decimal = Field(gt=0, le=Decimal("1000000"), decimal_places=3)
    # 4 dp max; more precision is REJECTED (422), never silently rounded.
    purchase_price: Decimal = Field(ge=0, le=Decimal("1000000"), decimal_places=4)
    # Optional updated selling price at the selected packaging level (or default
    # sale level when packaging_id is omitted).
    selling_price: Decimal | None = Field(
        default=None, ge=0, le=Decimal("1000000"), decimal_places=2
    )
    supplier_id: uuid.UUID | None = None
    # Optional packaging level: when set, quantity/purchase_price are at that
    # level (e.g. boxes) and are converted to the smallest unit for the batch.
    packaging_id: uuid.UUID | None = None
    # P2-M3: 2D-scanned pack serials + their GTIN (both optional).
    gtin: str | None = Field(default=None, max_length=14)
    serials: list[str] = Field(default_factory=list, max_length=1000)
    # Shelf slot for first receipt (M2): normalized first, then written ONLY
    # when the current slot is NULL — never clears or overwrites via receive.
    shelf_location: str | None = Field(default=None, max_length=10)


class AdjustIn(BaseModel):
    quantity_delta: Decimal = Field(le=Decimal("1000000"), ge=Decimal("-1000000"), decimal_places=3)
    reason: str = Field(min_length=1, max_length=500)


class BatchPatchIn(BaseModel):
    purchase_price: Decimal = Field(ge=0, le=Decimal("1000000"), decimal_places=4)
    packaging_id: uuid.UUID | None = None
    # A purchase-price correction is a financial change: the WHY is mandatory (same
    # rule as quantity adjustments) and must contain a non-blank character.
    reason: str = Field(min_length=1, max_length=500, pattern=r"\S")


class StatusIn(BaseModel):
    status: str = Field(pattern="^(active|quarantined|expired|recalled|depleted)$")
    reason: str = Field(default="", max_length=500)


class SupplierIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class RebuildIn(BaseModel):
    branch_id: uuid.UUID


class StockSettingsIn(BaseModel):
    branch_id: uuid.UUID
    medication_id: uuid.UUID
    reorder_point: Decimal | None = Field(default=None, ge=0, le=Decimal("1000000"))
    min_stock_level: Decimal | None = Field(default=None, ge=0, le=Decimal("1000000"))
    max_stock_level: Decimal | None = Field(default=None, ge=0, le=Decimal("1000000"))
    # No pattern here by design (M2): raw input is normalized FIRST in the
    # service (a-3 -> A3), then pattern-checked. max_length is a cheap guard.
    shelf_location: str | None = Field(default=None, max_length=10)


@router.get("/inventory")
async def list_inventory(
    branch_id: uuid.UUID = Query(),
    search: str | None = Query(default=None, max_length=120),
    low_stock: bool = Query(default=False),
    shelf: str | None = Query(default=None, max_length=10),
    zone: str | None = Query(default=None, max_length=1),
    sort: str = Query(default="stock", pattern="^(stock|location)$"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=svc.MAX_PAGE_SIZE),
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    """Stock on hand per medication for a branch (from the derived cache).

    `shelf` filters one exact slot (normalized first); `zone` filters one
    letter prefix; `sort=location` walks the shelves numerically for
    stocktaking instead of the default low-stock-first order."""
    rows, total = await svc.list_inventory(
        session,
        branch_id=branch_id,
        search=search,
        low_stock_only=low_stock,
        shelf=shelf,
        zone=zone,
        sort=sort,
        skip=skip,
        limit=limit,
    )
    return success_envelope(
        rows, meta={"page": skip // limit + 1, "total": total, "per_page": limit}
    )


@router.get("/inventory/batches")
async def list_batches(
    branch_id: uuid.UUID = Query(),
    medication_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None, max_length=20),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=svc.MAX_PAGE_SIZE),
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _view,
) -> dict[str, object]:
    """Batches for a branch in FEFO order; optionally scoped to one medication."""
    rows, total = await svc.list_batches(
        session,
        branch_id=branch_id,
        medication_id=medication_id,
        status=status,
        skip=skip,
        limit=limit,
    )
    # D53: a batch row carries the unit purchase price. A cashier (inventory.view
    # without the financial permission) still gets the batch and its quantity; the price
    # arrives blanked, from the same shared rule the mobile channel uses.
    can_fin = await can_see_financial(session, actor)
    return success_envelope(
        hide_cost_fields(rows, can_fin=can_fin),
        meta={"page": skip // limit + 1, "total": total, "per_page": limit},
    )


@router.post("/inventory/receive")
async def receive_stock(
    body: ReceiveIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _receive,
    _fin: None = _financial,
) -> dict[str, object]:
    """Receive a batch (prefill from a 2D GS1 scan via /catalog/parse-gs1).

    Receiving SETS the batch's purchase price, so it is a financial write
    (decision D53) as well as a stock one: the financial permission is required on
    top of `inventory.purchase`, exactly like the price-correction endpoint."""
    enforce_csrf(request)
    if body.selling_price is not None and not await user_has_permission(
        session, actor, "inventory.edit"
    ):
        raise ApiError(ErrorCode.PERMISSION_DENIED, 403)
    batch = await svc.receive_stock(
        session,
        actor=actor,
        branch_id=body.branch_id,
        medication_id=body.medication_id,
        batch_number=body.batch_number,
        expiry_date=body.expiry_date,
        quantity=body.quantity,
        purchase_price=body.purchase_price,
        selling_price=body.selling_price,
        supplier_id=body.supplier_id,
        packaging_id=body.packaging_id,
        gtin=body.gtin,
        serials=body.serials,
        shelf_location=body.shelf_location,
    )
    return success_envelope(_batch(batch))


@router.patch("/inventory/batches/{batch_id}")
async def update_batch_purchase_price(
    batch_id: uuid.UUID,
    body: BatchPatchIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _receive,
    _fin: None = _financial,
) -> dict[str, object]:
    """Correct a batch's unit purchase price (inventory.purchase + the financial permission;
    reason mandatory; audited).

    Decision D53: writing cost is financial data on every channel, so the price
    correction carries the financial permission as well as the stock one.

    Forward-looking only: sales already made keep the unit cost frozen on their
    invoice lines (invoice_items.unit_cost), so reported profit never changes.
    """
    enforce_csrf(request)
    batch = await svc.get_batch(session, batch_id, for_update=True)
    batch = await svc.update_batch_purchase_price(
        session,
        actor=actor,
        batch=batch,
        purchase_price=body.purchase_price,
        packaging_id=body.packaging_id,
        reason=body.reason,
    )
    return success_envelope(_batch(batch))


@router.post("/inventory/batches/{batch_id}/adjust")
async def adjust_batch(
    batch_id: uuid.UUID,
    body: AdjustIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _adjust,
) -> dict[str, object]:
    """Manual adjustment (count correction / damage) — reason is mandatory, audited."""
    enforce_csrf(request)
    # F2: lock the row — absolute-quantity write must not race a concurrent sale.
    batch = await svc.get_batch(session, batch_id, for_update=True)
    batch = await svc.adjust_batch(
        session, actor=actor, batch=batch, quantity_delta=body.quantity_delta, reason=body.reason
    )
    # D53: a pharmacist holds inventory.adjust without the financial permission — the
    # adjusted batch comes back with its quantity but not its purchase price.
    return success_envelope(
        hide_cost_fields(_batch(batch), can_fin=await can_see_financial(session, actor))
    )


@router.post("/inventory/batches/{batch_id}/status")
async def set_batch_status(
    batch_id: uuid.UUID,
    body: StatusIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _adjust,
) -> dict[str, object]:
    """Change batch status. Quarantine/recall removes the batch from sellable stock."""
    enforce_csrf(request)
    # F2: lock the row — status + cache must not race a concurrent sale.
    batch = await svc.get_batch(session, batch_id, for_update=True)
    batch = await svc.set_batch_status(
        session, actor=actor, batch=batch, status=body.status, reason=body.reason
    )
    return success_envelope(
        hide_cost_fields(_batch(batch), can_fin=await can_see_financial(session, actor))
    )


@router.get("/inventory/branches")
async def list_branches(
    session: AsyncSession = Depends(get_session),
    scope: frozenset[uuid.UUID] | None = Depends(request_scope),
    _: None = _view,
) -> dict[str, object]:
    """Active branches for operational selection (inventory is branch-scoped)."""
    rows = await svc.list_branches_min(session)
    if scope is not None:  # F-001: members see only their own branches
        rows = [r for r in rows if uuid.UUID(r["id"]) in scope]
    return success_envelope(rows)


@router.get("/inventory/suppliers")
async def list_suppliers(
    session: AsyncSession = Depends(get_session), _: None = _view
) -> dict[str, object]:
    return success_envelope(await svc.list_suppliers(session))


@router.post("/inventory/suppliers")
async def create_supplier(
    body: SupplierIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _receive,
) -> dict[str, object]:
    enforce_csrf(request)
    return success_envelope(await svc.create_supplier(session, actor=actor, name=body.name))


@router.get("/inventory/serials")
async def list_serials(
    branch_id: uuid.UUID = Query(),
    batch_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None, max_length=20),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=pack_serial_service.MAX_PAGE_SIZE),
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    """Pack serials for a branch (optionally scoped to a batch/status) — the 2D
    track-and-trace trail captured at receive and linked at dispense."""
    rows, total = await pack_serial_service.list_serials(
        session, branch_id=branch_id, batch_id=batch_id, status=status, skip=skip, limit=limit
    )
    return success_envelope(
        rows, meta={"page": skip // limit + 1, "total": total, "per_page": limit}
    )


@router.patch("/inventory/settings")
async def update_stock_settings(
    body: StockSettingsIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _edit,
) -> dict[str, object]:
    """Set reorder point / min / max / shelf for one medication in a branch.

    Quantity is never touched here (batches stay the sole truth); at least one
    field is required. Audited as settings-changed with old/new shelf values.
    Shelf contract: absent key = no change; explicit null/"" = clear to NULL;
    anything else is normalized first (a-3 -> A3), then validated."""
    enforce_csrf(request)
    changes = body.model_dump(exclude_unset=True)
    return success_envelope(
        await svc.update_stock_settings(
            session,
            actor=actor,
            branch_id=body.branch_id,
            medication_id=body.medication_id,
            reorder_point=changes.get("reorder_point"),
            min_stock_level=changes.get("min_stock_level"),
            max_stock_level=changes.get("max_stock_level"),
            shelf_location=changes.get("shelf_location", svc._UNSET),
        )
    )


@router.post("/inventory/shelf-import")
async def import_shelf_locations(
    request: Request,
    branch_id: uuid.UUID = Form(),
    dry_run: bool = Form(default=True),
    file: UploadFile = File(),
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _edit,
) -> dict[str, object]:
    """Bulk shelf assignment from an .xlsx file (columns: barcode_or_name,
    shelf) — the physical stocktake sheet.

    dry_run=true (default) previews without writing; execute re-validates
    fully (a preview may be stale). Caps: 2MB file, 2000 data rows.
    Medication matching is barcode-exact, else exact-name-or-reject —
    never fuzzy. inventory.edit + CSRF."""
    enforce_csrf(request)
    raw = await read_capped(request, file, svc.SHELF_IMPORT_MAX_BYTES)
    try:
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb.active
        iterator = ws.iter_rows(values_only=True)
        header_row = next(iterator, None)
        if header_row is None:
            # an EMPTY sheet used to surface as the generic "Unreadable
            # workbook." — name the actual problem instead (F5).
            raise ValueError("sheet is empty: expected a header row")
        header = [str(h).strip().lower() if h is not None else "" for h in header_row]
        missing = [c for c in svc.SHELF_IMPORT_COLUMNS if c not in header]
        if missing:
            raise ValueError(f"missing columns: {missing}")
        idx = {name: header.index(name) for name in svc.SHELF_IMPORT_COLUMNS}
        rows: list[dict[str, str]] = []
        for values in iterator:
            if all(v is None or str(v).strip() == "" for v in values):
                continue
            rows.append(
                {
                    name: ("" if values[i] is None else str(values[i]).strip())
                    for name, i in idx.items()
                    if i < len(values)
                }
            )
            if len(rows) > svc.SHELF_IMPORT_MAX_ROWS:
                raise ValueError("too many rows")
        wb.close()
    except ValueError as e:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message=str(e)) from e
    except Exception as e:  # noqa: BLE001 — unreadable workbook, any backend error
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unreadable workbook.") from e
    return success_envelope(
        await svc.import_shelf_locations(
            session, actor=actor, branch_id=branch_id, rows=rows, dry_run=dry_run
        )
    )


@router.get("/inventory/drift")
async def check_drift(
    branch_id: uuid.UUID = Query(),
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    """Cache-integrity view: rows where cached_quantity != SUM(active batches)."""
    drift = await svc.drift_check(session, branch_id)
    return success_envelope({"drift": drift, "ok": not drift})


@router.post("/inventory/rebuild")
async def rebuild_cache(
    body: RebuildIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    _: None = _adjust,
) -> dict[str, object]:
    """Rebuild the derived cache from batch truth for a branch (safe; idempotent)."""
    enforce_csrf(request)
    rows = await svc.rebuild_cache(session, body.branch_id)
    return success_envelope({"rows": rows})


# ------------------------------ batch tracking (M4) ------------------------------


@router.get("/inventory/expiry-alerts")
async def expiry_alerts(
    branch_id: uuid.UUID = Query(),
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _view,
) -> dict[str, object]:
    """Near-expiry alerts for a branch's active stock, bucketed 30 / 60 / 90 days
    (+ an already-expired bucket). Severities follow CLAUDE.md ALERT_RULES.

    D53: the bucket values (quantity x purchase price) are cost, so they are
    blanked for a caller without the financial permission; the batch list, dates and
    quantities stay."""
    data = await svc.expiry_alerts(session, branch_id=branch_id)
    return success_envelope(hide_cost_fields(data, can_fin=await can_see_financial(session, actor)))


@router.get("/inventory/batch-report")
async def batch_report(
    branch_id: uuid.UUID = Query(),
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _view,
) -> dict[str, object]:
    """Batch inventory by status (count / quantity / value) with the sellable vs.
    locked-up (quarantined + expired + recalled) capital split.

    D53: counts and quantities are stock; the capital figures are cost. A caller
    without the financial permission gets the same report with the money fields blank."""
    data = await svc.batch_status_report(session, branch_id=branch_id)
    return success_envelope(hide_cost_fields(data, can_fin=await can_see_financial(session, actor)))


@router.post("/inventory/expiry-sweep")
async def expiry_sweep(
    request: Request,
    session: AsyncSession = Depends(get_session),
    scope: frozenset[uuid.UUID] | None = Depends(request_scope),
    _: None = _adjust,
) -> dict[str, object]:
    """Run the auto-quarantine policy on demand: past-expiry ACTIVE batches are
    marked expired and removed from sellable stock (also runs at boot and via the
    CLI cron). Idempotent — a second run sweeps nothing. Returns the swept count."""
    enforce_csrf(request)
    return success_envelope(await svc.expiry_sweep(session, allowed_branch_ids=scope))
