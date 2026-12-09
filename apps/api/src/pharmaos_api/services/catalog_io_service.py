"""Catalog import/export with batch quantities (super_admin only).

One file format, three entry points (CLAUDE.md "قالب ملف استيراد/تصدير الكاتلوج"):

- Export   (GET  /catalog/export)         → the catalog as .xlsx, optionally with
                                            one row per ACTIVE batch of a chosen
                                            branch (the quantities).
- Template (GET  /catalog/import-template)→ the empty header sheet + an Arabic
                                            instructions sheet — generated from
                                            the same _COLUMNS constant the parser
                                            validates against, so they can never
                                            drift apart.
- Import   (POST /catalog/import)         → multipart rows (xlsx or csv parsed by
                                            the router) with a dry_run preview.

Matching: barcode/gtin exact → exact (case-insensitive) name → CREATE. Never
fuzzy; an ambiguous key is rejected, not guessed. Quantities NEVER live on the
medication (forbidden action #15): a row with quantity > 0 creates a batch on
the selected branch through inventory_service.receive_batch (batch row +
purchase_in movement + branch_inventory cache delta in the caller's tx).

Round-trip contract: an exported file re-imports cleanly — duplicate detection
is per (medication, batch_number) pair, NOT per medication, because the export
legitimately repeats the medication across its batch rows. Updates are
idempotent: empty cells keep the existing value, trade_name is a match KEY
(never renamed by import), and a repeated medication in the file is harmless.

Rejected rows always carry a named reason with their spreadsheet row number —
nothing is silently dropped, and a rejected row applies nothing.
"""

import datetime as dt
import io
import uuid
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from sqlalchemy import and_, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    Branch,
    Medication,
    MedicationBarcode,
    MedicationBatch,
    MedicationPackaging,
    MedicationPriceHistory,
    User,
)
from pharmaos_api.services import audit_service, ddi_service, inventory_service, seed_service
from pharmaos_api.timeutil import pharmacy_today

