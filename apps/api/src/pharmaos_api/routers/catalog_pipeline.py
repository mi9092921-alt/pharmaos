"""Catalog pipeline + identity/price/completeness endpoints (WAVE 3 / slice 1).

  stage / normalize / dedupe / validate / review = catalog.import
  approve / release / rollback                  = catalog.approve
  read batches, ledger, completeness            = inventory.view
  read a pack's price history                   = catalog.export (financial-ish,
                                                  and already super_admin only)

The batch body accepts either parsed rows (`rows`) or an uploaded workbook
(`file`), because the pharmacy's own file is the real input: the Inventory_Import
sheet carries the catalog columns and, when present, the QA_Audit sheet carries
the per-field review state the pipeline stores as provenance.
"""

from __future__ import annotations

import io
import uuid
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import CatalogBatch, CatalogBatchFact, MedicationPackaging, User
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import catalog_completeness_service as completeness
from pharmaos_api.services import catalog_identity_service as identity_service
from pharmaos_api.services import catalog_pipeline as pipeline
from pharmaos_api.services import catalog_price_service as price_service
from pharmaos_api.services.catalog_pipeline import support as pipeline_support
from pharmaos_api.services.catalog_pipeline.review import ReviewDecision
from pharmaos_api.timeutil import pharmacy_today
from pharmaos_api.uploads import read_capped

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog-pipeline"])

MAX_WORKBOOK_BYTES = 32 * 1024 * 1024

_view = Depends(require_permission("inventory.view"))
_stage = Depends(require_permission("catalog.import"))
_approve = Depends(require_permission("catalog.approve"))


class BatchIn(BaseModel):
    source_kind: str = Field(default="file", max_length=20)
    source_ref: str | None = Field(default=None, max_length=255)
    note: str | None = Field(default=None, max_length=500)
    rows: list[dict[str, Any]] | None = None


class DecisionIn(BaseModel):
    fact_id: uuid.UUID
    decision: str = Field(max_length=16)
    reason: str | None = Field(default=None, max_length=300)


class ReviewIn(BaseModel):
    decisions: list[DecisionIn]
    note: str | None = Field(default=None, max_length=500)


class RollbackIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class IdentityIn(BaseModel):
    trade_name_en: str | None = Field(default=None, max_length=255)
    trade_name_ar: str | None = Field(default=None, max_length=255)
    scientific_name: str | None = Field(default=None, max_length=255)
    manufacturer: str | None = Field(default=None, max_length=255)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    classification: str | None = Field(default=None, max_length=100)
    dosage_form: str | None = Field(default=None, max_length=50)
    route: str | None = Field(default=None, max_length=50)
    strength_text: str | None = Field(default=None, max_length=50)


class PriceIn(BaseModel):
    selling_price: Decimal = Field(ge=0, le=Decimal("100000000"))
    purchase_price: Decimal | None = Field(default=None, ge=0)
    public_price: Decimal | None = Field(default=None, ge=0)
    price_source: str = Field(default="manual", max_length=20)
    branch_id: uuid.UUID | None = None
    effective_date: str | None = None
    note: str | None = Field(default=None, max_length=500)
    source_url: str | None = Field(default=None, max_length=1000)


def _batch_out(batch: CatalogBatch) -> dict[str, Any]:
    return {
        "id": str(batch.id),
        "batch_code": batch.batch_code,
        "status": batch.status,
        "source_kind": batch.source_kind,
        "source_ref": batch.source_ref,
        "source_checksum": batch.source_checksum,
        "row_count": batch.row_count,
        "fact_count": batch.fact_count,
        "issue_count": batch.issue_count,
        "staged_at": batch.staged_at.isoformat() if batch.staged_at else None,
        "normalized_at": batch.normalized_at.isoformat() if batch.normalized_at else None,
        "deduped_at": batch.deduped_at.isoformat() if batch.deduped_at else None,
        "validated_at": batch.validated_at.isoformat() if batch.validated_at else None,
        "reviewed_at": batch.reviewed_at.isoformat() if batch.reviewed_at else None,
        "approved_at": batch.approved_at.isoformat() if batch.approved_at else None,
        "released_at": batch.released_at.isoformat() if batch.released_at else None,
        "rolled_back_at": batch.rolled_back_at.isoformat() if batch.rolled_back_at else None,
        "rollback_reason": batch.rollback_reason,
        "submitted_by": str(batch.submitted_by) if batch.submitted_by else None,
        "approved_by": str(batch.approved_by) if batch.approved_by else None,
        "released_by": str(batch.released_by) if batch.released_by else None,
    }


