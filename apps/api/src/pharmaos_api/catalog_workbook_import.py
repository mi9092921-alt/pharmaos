"""Import the pharmacy's inventory workbook as CATALOG, not as stock.

What this module is for: a real Egyptian pharmacy export (33,374 items, 18 columns,
plus a QA_Audit sheet that is already a review ledger) has to become a usable
catalog without inventing anything and without turning demo quantities into stock.

Three rules decide where a row goes, and each is a decision that was made
deliberately, not a default:

  1. A placeholder barcode is ABSENCE. "12345678", all zeros and any GTIN that fails
     its GS1 check digit are stored as NULL. A fake barcode is worse than no barcode:
     it makes every unscanned product look scannable and it collides with a real
     product the day that number is issued.
  2. A row whose licence holder cannot be named goes to quarantine, out of the
     active catalog, with its payload and the reason. "No Egyptian registration" is
     the user's rule; this module can only prove the weaker, checkable part of it
     (there is no licence holder at all), and says so in the report instead of
     pretending a registry check happened.
  3. The quantity / batch / expiry / shelf columns are DEMO values. They go to
     catalog_demo_stock, which no inventory query reads, and one command purges them.

Everything else is the pipeline from wave 3 slice 1: source -> normalize -> dedupe ->
validate -> review -> approve -> release. This module adds no product data, no
mapping table and no heuristics of its own beyond the three rules above.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import User
from pharmaos_api.services import audit_service
from pharmaos_api.services import catalog_pipeline as pipeline
from pharmaos_api.services.catalog_pipeline import support as pipeline_support
from pharmaos_api.services.catalog_pipeline.types import ABSENT_MARKERS, FACT_INVALID, FACT_READY

#: The import sheet and the ledger sheet inside the workbook.
IMPORT_SHEET = "Inventory_Import"
AUDIT_SHEET = "QA_Audit"

#: A row with no nameable licence holder cannot be given an Egyptian registration.
#: The workbook has no licence-holder column, so the manufacturer cell is the only
#: evidence of who holds the product, and a placeholder manufacturer means nobody.
QUARANTINE_REASON = "no_licence_holder"

#: Markers a spreadsheet uses to say "there is nothing in this cell".
_PLACEHOLDERS = {marker.casefold() for marker in ABSENT_MARKERS}


@dataclass
class ImportCounts:
    rows_read: int = 0
    accepted: int = 0
    quarantined: int = 0
    deduped: int = 0
    gtin_nulled: int = 0
    demo_stock_rows: int = 0
    facts_ready: int = 0
    facts_absent: int = 0
    facts_invalid: int = 0
    rows_duplicate: int = 0
    rows_missing_name: int = 0
    facts_conflicting: int = 0
    facts_invalid_rejected: int = 0
    abandoned_batches: list[str] = field(default_factory=list)
    conflicts_by_field: dict[str, int] = field(default_factory=dict)
    already_imported: bool = False
    batches: list[str] = field(default_factory=list)
    quarantine_by_reason: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "rows_read": self.rows_read,
            "accepted": self.accepted,
            "quarantined": self.quarantined,
            "deduped": self.deduped,
            "gtin_nulled": self.gtin_nulled,
            "demo_stock_rows": self.demo_stock_rows,
            "rows_duplicate": self.rows_duplicate,
            "rows_missing_name": self.rows_missing_name,
            "facts_conflicting": self.facts_conflicting,
            "facts_invalid_rejected": self.facts_invalid_rejected,
            "abandoned_batches": self.abandoned_batches,
            "conflicts_by_field": self.conflicts_by_field,
            "already_imported": self.already_imported,
            "facts_ready": self.facts_ready,
            "facts_absent": self.facts_absent,
            "facts_invalid": self.facts_invalid,
            "batches": self.batches,
            "quarantine_by_reason": self.quarantine_by_reason,
        }


def _json_scalar(value: Any) -> Any:
    """A spreadsheet cell as something the source checksum can carry.

    The pipeline hashes the rows exactly as they arrived, so a date becomes its ISO
    date and a Decimal becomes its plain string: the same cell must hash the same on
    every run, on every machine.
    """
    if isinstance(value, dt.datetime):
        return value.date().isoformat() if value.time() == dt.time(0) else value.isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def _cell(value: Any) -> str | None:
    if value is None:
        return None
    text_value = str(value).strip()
    if not text_value or text_value.casefold() in _PLACEHOLDERS:
        return None
    return text_value


def read_workbook(path: str | Path) -> list[dict[str, Any]]:
    """The import rows, with the QA_Audit ledger merged on the source row number.

    The ledger is what makes per-field provenance possible: it already says, per
    field, whether the value is VERIFIED / PARTIAL / UNVERIFIED / PLACEHOLDER /
    CONFLICT and where it came from. Merging it here means the pipeline stores the
    truth the pharmacy already established instead of re-deriving a weaker one.
    """
    workbook = load_workbook(str(path), read_only=True, data_only=True)
    if IMPORT_SHEET not in workbook.sheetnames:
        raise ValueError(f"The workbook has no {IMPORT_SHEET} sheet.")

    rows: list[dict[str, Any]] = []
    for record in _sheet_records(workbook[IMPORT_SHEET]):
        rows.append({key: _json_scalar(value) for key, value in record.items()})

    if AUDIT_SHEET in workbook.sheetnames:
        ledger = {
            str(record.get("source_row")): {
                key: _json_scalar(value) for key, value in record.items()
            }
            for record in _sheet_records(workbook[AUDIT_SHEET])
        }
        for index, row in enumerate(rows, start=1):
            companion = ledger.get(str(index))
            if companion is None:
                continue
            for key, value in companion.items():
                row.setdefault(key, value)
            row["qa_source_row"] = companion.get("source_row")
    workbook.close()
    return rows


def _sheet_records(sheet: Any) -> list[dict[str, Any]]:
    iterator = sheet.iter_rows(values_only=True)
    header = next(iterator, None)
    if not header:
        return []
    columns = [str(name).strip() if name is not None else "" for name in header]
    records: list[dict[str, Any]] = []
    for values in iterator:
        if values is None or all(value is None for value in values):
            continue
        record: dict[str, Any] = {}
        for index in range(min(len(columns), len(values))):
            if columns[index]:
                record[columns[index]] = values[index]
        records.append(record)
    return records


def quarantine_reason(row: dict[str, Any]) -> str | None:
    """Why this row cannot enter the active catalog, or None if it can.

    Only one thing is checkable from this workbook: whether anybody can be named as
    the licence holder. A missing or placeholder manufacturer means nobody can, so
    no Egyptian registration can be claimed for it. Anything stronger needs the EDA
    registry feed, which this slice does not have.
    """
    if _cell(row.get("manufacturer")) is None:
        return QUARANTINE_REASON
    return None


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    """A JSON-safe copy of the row for the quarantine record."""
    payload: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, dt.datetime | dt.date):
            payload[key] = value.isoformat()
        elif isinstance(value, Decimal):
            payload[key] = str(value)
        elif value is None or isinstance(value, str | int | float | bool):
            payload[key] = value
        else:
            payload[key] = str(value)
    return payload


async def _record_quarantine(
    session: AsyncSession,
    *,
    batch_id: uuid.UUID,
    source_row: int,
    row: dict[str, Any],
    reason: str,
    actor: User | None,
) -> None:
    await session.execute(
        text(
            "INSERT INTO catalog_quarantine"
            " (batch_id, source_row, internal_code, trade_name_en, trade_name_ar,"
            "  manufacturer, reason_code, reason_detail, payload, created_by, updated_by)"
            " VALUES (:batch, :row, :code, :en, :ar, :manufacturer, :reason, :detail,"
            "         cast(:payload AS jsonb), :actor, :actor)"
            " ON CONFLICT (batch_id, source_row) DO NOTHING"
        ).bindparams(
            batch=batch_id,
            row=source_row,
            code=_cell(row.get("internal_code")),
            en=_cell(row.get("trade_name_en")),
            ar=_cell(row.get("trade_name_ar")),
            manufacturer=_cell(row.get("manufacturer")),
            reason=reason,
            detail=(
                "No licence holder is recorded for this row, so no Egyptian registration "
                "can be claimed for it. Kept with its payload; release it when the holder "
                "is known."
            ),
            payload=json.dumps(_payload(row), ensure_ascii=False, default=str),
            actor=actor.id if actor is not None else None,
        )
    )


async def _record_demo_stock(
    session: AsyncSession,
    *,
    batch_id: uuid.UUID,
    source_row: int,
    row: dict[str, Any],
    medication_id: uuid.UUID,
    actor: User | None,
) -> None:
    quantity = row.get("quantity")
    try:
        quantity_value = Decimal(str(quantity)) if quantity is not None else Decimal("0")
    except Exception:  # noqa: BLE001 - a demo quantity is never worth failing an import
        quantity_value = Decimal("0")
    purchase_price = row.get("purchase_price")
    try:
        purchase_value = Decimal(str(purchase_price)) if purchase_price is not None else None
    except Exception:  # noqa: BLE001
        purchase_value = None
    expiry = row.get("expiry_date")
    expiry_value: dt.date | None = None
    if isinstance(expiry, dt.datetime):
        expiry_value = expiry.date()
    elif isinstance(expiry, dt.date):
        expiry_value = expiry
    elif isinstance(expiry, str):
        try:
            expiry_value = dt.date.fromisoformat(expiry[:10])
        except ValueError:
            expiry_value = None

    await session.execute(
        text(
            "INSERT INTO catalog_demo_stock"
            " (batch_id, source_row, medication_id, branch_name, batch_number, expiry_date,"
            "  quantity, purchase_price, shelf_location, created_by, updated_by)"
            " VALUES (:batch, :row, :medication, :branch, :number, :expiry, :qty, :purchase,"
            "         :shelf, :actor, :actor)"
            " ON CONFLICT (batch_id, source_row) DO NOTHING"
        ).bindparams(
            batch=batch_id,
            row=source_row,
            medication=medication_id,
            branch=_cell(row.get("branch")),
            number=_cell(row.get("batch_number")),
            expiry=expiry_value,
            qty=quantity_value,
            purchase=purchase_value,
            shelf=_cell(row.get("shelf_location")),
            actor=actor.id if actor is not None else None,
        )
    )


async def _fact_counts(session: AsyncSession, batch_id: uuid.UUID) -> dict[str, int]:
    row = (
        await session.execute(
            text(
                "SELECT"
                " COUNT(*) FILTER (WHERE status = 'ready'),"
                " COUNT(*) FILTER (WHERE status = 'absent'),"
                " COUNT(*) FILTER (WHERE status = 'invalid'),"
                " COUNT(*) FILTER (WHERE status = 'duplicate')"
                " FROM catalog_batch_facts WHERE batch_id = :b"
            ).bindparams(b=batch_id)
        )
    ).one()
    return {
        "ready": int(row[0]),
        "absent": int(row[1]),
        "invalid": int(row[2]),
        "duplicate": int(row[3]),
    }


async def _accept_everything(
    session: AsyncSession, *, actor: User, batch: Any
) -> tuple[int, dict[str, int], int]:
    """Accept every ready fact.

    The QA_Audit sheet already did the review work: a value is VERIFIED only when it
    has a source URL, PARTIAL when a third-party dataset backs it, UNVERIFIED when
    nobody does. This step carries that verdict into the pipeline's decision field,
    it does not upgrade anything: verified stays verified, everything else stays
    partial, and a fact without a value was never ready in the first place.
    """
    ready = (
        await session.execute(
            text(
                "SELECT id, provenance, value_state, field, status, issues"
                " FROM catalog_batch_facts"
                " WHERE batch_id = :b AND status IN (:s, :i) ORDER BY created_at"
            ).bindparams(b=batch.id, s=FACT_READY, i=FACT_INVALID)
        )
    ).all()
    decisions = []
    conflicts = 0
    conflicts_by_field: dict[str, int] = {}
    invalid_rejected = 0
    for fact_id, provenance, value_state, fact_field, fact_status, issues in ready:
        if fact_status == FACT_INVALID:
            codes = sorted(
                {str(issue.get("code")) for issue in (issues or []) if issue.get("code")}
            )
            decisions.append(
                pipeline.ReviewDecision(
                    fact_id=fact_id,
                    decision="reject",
                    reason=(
                        f"The pipeline could not validate this {fact_field} value"
                        + (f" ({', '.join(codes)})" if codes else "")
                        + "; it is not stored."
                    ),
                )
            )
            invalid_rejected += 1
            continue
        if value_state == "conflict":
            # Two rows of the workbook give different values for the same product
            # (a second scientific name, a different pack unit). The import does
            # not pick a winner: the fact is rejected with the reason, so the
            # value never reaches the catalog and the disagreement stays visible.
            decisions.append(
                pipeline.ReviewDecision(
                    fact_id=fact_id,
                    decision="reject",
                    reason=(
                        f"Rows in this workbook disagree on {fact_field} for the same "
                        "product. The import does not pick a winner; a pharmacist has to "
                        "settle it before either value is stored."
                    ),
                )
            )
            conflicts += 1
            conflicts_by_field[fact_field] = conflicts_by_field.get(fact_field, 0) + 1
            continue
        source_url = (provenance or {}).get("source_url")
        decisions.append(
            pipeline.ReviewDecision(
                fact_id=fact_id,
                decision="accept_verified" if source_url else "accept_partial",
            )
        )
    await pipeline.stage_review(session, actor=actor, batch=batch, decisions=decisions)
    return conflicts, conflicts_by_field, invalid_rejected


async def _abandon_interrupted(session: AsyncSession, *, checksum: str, actor: User) -> list[str]:
    """Close attempts at this exact source that never reached the catalog.

    A stage commits its own advance, so a run that is killed mid-pipeline leaves a
    batch parked in review. That batch holds no product data (nothing is applied
    until release), but it does hold quarantine rows for the same source rows. On a
    retry the rows are re-quarantined by the new batch, so the old copies are
    discarded here and the old batch is marked 'abandoned', which is what the status
    is for.
    """
    parked = (
        await session.execute(
            text(
                "SELECT id, batch_code, status FROM catalog_batches"
                " WHERE source_checksum = :c AND NOT is_deleted AND status <> 'released'"
                " ORDER BY created_at"
            ).bindparams(c=checksum)
        )
    ).all()
    codes: list[str] = []
    for batch_id, batch_code, status in parked:
        await session.execute(
            text(
                # The decision columns arrived with 20261210001300: a row that leaves
                # 'quarantined' without a person deciding it is recorded as superseded,
                # naming who ran the import that replaced it. Anything else would put a
                # reviewer's name on a decision nobody made.
                "UPDATE catalog_quarantine SET status = 'discarded',"
                " decision = 'superseded', decided_by = :u, decided_at = NOW(),"
                " updated_by = :u, updated_at = NOW()"
                " WHERE batch_id = :b AND status = 'quarantined'"
            ).bindparams(b=batch_id, u=actor.id)
        )
        await session.execute(
            text(
                "UPDATE catalog_batches SET status = 'abandoned', updated_at = NOW(),"
                " updated_by = :u WHERE id = :b"
            ).bindparams(b=batch_id, u=actor.id)
        )
        await audit_service.record(
            session,
            AuditAction.CATALOG_BATCH_STAGED,
            actor=actor,
            entity_type="catalog_batch",
            entity_id=batch_id,
            metadata={"abandoned_from": status, "reason": "interrupted_attempt_superseded"},
        )
        codes.append(batch_code)
    if codes:
        await session.flush()
    return codes


async def import_workbook(
    session: AsyncSession,
    *,
    actor: User,
    path: str | Path,
    dry_run: bool = False,
    limit: int | None = None,
    offset: int = 0,
    source_ref: str | None = None,
) -> ImportCounts:
    """Run the workbook through the pipeline.

    A dry run executes every stage for real and then rolls the transaction back, so
    the counts it reports come from the same code that would write the data. Nothing
    survives a dry run except this dict.
    """
    counts = ImportCounts()
    all_rows = read_workbook(path)
    window = all_rows[offset:] if offset else all_rows
    rows = window[:limit] if limit is not None else window
    counts.rows_read = len(rows)

    accepted_rows: list[dict[str, Any]] = []
    quarantined: list[tuple[int, dict[str, Any], str]] = []
    for index, row in enumerate(rows, start=offset + 1):
        reason = quarantine_reason(row)
        if reason is None:
            accepted_rows.append(row)
        else:
            quarantined.append((index, row, reason))

    counts.quarantined = len(quarantined)
    for _, _, reason in quarantined:
        counts.quarantine_by_reason[reason] = counts.quarantine_by_reason.get(reason, 0) + 1

    reference = source_ref or Path(path).name
    # Already released once: report it and insert nothing (the second-run proof).
    digest = pipeline.source.checksum([dict(row) for row in accepted_rows])
    released_batch = (
        await session.execute(
            text(
                "SELECT batch_code FROM catalog_batches WHERE source_checksum = :digest"
                " AND status = 'released' AND NOT is_deleted LIMIT 1"
            ).bindparams(digest=digest)
        )
    ).scalar_one_or_none()
    # An earlier attempt with these exact rows that never released was interrupted
    # (the process died between stages, and every stage commits its own advance).
    # It applies nothing, but its quarantine rows would double-count the same rows,
    # so they are discarded and the batch is marked abandoned before this run.
    counts.abandoned_batches = await _abandon_interrupted(session, checksum=digest, actor=actor)
    if released_batch is not None:
        # Commit, do not roll back: the only writes in this path are the abandonment
        # of an interrupted twin attempt, and that cleanup has to survive.
        await session.commit()
        counts.already_imported = True
        counts.accepted = len(accepted_rows)
        counts.batches.append(str(released_batch))
        return counts
    try:
        batch = await pipeline.stage_source(
            session,
            actor=actor,
            source_kind="file",
            rows=accepted_rows,
            source_ref=reference,
            note="Workbook import: catalog data only; demo stock separated.",
            commit=False,
        )
    except ApiError as error:
        if error.code != ErrorCode.CATALOG_BATCH_DUPLICATE_SOURCE:
            raise
        # Same bytes, same rows: this workbook was already imported. Inserting
        # nothing is the correct outcome, and the counts say so.
        await session.rollback()
        counts.already_imported = True
        counts.accepted = len(accepted_rows)
        return counts
    counts.batches.append(batch.batch_code)
    for stage in (pipeline.stage_normalize, pipeline.stage_dedupe, pipeline.stage_validate):
        batch = await pipeline_support.get_batch(session, batch.id)
        await stage(session, actor=actor, batch=batch, commit=False)

    for source_row, row, reason in quarantined:
        await _record_quarantine(
            session, batch_id=batch.id, source_row=source_row, row=row, reason=reason, actor=actor
        )

    fact_counts = await _fact_counts(session, batch.id)
    counts.facts_ready = fact_counts["ready"]
    counts.facts_absent = fact_counts["absent"]
    counts.facts_invalid = fact_counts["invalid"]
    counts.deduped = fact_counts["duplicate"]
    row_counts = (
        await session.execute(
            text(
                "SELECT"
                " COUNT(*) FILTER (WHERE status = 'rejected'),"
                " COUNT(*) FILTER (WHERE status = 'normalized')"
                " FROM catalog_batch_rows WHERE batch_id = :b"
            ).bindparams(b=batch.id)
        )
    ).one()
    counts.rows_missing_name = int(row_counts[0])
    counts.rows_duplicate = (
        await session.execute(
            text(
                "SELECT COUNT(DISTINCT row_id) FROM catalog_batch_facts"
                " WHERE batch_id = :b AND status = 'duplicate'"
            ).bindparams(b=batch.id)
        )
    ).scalar_one()

    counts.gtin_nulled = (
        await session.execute(
            text(
                "SELECT COUNT(*) FROM catalog_batch_facts WHERE batch_id = :b"
                " AND field = 'gtin'"
                " AND (value_json IS NULL OR value_json = 'null'::jsonb)"
            ).bindparams(b=batch.id)
        )
    ).scalar_one()

    if dry_run:
        batch = await pipeline_support.get_batch(session, batch.id)
        conflicts, by_field, invalid = await _accept_everything(session, actor=actor, batch=batch)
        counts.facts_conflicting = conflicts
        counts.conflicts_by_field = by_field
        counts.facts_invalid_rejected = invalid
        await session.rollback()
        counts.accepted = len(accepted_rows)
        return counts

    batch = await pipeline_support.get_batch(session, batch.id)
    conflicts, by_field, invalid = await _accept_everything(session, actor=actor, batch=batch)
    counts.facts_conflicting = conflicts
    counts.conflicts_by_field = by_field
    counts.facts_invalid_rejected = invalid
    batch = await pipeline_support.get_batch(session, batch.id)
    await pipeline.stage_approve(session, actor=actor, batch=batch, commit=False)
    batch = await pipeline_support.get_batch(session, batch.id)
    await pipeline.stage_release(session, actor=actor, batch=batch, commit=False)

    # Demo stock: one row per released product, in the table nothing else reads.
    released = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (r.row_number) r.row_number, f.target_id"
                " FROM catalog_batch_facts f"
                " JOIN catalog_batch_rows r ON r.id = f.row_id"
                " WHERE f.batch_id = :b AND f.entity_kind = 'product_identity'"
                "   AND f.target_id IS NOT NULL AND f.status = 'applied'"
                " ORDER BY r.row_number, f.id"
            ).bindparams(b=batch.id)
        )
    ).all()
    # catalog_batch_rows.row_number restarts at 1 for every batch, and only the
    # accepted rows are staged, so the map is built from accepted rows.
    row_by_number = dict(enumerate(accepted_rows, start=1))
    for source_row, medication_id in released:
        stock_row = row_by_number.get(int(source_row))
        if stock_row is None:
            continue
        await _record_demo_stock(
            session,
            batch_id=batch.id,
            source_row=int(source_row),
            row=stock_row,
            medication_id=uuid.UUID(str(medication_id)),
            actor=actor,
        )
        counts.demo_stock_rows += 1

    await audit_service.record(
        session,
        AuditAction.CATALOG_WORKBOOK_IMPORTED,
        actor=actor,
        entity_type="catalog_batch",
        entity_id=batch.id,
        metadata={
            "source_ref": reference,
            "rows_read": counts.rows_read,
            "accepted": len(accepted_rows),
            "quarantined": counts.quarantined,
            "deduped": counts.deduped,
            "gtin_nulled": counts.gtin_nulled,
            "demo_stock_rows": counts.demo_stock_rows,
            "facts_conflicting": counts.facts_conflicting,
        },
    )
    await session.commit()
    counts.accepted = len(accepted_rows)
    return counts


async def purge_demo_stock(
    session: AsyncSession, *, actor: User, batch_id: uuid.UUID | None = None
) -> int:
    """Remove demo stock: one batch, or all of it when no batch is named."""
    if batch_id is None:
        removed = (
            await session.execute(text("SELECT catalog_demo_stock_purge_all()"))
        ).scalar_one()
    else:
        removed = (
            await session.execute(
                text("SELECT catalog_demo_stock_purge(:b)").bindparams(b=batch_id)
            )
        ).scalar_one()
    await audit_service.record(
        session,
        AuditAction.CATALOG_DEMO_STOCK_PURGED,
        actor=actor,
        entity_type="catalog_demo_stock",
        entity_id=batch_id,
        metadata={"removed": int(removed)},
    )
    await session.commit()
    return int(removed)