# The single source of truth for the file format — the template, the export and
# the import parser all read this tuple (CLAUDE.md documents the same list).
_COLUMNS = (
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
# Branch-scoped inventory columns are optional both as cell values and as
# headers so older templates/exports without them still import cleanly.
_OPTIONAL_COLUMNS = frozenset(
    {
        "reorder_point",
        "min_stock_level",
        "max_stock_level",
        "shelf_location",
    }
)
_STOCK_SETTING_FIELDS = (
    "reorder_point",
    "min_stock_level",
    "max_stock_level",
    "shelf_location",
)
# Columns of an existing medication a row may refresh (trade_name is the match
# key and is deliberately absent — import never renames).
_UPDATABLE_FIELDS = (
    "trade_name_ar",
    "scientific_name",
    "manufacturer",
    "drug_class",
    "route",
    "gtin",
)

CATALOG_IMPORT_MAX_BYTES = 25 * 1024 * 1024
CATALOG_IMPORT_MAX_ROWS = 60_000
_BATCH = 1000
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Keep the import contract aligned with the medication table. These values
# must be validated before matching/inserting; truncating a match key can
# create a different medication and can make the insert result impossible to
# map back to the source row.
_IMPORT_FIELD_LIMITS = (
    ("trade_name_ar", 255, "trade_name_ar_too_long"),
    ("scientific_name", 255, "scientific_name_too_long"),
    ("manufacturer", 255, "manufacturer_too_long"),
    ("drug_class", 100, "drug_class_too_long"),
    ("route", 50, "route_too_long"),
    ("gtin", 14, "gtin_too_long"),
)

_PRICE_2 = Decimal("0.01")
_QTY_3 = Decimal("0.001")


# ------------------------------------------------------------------ export --


async def export_catalog_xlsx(
    session: AsyncSession, *, branch_id: uuid.UUID | None = None
) -> tuple[bytes, int]:
    """The full catalog as an .xlsx workbook.

    Without a branch: one row per medication, batch columns empty (the pure
    catalog template). With a branch: medications holding ACTIVE batches in
    that branch get one row per batch (the quantities); the rest still get a
    single catalog row, so the file is always a complete round-trip template.
    Returns (bytes, data_row_count).
    """
    branch: Branch | None = None
    if branch_id is not None:
        branch = await session.get(Branch, branch_id)
        if branch is None or branch.is_deleted or not branch.is_active:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown branch.")

    med_rows = (
        await session.execute(
            select(
                Medication.id,
                Medication.trade_name,
                Medication.trade_name_ar,
                Medication.scientific_name,
                Medication.manufacturer,
                Medication.drug_class,
                Medication.route,
                Medication.gtin,
                MedicationPackaging.selling_price,
            )
            .outerjoin(
                MedicationPackaging,
                and_(
                    MedicationPackaging.medication_id == Medication.id,
                    MedicationPackaging.level == 1,
                    MedicationPackaging.is_deleted.is_(False),
                ),
            )
            .where(Medication.is_deleted.is_(False), Medication.is_active.is_(True))
            .order_by(Medication.trade_name)
        )
    ).all()

    batches_by_med: dict[uuid.UUID, list[Any]] = {}
    inv_by_med: dict[
        uuid.UUID, tuple[Decimal | None, Decimal | None, Decimal | None, str | None]
    ] = {}
    if branch is not None:
        for batch_row in (
            await session.execute(
                select(
                    MedicationBatch.medication_id,
                    MedicationBatch.batch_number,
                    MedicationBatch.expiry_date,
                    MedicationBatch.quantity,
                    MedicationBatch.purchase_price,
                )
                .where(
                    MedicationBatch.branch_id == branch_id,
                    MedicationBatch.status == "active",
                )
                .order_by(MedicationBatch.expiry_date)
            )
        ).all():
            batches_by_med.setdefault(batch_row.medication_id, []).append(batch_row)

        for inv_row in (
            await session.execute(
                text(
                    "SELECT medication_id, reorder_point, min_stock_level, "
                    "max_stock_level, shelf_location "
                    "FROM branch_inventory "
                    "WHERE branch_id = :b AND NOT is_deleted"
                ),
                {"b": branch_id},
            )
        ).all():
            inv_by_med[inv_row.medication_id] = (
                inv_row.reorder_point,
                inv_row.min_stock_level,
                inv_row.max_stock_level,
                inv_row.shelf_location,
            )

    import openpyxl
    from openpyxl.cell import WriteOnlyCell

    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("القالب")
    ws.append(list(_COLUMNS))

    def _text_row(values: list[Any]) -> None:
        """append() would store '='-prefixed text as FORMULAS (openpyxl value
        inference), which read back as None under data_only — breaking the
        round-trip for names like the security corpus's '=HYPERLINK(...)'.
        Every export cell is forced to a plain string cell."""
        cells = []
        for value in values:
            cell = WriteOnlyCell(ws, value="" if value is None else value)
            cell.data_type = "s"
            cells.append(cell)
        ws.append(cells)

    def _catalog_cells(row: Any, branch_name: str) -> list[Any]:
        inv = inv_by_med.get(row.id)
        return [
            row.trade_name,
            row.trade_name_ar or "",
            row.scientific_name or "",
            row.manufacturer or "",
            row.drug_class or "",
            row.route or "",
            row.gtin or "",
            str(row.selling_price) if row.selling_price is not None else "",
            branch_name,
            "",
            "",
            "",
            "",
            str(inv[0]) if inv and inv[0] is not None else "",
            str(inv[1]) if inv and inv[1] is not None else "",
            str(inv[2]) if inv and inv[2] is not None else "",
            inv[3] or "" if inv else "",
        ]

    branch_name = branch.name if branch is not None else ""
    count = 0
    for med_row in med_rows:
        batch_rows = batches_by_med.get(med_row.id) if branch is not None else None
        if not batch_rows:
            _text_row(_catalog_cells(med_row, branch_name))
            count += 1
            continue
        for b in batch_rows:
            cells = _catalog_cells(med_row, branch_name)
            cells[_COLUMNS.index("batch_number")] = b.batch_number
            cells[_COLUMNS.index("expiry_date")] = b.expiry_date.isoformat()
            cells[_COLUMNS.index("quantity")] = str(b.quantity)
            cells[_COLUMNS.index("purchase_price")] = str(b.purchase_price)
            _text_row(cells)
            count += 1

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), count


# ---------------------------------------------------------------- template --