def _fact_out(fact: CatalogBatchFact) -> dict[str, Any]:
    return {
        "id": str(fact.id),
        "row_id": str(fact.row_id),
        "entity_kind": fact.entity_kind,
        "field": fact.field,
        "value": fact.value_json,
        "normalized_value": fact.normalized_value,
        "status": fact.status,
        "value_state": fact.value_state,
        "match_level": fact.match_level,
        "decision": fact.decision,
        "decision_reason": fact.decision_reason,
        "issues": fact.issues,
        "provenance": fact.provenance,
        "target_id": str(fact.target_id) if fact.target_id else None,
    }


def _rows_from_workbook(raw: bytes, filename: str) -> list[dict[str, Any]]:
    """Read the pharmacy's workbook: the import sheet plus the QA_Audit ledger.

    The two sheets are merged on the source row number, so every fact the pipeline
    creates can carry the review state and the source URL the audit sheet already
    recorded. A plain CSV/XLSX with only the 18 catalog columns also works: the QA
    columns are then simply absent.
    """
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    if not workbook.sheetnames:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="The workbook has no sheets.")

    import_sheet = (
        "Inventory_Import" if "Inventory_Import" in workbook.sheetnames else workbook.sheetnames[0]
    )
    rows = _sheet_rows(workbook[import_sheet])
    if not rows:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message=f"{import_sheet} is empty.")

    audit_sheet = "QA_Audit" if "QA_Audit" in workbook.sheetnames else None
    if audit_sheet:
        audit_rows = _sheet_rows(workbook[audit_sheet])
        by_row: dict[str, dict[str, Any]] = {}
        for audit in audit_rows:
            source_row = audit.get("source_row")
            if source_row is not None:
                by_row[str(source_row)] = audit
        for index, row in enumerate(rows, start=1):
            companion = by_row.get(str(index)) or by_row.get(str(row.get("internal_code")))
            if companion:
                for key, value in companion.items():
                    row.setdefault(key, value)
    for row in rows:
        row["__source_file"] = filename
    return rows


def _sheet_rows(sheet: Any) -> list[dict[str, Any]]:
    iterator = sheet.iter_rows(values_only=True)
    header = next(iterator, None)
    if not header:
        return []
    columns = [str(name).strip() if name is not None else "" for name in header]
    result: list[dict[str, Any]] = []
    for values in iterator:
        if values is None or all(value is None for value in values):
            continue
        row = {
            columns[index]: values[index]
            for index in range(min(len(columns), len(values)))
            if columns[index]
        }
        result.append(row)
    return result


@router.post("/pipeline/batches")
async def create_batch(
    request: Request,
    body: BatchIn | None = None,
    file: UploadFile | None = File(default=None),
    source_kind: str | None = Form(default=None),
    source_ref: str | None = Form(default=None),
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _stage,
) -> dict[str, object]:
    """Stage a batch from parsed rows or from an uploaded workbook."""
    enforce_csrf(request)
    rows: list[dict[str, Any]]
    kind = body.source_kind if body is not None else (source_kind or "file")
    reference = body.source_ref if body is not None else source_ref
    note = body.note if body is not None else None
    if file is not None:
        raw = await read_capped(request, file, MAX_WORKBOOK_BYTES)
        rows = _rows_from_workbook(raw, file.filename or "upload")
        reference = reference or file.filename
        kind = source_kind or kind or "file"
    elif body is not None and body.rows:
        rows = body.rows
    else:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="Send either a workbook file or a rows array.",
        )
    batch = await pipeline.stage_source(
        session,
        actor=actor,
        source_kind=kind,
        rows=rows,
        source_ref=reference,
        note=note,
    )
    return success_envelope(_batch_out(batch))