def build_import_template_xlsx() -> bytes:
    """The empty import template: a header-only sheet (nothing importable by
    accident) + an Arabic instructions sheet describing every column and rule."""
    import openpyxl

    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("القالب")
    ws.append(list(_COLUMNS))

    doc = wb.create_sheet("تعليمات")
    doc.append(["تعليمات استيراد كاتلوج الأدوية — PharmaOS"])
    doc.append([])
    doc.append(
        [
            "1",
            "اكتب كل دواء في صف واحد ولا تغيّر أسماء الأعمدة الإنجليزية في الصف الأول ولا تحذفها.",
        ]
    )
    doc.append(
        [
            "2",
            "trade_name_en إلزامي وهو مفتاح المطابقة — الاستيراد لا يعيد تسمية دواء قائم؛"
            " عدّل الاسم يدويًا من محرر الكاتلوج.",
        ]
    )
    doc.append(
        [
            "3",
            "المطابقة بترتيب: gtin/باركود ثم الاسم الإنجليزي/العربي مطابقًا تمامًا"
            " (غير حساس لحالة الأحرف). دواء غير مطابق ⇒ يُنشأ جديدًا."
            " اسم يطابق أكثر من دواء ⇒ الصف مرفوض (ambiguous_name).",
        ]
    )
    doc.append(
        [
            "4",
            "لإضافة مخزون: املأ quantity (أكبر من صفر) مع batch_number و expiry_date"
            " بصيغة YYYY-MM-DD — تُنشأ دفعة جديدة على الفرع الذي تختاره"
            " في نافذة الاستيراد وتُقيَّد في سجل الحركات.",
        ]
    )
    doc.append(["5", "اترك quantity فارغًا لتحديث بيانات الكاتلوج فقط دون أي حركة مخزون."])
    doc.append(
        [
            "6",
            "عمود branch اختياري: اتركه فارغًا أو اكتب اسم الفرع نفسه المختار"
            " في نافذة الاستيراد وإلا رُفض الصف (branch_mismatch).",
        ]
    )
    doc.append(
        [
            "7",
            "price_egp يحدّث سعر العلبة (المستوى 1) لدواء قائم ويُسجَّل في سجل تاريخ"
            " الأسعار. الخلية الفارغة تعني: اترك القيمة الحالية كما هي.",
        ]
    )
    doc.append(
        [
            "8",
            "purchase_price اختياري ويعود للدفعة (افتراضه 0)."
            " تاريخ منقضٍ أو كمية غير صالحة ⇒ الصف مرفوض.",
        ]
    )
    doc.append(["9", "الحدود: 30,000 صف و10MB. الملف المصدَّر من «تصدير» جاهز للاستيراد مباشرة."])
    doc.append(["10", "استخدم «معاينة» أولًا — لا يُكتب شيء في القاعدة قبل «تنفيذ الاستيراد»."])
    doc.append(
        [
            "11",
            "أعمدة حدود المخزون والرف (reorder_point / min_stock_level / max_stock_level /"
            " shelf_location) اختيارية وتُطبَّق على الفرع المختار، ويمكن تحديثها بدون كمية."
            " الرف بصيغة حرف ثم رقم مثل B7.",
        ]
    )
    doc.append([])
    doc.append(["العمود", "إلزامي؟", "الوصف ومثال"])
    descriptions = {
        "trade_name_en": "الاسم التجاري الإنجليزي — مفتاح المطابقة (مثال: Panadol Extra)",
        "trade_name_ar": "الاسم التجاري العربي (مثال: بانادول إكسترا)",
        "scientific_name": "المادة الفعالة (مثال: Paracetamol)",
        "manufacturer": "الشركة المصنعة (مثال: GSK)",
        "drug_class": "التصنيف الدوائي (مثال: Analgesic)",
        "route": "طريقة الإعطاء (مثال: Oral)",
        "gtin": "باركود GTIN حتى 14 رقمًا (مثال: 6221031420016)",
        "price_egp": "سعر بيع العلبة (مثال: 25.50)",
        "branch": "اسم الفرع كما في النظام — اختياري (مثال: الفرع الرئيسي)",
        "batch_number": "رقم التشغيلة — إلزامي مع الكمية (مثال: B2401)",
        "expiry_date": "تاريخ الانتهاء YYYY-MM-DD — إلزامي مع الكمية ومستقبلي (مثال: 2027-05-31)",
        "quantity": "الكمية — أكبر من صفر (مثال: 100)",
        "purchase_price": "سعر شراء الدفعة — اختياري (مثال: 20.00)",
        "reorder_point": "حد إعادة الطلب على الفرع المختار — اختياري (مثال: 10)",
        "min_stock_level": "الحد الأدنى للمخزون على الفرع المختار — اختياري (مثال: 5)",
        "max_stock_level": "الحد الأقصى للمخزون على الفرع المختار — اختياري (مثال: 100)",
        "shelf_location": (
            "الرف على الفرع المختار بصيغة حرف أو حرفين ثم رقم — اختياري (مثال: B7 أو AA1)"
        ),
    }
    for col in _COLUMNS:
        doc.append([col, "إلزامي" if col == "trade_name_en" else "اختياري", descriptions[col]])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ import --


_PRICE_4 = Decimal("0.0001")
MAX_IMPORT_PRICE = Decimal("1000000")
MAX_IMPORT_STOCK_LEVEL = Decimal("1000000")


def _parse_stock_threshold(raw: str) -> Decimal | None:
    """Parse reorder_point / min_stock_level / max_stock_level: finite,
    0 <= value <= MAX_IMPORT_STOCK_LEVEL, and at most 3 decimal places
    (matching branch_inventory NUMERIC(12,3) — never silently rounded)."""
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0 or value > MAX_IMPORT_STOCK_LEVEL:
        return None
    qty = value.quantize(_QTY_3)
    return qty if qty == value else None


def _parse_price(raw: str, *, places: int = 2) -> Decimal | None:
    """Parse an import price. REJECTS (None) a negative or non-finite value, a value
    above MAX_IMPORT_PRICE, and one with more than `places` decimals - the import
    never silently rounds money. Selling prices use 2 places; the purchase price
    (cost of the smallest unit) uses 4."""
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0 or value > MAX_IMPORT_PRICE:
        return None
    quant = _PRICE_4 if places == 4 else _PRICE_2
    price = value.quantize(quant)
    return price if price == value else None


def _parse_date(raw: str) -> dt.date | None:
    """ISO strings (the router normalizes Excel datetime cells to ISO dates)."""
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        return None


def _load_resolution_maps_sync(
    rows: Sequence[Any],
    barcode_rows: Sequence[Any],
    l1_rows: Sequence[Any],
) -> tuple[
    dict[str, list[uuid.UUID]],
    dict[str, list[uuid.UUID]],
    dict[str, uuid.UUID],
    dict[uuid.UUID, tuple[str, str | None]],
    dict[uuid.UUID, tuple[Any, Any, Decimal]],
]:
    """Build the bulk matching maps from pre-fetched rows — one pass over the
    catalog instead of per-row queries (a file may carry ~25k rows). Names are
    casefolded exact keys taken from BOTH trade_name and trade_name_ar."""
    name_map: dict[str, list[uuid.UUID]] = {}
    gtin_map: dict[str, list[uuid.UUID]] = {}
    names: dict[uuid.UUID, tuple[str, str | None]] = {}
    for med_id, trade_name, trade_name_ar, gtin in rows:
        names[med_id] = (trade_name, trade_name_ar)
        for key in {trade_name.casefold(), (trade_name_ar or "").casefold()}:
            if key:
                name_map.setdefault(key, []).append(med_id)
        if gtin:
            gtin_map.setdefault(gtin, []).append(med_id)
    barcode_map: dict[str, uuid.UUID] = {r[0]: r[1] for r in barcode_rows}
    l1_packaging: dict[uuid.UUID, tuple[Any, Any, Decimal]] = {r[0]: r for r in l1_rows}
    return name_map, gtin_map, barcode_map, names, l1_packaging


def _resolve(
    name_map: dict[str, list[uuid.UUID]],
    gtin_map: dict[str, list[uuid.UUID]],
    barcode_map: dict[str, uuid.UUID],
    *,
    name_key: str,
    gtin: str,
) -> tuple[uuid.UUID | None, str | None]:
    """Barcode/gtin exact → exact name → None (create). Returns
    (medication_id, None) on a unique hit or (None, 'ambiguous_name')."""
    if gtin:
        hit = barcode_map.get(gtin)
        if hit is not None:
            return hit, None
        gtin_hits = gtin_map.get(gtin, [])
        if len(gtin_hits) == 1:
            return gtin_hits[0], None
        if len(gtin_hits) > 1:
            return None, "ambiguous_name"
    name_hits = name_map.get(name_key, [])
    if len(name_hits) == 1:
        return name_hits[0], None
    if len(name_hits) > 1:
        return None, "ambiguous_name"
    return None, None