@router.get("/pipeline/batches")
async def list_batches(
    session: AsyncSession = Depends(get_session),
    limit: int = Query(default=50, ge=1, le=200),
    _: None = _view,
) -> dict[str, object]:
    rows = (
        await session.execute(
            select(CatalogBatch)
            .where(CatalogBatch.is_deleted.is_(False))
            .order_by(CatalogBatch.staged_at.desc())
            .limit(limit)
        )
    ).scalars()
    return success_envelope([_batch_out(batch) for batch in rows])


@router.get("/pipeline/batches/{batch_id}")
async def get_batch(
    batch_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    include_facts: bool = Query(default=True),
    _: None = _view,
) -> dict[str, object]:
    batch = await pipeline_support.get_batch(session, batch_id)
    payload: dict[str, Any] = _batch_out(batch)
    if include_facts:
        facts = (
            await session.execute(
                select(CatalogBatchFact)
                .where(CatalogBatchFact.batch_id == batch.id)
                .order_by(CatalogBatchFact.created_at)
                .limit(500)
            )
        ).scalars()
        payload["facts"] = [_fact_out(fact) for fact in facts]
    return success_envelope(payload)


@router.get("/pipeline/batches/{batch_id}/ledger")
async def get_ledger(
    batch_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    limit: int = Query(default=200, ge=1, le=1000),
    _: None = _view,
) -> dict[str, object]:
    """The review ledger, in the shape the pharmacy's QA_Audit sheet uses."""
    from sqlalchemy import text

    rows = (
        await session.execute(
            text(
                "SELECT source_row, internal_code, trade_name_en, trade_name_ar, row_status,"
                " field, value_json, value_state, match_level, fact_status, decision,"
                " source_kind, source_ref, source_url, source_column, captured_at"
                " FROM catalog_batch_review_ledger WHERE batch_id = :batch_id"
                " ORDER BY source_row, field LIMIT :limit"
            ).bindparams(batch_id=batch_id, limit=limit)
        )
    ).all()
    return success_envelope(
        [
            {
                "source_row": row[0],
                "internal_code": row[1],
                "trade_name_en": row[2],
                "trade_name_ar": row[3],
                "row_status": row[4],
                "field": row[5],
                "value": row[6],
                "value_state": row[7],
                "match_level": row[8],
                "fact_status": row[9],
                "decision": row[10],
                "source_kind": row[11],
                "source_ref": row[12],
                "source_url": row[13],
                "source_column": row[14],
                "captured_at": row[15],
            }
            for row in rows
        ]
    )


@router.post("/pipeline/batches/{batch_id}/normalize")
async def normalize_batch(
    batch_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _stage,
) -> dict[str, object]:
    enforce_csrf(request)
    batch = await pipeline_support.get_batch(session, batch_id)
    result = await pipeline.stage_normalize(session, actor=actor, batch=batch)
    return success_envelope({**_batch_out(batch), **result})


@router.post("/pipeline/batches/{batch_id}/dedupe")
async def dedupe_batch(
    batch_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _stage,
) -> dict[str, object]:
    enforce_csrf(request)
    batch = await pipeline_support.get_batch(session, batch_id)
    result = await pipeline.stage_dedupe(session, actor=actor, batch=batch)
    return success_envelope({**_batch_out(batch), **result})


@router.post("/pipeline/batches/{batch_id}/validate")
async def validate_batch(
    batch_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _stage,
) -> dict[str, object]:
    enforce_csrf(request)
    batch = await pipeline_support.get_batch(session, batch_id)
    result = await pipeline.stage_validate(session, actor=actor, batch=batch)
    return success_envelope({**_batch_out(batch), **result})