async def import_catalog(
    session: AsyncSession,
    *,
    actor: User,
    branch_id: uuid.UUID,
    rows: list[dict[str, str]],
    dry_run: bool = True,
    filename: str | None = None,
) -> dict[str, object]:
    """Upsert catalog rows + create batches on the selected branch.

    dry_run validates everything and writes nothing; execute re-validates
    fully (a preview may be stale) then applies — bulk medication/packaging
    inserts, idempotent field/price updates, and one receive_batch per
    quantity row — in ONE transaction (all-or-nothing): any failing row rolls
    the whole import back and the response names every failing row.
    """
    branch = await session.get(Branch, branch_id)
    if branch is None or branch.is_deleted or not branch.is_active:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown branch.")
    branch_key = branch.name.casefold()
    if len(rows) > CATALOG_IMPORT_MAX_ROWS:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message=f"Too many rows — the limit is {CATALOG_IMPORT_MAX_ROWS:,} rows per file.",
        )

    med_rows = (
        await session.execute(
            select(
                Medication.id,
                Medication.trade_name,
                Medication.trade_name_ar,
                Medication.gtin,
            ).where(Medication.is_deleted.is_(False))
        )
    ).all()
    barcode_rows = (
        await session.execute(
            select(MedicationBarcode.barcode, MedicationBarcode.medication_id).where(
                MedicationBarcode.is_deleted.is_(False)
            )
        )
    ).all()
    l1_rows = (
        await session.execute(
            select(
                MedicationPackaging.medication_id,
                MedicationPackaging.id,
                MedicationPackaging.selling_price,
            ).where(
                MedicationPackaging.level == 1,
                MedicationPackaging.is_deleted.is_(False),
            )
        )
    ).all()
    name_map, gtin_map, barcode_map, names, l1_packaging = _load_resolution_maps_sync(
        med_rows, barcode_rows, l1_rows
    )

    today = pharmacy_today()
    parsed: list[dict[str, Any]] = []
    seen_batches: set[tuple[Any, str]] = set()
    for i, raw in enumerate(rows):
        excel_row = i + 2  # 1-based + header row
        entry: dict[str, Any] = {"row": excel_row, "ok": False, "name": None}

        name = (raw.get("trade_name_en") or "").strip()
        if not name:
            entry["reason"] = "empty_name"
            parsed.append(entry)
            continue
        entry["name"] = name
        if len(name) > 255:
            entry["reason"] = "trade_name_too_long"
            parsed.append(entry)
            continue
        name_key = name.casefold()
        name_ar = (raw.get("trade_name_ar") or "").strip()
        gtin = (raw.get("gtin") or "").strip()

        over_limit = next(
            (
                reason
                for field, limit, reason in _IMPORT_FIELD_LIMITS
                if len((name_ar if field == "trade_name_ar" else raw.get(field) or "").strip())
                > limit
            ),
            None,
        )
        if over_limit is not None:
            entry["reason"] = over_limit
            parsed.append(entry)
            continue

        file_branch = (raw.get("branch") or "").strip()
        if file_branch and file_branch.casefold() != branch_key:
            entry["reason"] = "branch_mismatch"
            parsed.append(entry)
            continue

        price: Decimal | None = None
        price_raw = (raw.get("price_egp") or "").strip()
        if price_raw:
            price = _parse_price(price_raw)
            if price is None:
                entry["reason"] = "bad_price"
                parsed.append(entry)
                continue

        stock_settings: dict[str, Any] = dict.fromkeys(_STOCK_SETTING_FIELDS, None)
        stock_err: str | None = None
        for col, reason in (
            ("reorder_point", "bad_reorder_point"),
            ("min_stock_level", "bad_min_stock_level"),
            ("max_stock_level", "bad_max_stock_level"),
        ):
            raw_val = (raw.get(col) or "").strip()
            if raw_val:
                parsed_val = _parse_stock_threshold(raw_val)
                if parsed_val is None:
                    stock_err = reason
                    break
                stock_settings[col] = parsed_val
        if stock_err is not None:
            entry["reason"] = stock_err
            parsed.append(entry)
            continue

        shelf_raw = (raw.get("shelf_location") or "").strip()
        if shelf_raw:
            try:
                shelf_norm = inventory_service.normalize_shelf_location(shelf_raw)
            except ApiError:
                shelf_norm = None
            if shelf_norm is None:
                entry["reason"] = "invalid_shelf"
                parsed.append(entry)
                continue
            stock_settings["shelf_location"] = shelf_norm

        med_id, err = _resolve(name_map, gtin_map, barcode_map, name_key=name_key, gtin=gtin)
        if err is not None:
            entry["reason"] = err
            parsed.append(entry)
            continue
        identity: Any = med_id if med_id is not None else f"new:{name_key}"

        batch: dict[str, Any] | None = None
        qty_raw = (raw.get("quantity") or "").strip()
        if qty_raw:
            try:
                quantity = Decimal(qty_raw).quantize(_QTY_3)
            except InvalidOperation:
                quantity = Decimal("-1")
            if quantity <= 0:
                entry["reason"] = "bad_quantity"
                parsed.append(entry)
                continue
            batch_number = (raw.get("batch_number") or "").strip()
            if not batch_number:
                entry["reason"] = "missing_batch_number"
                parsed.append(entry)
                continue
            if len(batch_number) > 50:
                entry["reason"] = "batch_number_too_long"
                parsed.append(entry)
                continue
            expiry_raw = (raw.get("expiry_date") or "").strip()
            expiry = _parse_date(expiry_raw) if expiry_raw else None
            if expiry is None:
                entry["reason"] = "missing_expiry" if not expiry_raw else "bad_expiry"
                parsed.append(entry)
                continue
            if expiry <= today:
                entry["reason"] = "expired_batch"
                parsed.append(entry)
                continue
            purchase_price = Decimal("0.00")
            pp_raw = (raw.get("purchase_price") or "").strip()
            if pp_raw:
                parsed_pp = _parse_price(pp_raw, places=4)
                if parsed_pp is None:
                    entry["reason"] = "bad_purchase_price"
                    parsed.append(entry)
                    continue
                purchase_price = parsed_pp
            batch_key = (identity, batch_number)
            if batch_key in seen_batches:
                entry["reason"] = "duplicate_batch_in_file"
                parsed.append(entry)
                continue
            seen_batches.add(batch_key)
            batch = {
                "quantity": quantity,
                "batch_number": batch_number,
                "expiry_date": expiry,
                "purchase_price": purchase_price,
            }

        fields = {
            "trade_name_ar": name_ar or None,
            "scientific_name": (raw.get("scientific_name") or "").strip() or None,
            "manufacturer": (raw.get("manufacturer") or "").strip() or None,
            "drug_class": (raw.get("drug_class") or "").strip() or None,
            "route": (raw.get("route") or "").strip() or None,
            "gtin": gtin or None,
        }
        entry["ok"] = True
        entry["med_id"] = med_id
        entry["identity"] = identity
        entry["is_create"] = med_id is None
        entry["name_key"] = name_key
        entry["fields"] = fields
        entry["price"] = price
        entry["stock_settings"] = stock_settings
        entry["batch"] = batch
        # A pure name-only row resolves but changes nothing — don't count it
        # as an update (the trade_name key itself is never written).
        entry["touches"] = (
            any(fields[f] for f in _UPDATABLE_FIELDS)
            or price is not None
            or batch is not None
            or any(v is not None for v in stock_settings.values())
        )
        parsed.append(entry)

    rejected = [
        {"row": p["row"], "trade_name": p.get("name"), "reason": p["reason"]}
        for p in parsed
        if not p["ok"]
    ]
    valid = [p for p in parsed if p["ok"]]

    if dry_run:
        to_create = {p["identity"] for p in valid if p["is_create"]}
        to_update = {p["med_id"] for p in valid if not p["is_create"] and p["touches"]}
        batches = [p for p in valid if p["batch"] is not None]
        preview = [
            {
                "row": p["row"],
                "action": ("create" if p["is_create"] else "update")
                + ("+batch" if p["batch"] is not None else ""),
                "trade_name": names[p["med_id"]][0] if p["med_id"] is not None else p["name"],
                "quantity": str(p["batch"]["quantity"]) if p["batch"] else None,
            }
            for p in valid[:50]
        ]
        return {
            "branch_id": str(branch_id),
            "dry_run": True,
            "total": len(rows),
            "to_create": len(to_create),
            "to_update": len(to_update),
            "batches": len(batches),
            "quantity_total": str(sum((p["batch"]["quantity"] for p in batches), Decimal("0"))),
            "valid": preview,
            "rejected": rejected,
        }

    # --------------- execute — ALL-OR-NOTHING (review decision) -------------
    # ANY failing row — a validation rejection, or an apply-time failure like a
    # raced stale batch — aborts the WHOLE import: everything rolls back and
    # the response lists every failing row. A partial catalog/stock import is
    # worse than a failed one. dry_run stays the zero-write preview.
    if rejected:
        return {
            "branch_id": str(branch_id),
            "dry_run": False,
            "aborted": True,
            "total": len(rows),
            "created": 0,
            "updated": 0,
            "batches": 0,
            "quantity_total": "0",
            "rejected": sorted(rejected, key=lambda e: cast("int", e["row"])),
        }

    # Releases the unit upsert row lock immediately (same as the seeder) — its
    # internal commit lands BEFORE any import write, so the single import
    # transaction below is unaffected by it.
    unit_id = await seed_service._box_unit_id(session)  # noqa: SLF001 — house style (svc._UNSET)

    # 1) Creates — one medication per new name key (later rows with the same
    #    key are updates of the row that created it; no phantom duplicates).
    unique_creates: dict[str, dict[str, Any]] = {}
    for p in valid:
        if p["is_create"]:
            unique_creates.setdefault(p["identity"], p)
    created_med_ids: dict[str, uuid.UUID] = {}
    create_list = list(unique_creates.values())
    for chunk_start in range(0, len(create_list), _BATCH):
        chunk = create_list[chunk_start : chunk_start + _BATCH]
        med_inserted = (
            await session.execute(
                insert(Medication).returning(Medication.id, Medication.trade_name),
                [
                    {
                        "trade_name": p["name"],
                        **p["fields"],
                        "created_by": actor.id,
                        "updated_by": actor.id,
                    }
                    for p in chunk
                ],
            )
        ).all()
        by_name = {name.casefold(): med_id for med_id, name in med_inserted}
        pkg_ids = (
            await session.execute(
                insert(MedicationPackaging).returning(
                    MedicationPackaging.id, MedicationPackaging.medication_id
                ),
                [
                    {
                        "medication_id": by_name[p["name_key"]],
                        "level": 1,
                        "unit_id": unit_id,
                        "name_ar": seed_service._BOX_UNIT_NAME,  # noqa: SLF001
                        "qty_in_parent": None,
                        "is_sellable": True,
                        "selling_price": p["price"] if p["price"] is not None else Decimal("0.00"),
                        "is_default_sale": True,
                        "price_source": "import",
                    }
                    for p in chunk
                ],
            )
        ).all()
        pkg_by_med = {med_id: pkg_id for pkg_id, med_id in pkg_ids}
        await session.execute(
            insert(MedicationPriceHistory),
            [
                {
                    "medication_id": med_id,
                    "packaging_id": pkg_by_med[med_id],
                    "old_price": None,
                    "new_price": p["price"] if p["price"] is not None else Decimal("0.00"),
                    "price_source": "import",
                }
                for pkg_id, med_id in pkg_ids
            ],
        )
        for p in chunk:
            created_med_ids[p["identity"]] = by_name[p["name_key"]]

    # 2) Field updates — merged first-wins per medication, empty cells keep
    #    the current value (COALESCE); trade_name is never touched.
    field_updates: dict[uuid.UUID, dict[str, Any]] = {}
    price_updates: dict[uuid.UUID, Decimal] = {}
    for p in valid:
        if p["is_create"] or not p["touches"]:
            continue
        med_id = p["med_id"]
        if p["price"] is not None and med_id in l1_packaging:
            price_updates.setdefault(med_id, p["price"])
        slot = field_updates.setdefault(med_id, dict.fromkeys(_UPDATABLE_FIELDS, None))
        for f in _UPDATABLE_FIELDS:
            if slot[f] is None and p["fields"][f]:
                slot[f] = p["fields"][f]
    field_updates = {mid: f for mid, f in field_updates.items() if any(f.values())}

    field_list = list(field_updates.items())
    for chunk_start in range(0, len(field_list), _BATCH):
        field_chunk = field_list[chunk_start : chunk_start + _BATCH]
        await session.execute(
            text("""
                UPDATE medications SET
                    trade_name_ar   = COALESCE(:trade_name_ar, trade_name_ar),
                    scientific_name = COALESCE(:scientific_name, scientific_name),
                    manufacturer    = COALESCE(:manufacturer, manufacturer),
                    drug_class      = COALESCE(:drug_class, drug_class),
                    route           = COALESCE(:route, route),
                    gtin            = COALESCE(:gtin, gtin),
                    updated_by      = :actor
                WHERE id = :id
                """),
            [{"id": med_id, "actor": actor.id, **vals} for med_id, vals in field_chunk],
        )

    price_list = list(price_updates.items())
    for chunk_start in range(0, len(price_list), _BATCH):
        price_chunk = price_list[chunk_start : chunk_start + _BATCH]
        await session.execute(
            text("UPDATE medication_packaging SET selling_price = :price WHERE id = :pkg_id"),
            [{"pkg_id": l1_packaging[med_id][1], "price": price} for med_id, price in price_chunk],
        )
        await session.execute(
            insert(MedicationPriceHistory),
            [
                {
                    "medication_id": med_id,
                    "packaging_id": l1_packaging[med_id][1],
                    "old_price": l1_packaging[med_id][2],
                    "new_price": price,
                    "price_source": "import",
                }
                for med_id, price in price_chunk
            ],
        )

    # 3) Batches — one receive_batch per quantity row (batch row + purchase_in
    #    movement + cache delta, all inside THIS transaction). A validation
    #    failure here (raced stale/expired batch) is COLLECTED, not swallowed —
    #    the loop finishes so the response can name every failing row, then
    #    everything above rolls back.
    applied_batches = 0
    quantity_total = Decimal("0")
    apply_errors: list[dict[str, object]] = []
    applied_rows: list[dict[str, object]] = []
    for p in valid:
        if p["batch"] is None:
            continue
        med_id = created_med_ids.get(p["identity"], p["med_id"])
        try:
            await inventory_service.receive_batch(
                session,
                actor=actor,
                branch_id=branch_id,
                medication_id=med_id,
                batch_number=p["batch"]["batch_number"],
                expiry_date=p["batch"]["expiry_date"],
                quantity=p["batch"]["quantity"],
                purchase_price=p["batch"]["purchase_price"],
                reference_type="catalog_import",
            )
        except ApiError as e:
            apply_errors.append(
                {"row": p["row"], "trade_name": p["name"], "reason": "apply_failed", "code": e.code}
            )
            continue
        applied_batches += 1
        quantity_total += p["batch"]["quantity"]
        applied_rows.append({"row": p["row"], "trade_name": p["name"]})

    if apply_errors:
        await session.rollback()  # all-or-nothing: nothing persists
        return {
            "branch_id": str(branch_id),
            "dry_run": False,
            "aborted": True,
            "total": len(rows),
            "created": 0,
            "updated": 0,
            "batches": 0,
            "quantity_total": "0",
            "rejected": sorted(apply_errors, key=lambda e: cast("int", e["row"])),
        }

    # 4) Branch inventory settings (reorder_point, min_stock_level,
    #    max_stock_level, shelf_location) — merged first-wins per medication,
    #    empty cells keep existing values, and rows without quantity still
    #    create a 0-quantity branch_inventory row (no phantom batch). Executed
    #    inside this same transaction (never commits mid-import).
    stock_updates: dict[uuid.UUID, dict[str, Any]] = {}
    for p in valid:
        ss = p["stock_settings"]
        if not any(v is not None for v in ss.values()):
            continue
        med_id = created_med_ids.get(p["identity"], p["med_id"])
        slot = stock_updates.setdefault(med_id, dict.fromkeys(_STOCK_SETTING_FIELDS, None))
        for f in _STOCK_SETTING_FIELDS:
            if slot[f] is None and ss[f] is not None:
                slot[f] = ss[f]

    stock_list = list(stock_updates.items())
    for chunk_start in range(0, len(stock_list), _BATCH):
        stock_chunk = stock_list[chunk_start : chunk_start + _BATCH]
        await session.execute(
            text("""
                INSERT INTO branch_inventory
                    (branch_id, medication_id, cached_quantity, reorder_point,
                     min_stock_level, max_stock_level, shelf_location, created_by)
                VALUES (
                    :branch_id,
                    :medication_id,
                    0,
                    CAST(:reorder_point AS NUMERIC(12,3)),
                    COALESCE(CAST(:min_stock_level AS NUMERIC(12,3)), 0),
                    CAST(:max_stock_level AS NUMERIC(12,3)),
                    CAST(:shelf_location AS VARCHAR(50)),
                    :actor
                )
                ON CONFLICT (branch_id, medication_id) DO UPDATE SET
                    reorder_point = COALESCE(
                        CAST(:reorder_point AS NUMERIC(12,3)),
                        branch_inventory.reorder_point
                    ),
                    min_stock_level = COALESCE(
                        CAST(:min_stock_level AS NUMERIC(12,3)),
                        branch_inventory.min_stock_level
                    ),
                    max_stock_level = COALESCE(
                        CAST(:max_stock_level AS NUMERIC(12,3)),
                        branch_inventory.max_stock_level
                    ),
                    shelf_location = COALESCE(
                        CAST(:shelf_location AS VARCHAR(50)),
                        branch_inventory.shelf_location
                    ),
                    updated_by = :actor
                """),
            [
                {
                    "branch_id": branch_id,
                    "medication_id": med_id,
                    "actor": actor.id,
                    **vals,
                }
                for med_id, vals in stock_chunk
            ],
        )

    created_med_set = set(created_med_ids.values())
    touched_med_ids = list(created_med_set | set(field_updates))
    if touched_med_ids:
        touched_rows = (
            await session.execute(
                select(
                    Medication.id,
                    Medication.scientific_name,
                    Medication.trade_name,
                    Medication.trade_name_ar,
                ).where(Medication.id.in_(touched_med_ids), Medication.is_deleted.is_(False))
            )
        ).all()
        await ddi_service.sync_medications_ingredients_batch(
            session,
            [(r[0], r[1], r[2], r[3]) for r in touched_rows],
            actor_id=actor.id,
        )

    updated_count = len(
        set(field_updates) | set(price_updates) | (set(stock_updates) - created_med_set)
    )

    await audit_service.record(
        session,
        AuditAction.CATALOG_IMPORTED,
        actor=actor,
        branch_id=branch_id,
        entity_type="catalog",
        metadata={
            "created": len(created_med_ids),
            "updated": updated_count,
            "batches": applied_batches,
            "stock_settings": len(stock_updates),
            "quantity_total": str(quantity_total),
            "filename": filename,
        },
    )
    await session.commit()  # the ONE commit — all rows or none

    return {
        "branch_id": str(branch_id),
        "dry_run": False,
        "aborted": False,
        "total": len(rows),
        "created": len(created_med_ids),
        "updated": updated_count,
        "batches": applied_batches,
        "quantity_total": str(quantity_total),
        "rows": applied_rows[:50],
        "rejected": [],
    }