@router.post("/pipeline/batches/{batch_id}/review")
async def review_batch(
    batch_id: uuid.UUID,
    body: ReviewIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _stage,
) -> dict[str, object]:
    enforce_csrf(request)
    batch = await pipeline_support.get_batch(session, batch_id)
    result = await pipeline.stage_review(
        session,
        actor=actor,
        batch=batch,
        decisions=[
            ReviewDecision(fact_id=item.fact_id, decision=item.decision, reason=item.reason)
            for item in body.decisions
        ],
        note=body.note,
    )
    return success_envelope({**_batch_out(batch), **result})


@router.post("/pipeline/batches/{batch_id}/approve")
async def approve_batch(
    batch_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _approve,
) -> dict[str, object]:
    enforce_csrf(request)
    batch = await pipeline_support.get_batch(session, batch_id)
    result = await pipeline.stage_approve(session, actor=actor, batch=batch)
    return success_envelope({**_batch_out(batch), **result})


@router.post("/pipeline/batches/{batch_id}/release")
async def release_batch(
    batch_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _approve,
) -> dict[str, object]:
    enforce_csrf(request)
    batch = await pipeline_support.get_batch(session, batch_id)
    result = await pipeline.stage_release(session, actor=actor, batch=batch)
    return success_envelope({**_batch_out(batch), **result})


@router.post("/pipeline/batches/{batch_id}/rollback")
async def rollback_batch(
    batch_id: uuid.UUID,
    body: RollbackIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _approve,
) -> dict[str, object]:
    enforce_csrf(request)
    batch = await pipeline_support.get_batch(session, batch_id)
    result = await pipeline.stage_rollback(session, actor=actor, batch=batch, reason=body.reason)
    return success_envelope({**_batch_out(batch), **result})


@router.get("/medications/{medication_id}/identity")
async def get_identity(
    medication_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    identity = await identity_service.get_identity(session, medication_id)
    if identity is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404, message="This product has no identity record.")
    ingredients = await identity_service.get_ingredients(session, identity.id)
    packs = await identity_service.get_pack_identities(session, medication_id)
    return success_envelope(
        {
            "identity": {
                "id": str(identity.id),
                "medication_id": str(identity.medication_id),
                "trade_name_en": identity.trade_name_en,
                "trade_name_ar": identity.trade_name_ar,
                "scientific_name": identity.scientific_name,
                "manufacturer": identity.manufacturer,
                "country_code": identity.country_code,
                "classification": identity.classification,
                "dosage_form": identity.dosage_form,
                "route": identity.route,
                "strength_text": identity.strength_text,
                "eda_registration_no": identity.eda_registration_no,
                "identity_source": identity.identity_source,
                "identity_version": identity.identity_version,
            },
            "ingredients": [
                {
                    "position": item.position,
                    "name": item.ingredient_name,
                    "strength_value": (
                        str(item.strength_value) if item.strength_value is not None else None
                    ),
                    "strength_unit": item.strength_unit,
                    "is_primary": item.is_primary,
                }
                for item in ingredients
            ],
            "packs": [
                {
                    "packaging_id": str(pack.packaging_id),
                    "pack_size": str(pack.pack_size),
                    "pack_unit": pack.pack_unit,
                    "base_unit": pack.base_unit,
                    "base_unit_qty": str(pack.base_unit_qty),
                    "gtin": pack.gtin,
                    "pack_source": pack.pack_source,
                }
                for pack in packs
            ],
        }
    )


@router.put("/medications/{medication_id}/identity")
async def put_identity(
    medication_id: uuid.UUID,
    body: IdentityIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _stage,
) -> dict[str, object]:
    """Correct the definition. This path cannot touch a price: it has no price."""
    enforce_csrf(request)
    from pharmaos_api.models import Medication

    medication = (
        await session.execute(select(Medication).where(Medication.id == medication_id))
    ).scalar_one_or_none()
    if medication is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404, message="Medication not found.")
    values = {key: value for key, value in body.model_dump().items() if value is not None}
    identity = await identity_service.upsert_identity(
        session, actor=actor, medication=medication, values=values, source="manual"
    )
    return success_envelope(
        {
            "id": str(identity.id),
            "identity_version": identity.identity_version,
            "trade_name_en": identity.trade_name_en,
        }
    )


@router.get("/packaging/{packaging_id}/prices")
async def get_prices(
    packaging_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    branch_id: uuid.UUID | None = Query(default=None),
    _: None = _view,
) -> dict[str, object]:
    versions = await price_service.price_history(
        session, packaging_id=packaging_id, branch_id=branch_id
    )
    return success_envelope(
        [
            {
                "id": str(version.id),
                "version_no": version.version_no,
                "selling_price": str(version.selling_price),
                "previous_selling_price": (
                    str(version.previous_selling_price)
                    if version.previous_selling_price is not None
                    else None
                ),
                "purchase_price": (
                    str(version.purchase_price) if version.purchase_price is not None else None
                ),
                "public_price": (
                    str(version.public_price) if version.public_price is not None else None
                ),
                "price_source": version.price_source,
                "effective_date": version.effective_date.isoformat(),
                "last_verified_at": (
                    version.last_verified_at.isoformat() if version.last_verified_at else None
                ),
                "approved_by": str(version.approved_by) if version.approved_by else None,
                "approved_kind": version.approved_kind,
                "superseded_at": (
                    version.superseded_at.isoformat() if version.superseded_at else None
                ),
                "branch_id": str(version.branch_id) if version.branch_id else None,
                "batch_id": str(version.batch_id) if version.batch_id else None,
                "note": version.note,
            }
            for version in versions
        ]
    )


@router.post("/packaging/{packaging_id}/prices")
async def post_price(
    packaging_id: uuid.UUID,
    body: PriceIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _stage,
) -> dict[str, object]:
    """Record a new price version. The old one is closed, never overwritten."""
    enforce_csrf(request)
    packaging = (
        await session.execute(
            select(MedicationPackaging).where(
                MedicationPackaging.id == packaging_id,
                MedicationPackaging.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if packaging is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404, message="Packaging level not found.")
    import datetime as dt

    effective = (
        dt.date.fromisoformat(body.effective_date) if body.effective_date else pharmacy_today()
    )
    version = await price_service.record_price(
        session,
        actor=actor,
        packaging_id=packaging_id,
        selling_price=body.selling_price,
        purchase_price=body.purchase_price,
        public_price=body.public_price,
        price_source=body.price_source,
        branch_id=body.branch_id,
        effective_date=effective,
        note=body.note,
        source_url=body.source_url,
        last_verified_at=dt.datetime.now(dt.UTC) if body.source_url else None,
    )
    return success_envelope(
        {
            "id": str(version.id),
            "version_no": version.version_no,
            "selling_price": str(version.selling_price),
            "previous_selling_price": (
                str(version.previous_selling_price)
                if version.previous_selling_price is not None
                else None
            ),
        }
    )


@router.get("/completeness/items")
async def completeness_items(
    session: AsyncSession = Depends(get_session),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _: None = _view,
) -> dict[str, object]:
    return success_envelope(await completeness.item_rows(session, limit=limit, offset=offset))


@router.get("/completeness/branch/{branch_id}")
async def completeness_branch(
    branch_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    worst: int = Query(default=10, ge=0, le=100),
    _: None = _view,
) -> dict[str, object]:
    return success_envelope(
        await completeness.branch_dashboard(session, branch_id=branch_id, limit=worst)
    )


@router.get("/completeness/items/{medication_id}")
async def completeness_item(
    medication_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    item = await completeness.item_completeness(session, medication_id=medication_id)
    if item is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404, message="No completeness row for this product.")
    return success_envelope(item)
