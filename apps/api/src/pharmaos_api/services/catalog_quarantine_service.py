"""The quarantine review path: a person decides about a held row, and the decision
says who and when.

The import (catalog_workbook_import) holds a row when it cannot name the licence
holder, because without one nobody can claim an Egyptian registration for the
product. Holding it is not a verdict: the row is real, and the pharmacist is the
only one who can say whether it belongs on his shelf. This module is that
conversation.

Four decisions, and each one is a different act:

  accept        the row is right as it stands, and the reason for holding it is gone
                (somebody corrected the manufacturer in the source, and the reviewer
                re-reads it). The row goes through the same pipeline an import uses.
  correct       the row is right except for the fields the reviewer fixed. The
                payload he accepted is kept next to the payload that was held, so
                the change he made is the record.
  same_product  the row is a product the catalog already holds. Nothing is written
                to that product: recognizing a row is not permission to rewrite
                another product's data. The row records which product it was
                recognized as, and leaves the queue.
  reject        the row does not belong in this pharmacy's catalog. A reason is
                required: the next person to see the row reads that reason, not the
                name of whoever clicked.

Why acceptance runs the pipeline instead of inserting a product: a product has one
write path in this system (source -> normalize -> dedupe -> validate -> review ->
approve -> release), and every one of those stages exists because a straight
INSERT got something wrong.

Why acceptance REFUSES when the name is already taken instead of quietly updating
that product: the catalog's identity is the folded trade name, so a row that folds
onto an existing product IS that product as far as this system can prove — and
proving that is all it proves. Updating it would rewrite a product the pharmacist
never opened, from a row he only said was real. So the acceptance stops and says
which product already holds the name; the reviewer then either recognizes the row
as that product (nothing written) or rejects it. A second product with the same
identity is never created, and an existing one is never changed behind his back.

What "who and when" rests on:
  catalog_quarantine.decided_by / decided_at   the row itself, NOT NULL on release
  catalog_batch_events                          the acceptance batch, stage by stage
  audit_logs                                    append-only, one entry per decision
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.catalog_workbook_import import quarantine_reason
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import User
from pharmaos_api.services import audit_service
from pharmaos_api.services import catalog_pipeline as pipeline
from pharmaos_api.services.catalog_pipeline import support as pipeline_support
from pharmaos_api.services.catalog_pipeline.review import ReviewDecision
from pharmaos_api.services.catalog_pipeline.types import (
    ENTITY_IDENTITY,
    FACT_INVALID,
    FACT_READY,
)

#: What a reviewer may decide. The stored vocabulary is different on purpose:
#: 'accept' becomes 'accepted', 'same_product' becomes 'linked', and a rejection is
#: stored as 'rejected'.
DECISIONS: frozenset[str] = frozenset({"accept", "correct", "same_product", "reject"})

#: The columns of the workbook a reviewer may correct while accepting. The stock
#: columns (branch, batch, expiry, quantity, shelf) are not here: they are demo
#: values by construction (catalog_demo_stock), and accepting a row is a decision
#: about the PRODUCT, not about a quantity nobody counted.
CORRECTABLE_FIELDS: tuple[str, ...] = (
    "internal_code",
    "trade_name_en",
    "trade_name_ar",
    "scientific_name",
    "manufacturer",
    "drug_class",
    "route",
    "gtin",
    "price_egp",
)

#: What the list shows per row, in the order the screen reads it.
_LIST_COLUMNS = (
    "id, batch_id, batch_code, source_ref, source_row, status, reason_code, reason_detail, "
    "internal_code, trade_name_en, trade_name_ar, manufacturer, scientific_name, gtin, "
    "price_egp, was_corrected, decision, decided_at, decided_by, decided_by_username, "
    "decided_by_name, decision_note, medication_id, accepted_product, "
    "duplicate_of_medication_id, existing_medication_id, existing_product, created_at"
)


def _as_json(value: Any) -> dict[str, Any]:
    """A jsonb column as a dict.

    A raw text() query does not always come back decoded (the driver decides), and
    a payload that arrived as a string would make every reason check fail open.
    """
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            loaded = json.loads(value)
        except ValueError:
            return {}
        return loaded if isinstance(loaded, dict) else {}
    return {}


def _row_out(row: Any, columns: tuple[str, ...]) -> dict[str, Any]:
    data = {name: getattr(row, name, None) for name in columns}
    for key, value in list(data.items()):
        if isinstance(value, uuid.UUID):
            data[key] = str(value)
        elif isinstance(value, dt.datetime):
            data[key] = value.isoformat()
    return data


_LIST_FIELDS = tuple(column.strip() for column in _LIST_COLUMNS.split(","))


async def list_rows(
    session: AsyncSession,
    *,
    status: str = "quarantined",
    reason: str | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """The rows a reviewer has to look at, newest source row first.

    `status='all'` returns the decided rows too, which is what the screen shows
    under "what I decided": the record has to be readable, not only writable.
    """
    if status not in {"quarantined", "released", "discarded", "all"}:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Unknown quarantine status.")
    where = ["TRUE"]
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if status != "all":
        where.append("status = :status")
        params["status"] = status
    if reason:
        where.append("reason_code = :reason")
        params["reason"] = reason
    if search:
        where.append(
            "(trade_name_en ILIKE :search OR trade_name_ar ILIKE :search"
            " OR internal_code ILIKE :search OR manufacturer ILIKE :search)"
        )
        params["search"] = f"%{search}%"
    clause = " AND ".join(where)

    rows = (
        await session.execute(
            text(
                f"SELECT {_LIST_COLUMNS} FROM catalog_quarantine_review"  # noqa: S608 - literal columns
                f" WHERE {clause} ORDER BY source_row, id LIMIT :limit OFFSET :offset"
            ).bindparams(**params)
        )
    ).all()
    total = (
        await session.execute(
            text(
                "SELECT count(*) FROM catalog_quarantine_review"  # noqa: S608 - literal clause
                f" WHERE {clause}"
            ).bindparams(
                **{key: value for key, value in params.items() if key not in {"limit", "offset"}}
            )
        )
    ).scalar_one()
    return {
        "items": [_row_out(row, _LIST_FIELDS) for row in rows],
        "total": int(total),
        "counts": await counts(session),
    }


async def counts(session: AsyncSession) -> dict[str, Any]:
    """How much is waiting, by status and by reason. The screen's headline."""
    by_status = {
        str(status): int(total)
        for status, total in (
            await session.execute(
                text("SELECT status, count(*) FROM catalog_quarantine_review GROUP BY status")
            )
        ).all()
    }
    by_reason = [
        {"reason_code": str(reason), "rows": int(total)}
        for reason, total in (
            await session.execute(
                text(
                    "SELECT reason_code, count(*) FROM catalog_quarantine_review"
                    " WHERE status = 'quarantined' GROUP BY reason_code ORDER BY 2 DESC, 1"
                )
            )
        ).all()
    ]
    return {
        "by_status": by_status,
        "held": by_status.get("quarantined", 0),
        "accepted": by_status.get("released", 0),
        "rejected": by_status.get("discarded", 0),
        "by_reason": by_reason,
    }


async def get_row(session: AsyncSession, quarantine_id: uuid.UUID) -> dict[str, Any]:
    """One held row with the whole payload, so the reviewer sees what he is deciding."""
    row = (
        await session.execute(
            text(
                f"SELECT {_LIST_COLUMNS}, payload, corrected_payload"  # noqa: S608 - literal columns
                " FROM catalog_quarantine_review WHERE id = :id"
            ).bindparams(id=quarantine_id)
        )
    ).first()
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404, message="Quarantined row not found.")
    data = _row_out(row, (*_LIST_FIELDS, "payload", "corrected_payload"))
    payload = _as_json(data.get("payload"))
    data["payload"] = payload
    data["corrected_payload"] = (
        _as_json(data["corrected_payload"]) if data.get("corrected_payload") else None
    )
    data["correctable_fields"] = list(CORRECTABLE_FIELDS)
    data["holds_without_correction"] = quarantine_reason(payload) is not None
    return data


async def _load_held(session: AsyncSession, quarantine_id: uuid.UUID) -> Any:
    row = (
        await session.execute(
            text(
                "SELECT id, batch_id, source_row, status, reason_code, payload, corrected_payload"
                " FROM catalog_quarantine"
                " WHERE id = :id AND NOT is_deleted FOR UPDATE"
            ).bindparams(id=quarantine_id)
        )
    ).first()
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404, message="Quarantined row not found.")
    if row.status != "quarantined":
        raise ApiError(
            ErrorCode.CATALOG_QUARANTINE_DECIDED,
            409,
            message=(
                f"This row was already decided ({row.status}); a decision is not rewritten. "
                "Correct the product instead."
            ),
            details={"status": str(row.status)},
        )
    return row


async def _existing_product(session: AsyncSession, *, name: str) -> Any:
    """The product this name already belongs to, by the catalog's own folding."""
    return (
        await session.execute(
            text(
                "SELECT id, trade_name FROM medications"
                " WHERE name_key = medication_name_key_sql(:name) AND NOT is_deleted"
                " LIMIT 1"
            ).bindparams(name=name)
        )
    ).first()


def _clean_corrections(corrections: dict[str, Any] | None) -> dict[str, Any]:
    if not corrections:
        return {}
    unknown = sorted(set(corrections) - set(CORRECTABLE_FIELDS))
    if unknown:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="That field cannot be corrected here.",
            details={"unknown_fields": unknown, "correctable_fields": list(CORRECTABLE_FIELDS)},
        )
    cleaned: dict[str, Any] = {}
    for field, value in corrections.items():
        if value is None:
            cleaned[field] = None
            continue
        if not isinstance(value, str | int | float):
            raise ApiError(
                ErrorCode.VALIDATION_FAILED, 422, message=f"{field} must be text or a number."
            )
        text_value = str(value).strip()
        cleaned[field] = text_value or None
    return cleaned


async def _decide_facts(session: AsyncSession, *, actor: User, batch: Any) -> None:
    """Carry the QA verdict into the pipeline, exactly as the workbook import does.

    A fact with a source URL behind it is accepted as verified; anything else is
    accepted as partial, never upgraded. A fact the pipeline refused (invalid) or
    one that contradicts what the product already carries is rejected with the
    reason, so the disagreement stays visible instead of overwriting a definition.
    """
    facts = (
        await session.execute(
            text(
                "SELECT id, field, status, value_state, provenance, issues"
                " FROM catalog_batch_facts WHERE batch_id = :b"
            ).bindparams(b=batch.id)
        )
    ).all()
    decisions: list[ReviewDecision] = []
    for fact_id, fact_field, fact_status, value_state, provenance, issues in facts:
        if fact_status == FACT_INVALID:
            codes = sorted(
                {str(issue.get("code")) for issue in (issues or []) if issue.get("code")}
            )
            decisions.append(
                ReviewDecision(
                    fact_id=fact_id,
                    decision="reject",
                    reason=(
                        f"The pipeline could not validate this {fact_field} value"
                        + (f" ({', '.join(codes)})" if codes else "")
                        + "; it is not stored."
                    ),
                )
            )
            continue
        if fact_status != FACT_READY:
            continue
        if value_state == "conflict":
            decisions.append(
                ReviewDecision(
                    fact_id=fact_id,
                    decision="reject",
                    reason=(
                        f"The product already carries a different {fact_field}. Accepting a "
                        "held row does not overwrite an existing definition; correct the "
                        "product instead."
                    ),
                )
            )
            continue
        source_url = (provenance or {}).get("source_url")
        decisions.append(
            ReviewDecision(
                fact_id=fact_id,
                decision="accept_verified" if source_url else "accept_partial",
            )
        )
    await pipeline.stage_review(session, actor=actor, batch=batch, decisions=decisions)


async def _accept_through_pipeline(
    session: AsyncSession, *, actor: User, row: Any, payload: dict[str, Any]
) -> dict[str, Any]:
    """Run the corrected row through the catalog pipeline, in this transaction."""
    batch = await pipeline.stage_source(
        session,
        actor=actor,
        source_kind="manual",
        rows=[payload],
        source_ref=f"quarantine:{row.id}",
        note=f"accepted from quarantine row {row.source_row}",
        commit=False,
    )
    for stage in (pipeline.stage_normalize, pipeline.stage_dedupe, pipeline.stage_validate):
        batch = await pipeline_support.get_batch(session, batch.id)
        await stage(session, actor=actor, batch=batch, commit=False)
    batch = await pipeline_support.get_batch(session, batch.id)
    await _decide_facts(session, actor=actor, batch=batch)
    batch = await pipeline_support.get_batch(session, batch.id)
    await pipeline.stage_approve(session, actor=actor, batch=batch, commit=False)
    batch = await pipeline_support.get_batch(session, batch.id)
    released = await pipeline.stage_release(session, actor=actor, batch=batch, commit=False)
    return {"batch": batch, "released": released}


async def decide(
    session: AsyncSession,
    *,
    actor: User,
    quarantine_id: uuid.UUID,
    decision: str,
    corrections: dict[str, Any] | None = None,
    note: str | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """Record one decision about one held row."""
    if decision not in DECISIONS:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="A decision is accept, correct, same_product or reject.",
        )
    row = await _load_held(session, quarantine_id)
    cleaned = _clean_corrections(corrections)
    if decision == "correct" and not cleaned:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="Correcting a row needs the corrected fields.",
        )
    if decision == "accept" and cleaned:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="Accepting a row changes nothing; use 'correct' to change fields first.",
        )

    if decision == "reject":
        reason = (note or "").strip()
        if not reason:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message=(
                    "Rejecting a row needs a reason: the next person to open it reads that "
                    "reason, not your name."
                ),
            )
        await session.execute(
            text(
                "UPDATE catalog_quarantine SET status = 'discarded', decision = 'rejected',"
                " decided_by = :actor, decided_at = NOW(), decision_note = :note,"
                " updated_by = :actor WHERE id = :id"
            ).bindparams(id=quarantine_id, actor=actor.id, note=reason)
        )
        await audit_service.record(
            session,
            AuditAction.CATALOG_QUARANTINE_REJECTED,
            actor=actor,
            entity_type="catalog_quarantine",
            entity_id=quarantine_id,
            metadata={"reason_code": str(row.reason_code), "note": reason},
        )
        if commit:
            await session.commit()
        return {
            "id": str(quarantine_id),
            "status": "discarded",
            "decision": "rejected",
            "medication_id": None,
            "product_changed": False,
        }

    if decision == "same_product":
        name = str(_as_json(row.payload).get("trade_name_en") or "").strip()
        existing = await _existing_product(session, name=name) if name else None
        if cleaned:
            raise ApiError(
                ErrorCode.VALIDATION_FAILED,
                422,
                message=(
                    "Recognizing a row as an existing product changes nothing, so it cannot "
                    "carry corrections."
                ),
            )
        if existing is None:
            raise ApiError(
                ErrorCode.CATALOG_QUARANTINE_NO_MATCH,
                422,
                message=(
                    "No product in the catalog carries this name, so there is nothing to "
                    "recognize this row as."
                ),
            )
        await session.execute(
            text(
                "UPDATE catalog_quarantine SET status = 'released', decision = 'linked',"
                " decided_by = :actor, decided_at = NOW(), decision_note = :note,"
                " medication_id = :medication, duplicate_of_medication_id = :medication,"
                " updated_by = :actor WHERE id = :id"
            ).bindparams(
                id=quarantine_id,
                actor=actor.id,
                note=(note or None),
                medication=existing.id,
            )
        )
        await audit_service.record(
            session,
            AuditAction.CATALOG_QUARANTINE_LINKED,
            actor=actor,
            entity_type="catalog_quarantine",
            entity_id=quarantine_id,
            metadata={
                "reason_code": str(row.reason_code),
                "medication_id": str(existing.id),
                "existing_product": str(existing.trade_name),
                "note": note,
            },
        )
        if commit:
            await session.commit()
        return {
            "id": str(quarantine_id),
            "status": "released",
            "decision": "linked",
            "medication_id": str(existing.id),
            "existing_product": str(existing.trade_name),
            "product_changed": False,
        }

    payload = _as_json(row.payload)
    payload.update(cleaned)
    still_held = quarantine_reason(payload)
    if still_held is not None:
        raise ApiError(
            ErrorCode.CATALOG_QUARANTINE_STILL_HELD,
            422,
            message=(
                "This row is held because no licence holder can be named for it. Accepting it "
                "as it stands would claim a registration nobody can prove; correct the "
                "manufacturer, or reject the row."
            ),
            details={"reason_code": still_held, "missing_field": "manufacturer"},
        )
    name = str(payload.get("trade_name_en") or "").strip()
    if not name:
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message="A product needs an English trade name; correct trade_name_en first.",
        )

    existing = await _existing_product(session, name=name)
    if existing is not None:
        # The pipeline would update this product (dedupe resolves it by name). That
        # is the right behaviour for a workbook import the pharmacist reviewed row
        # by row; it is the wrong behaviour for one held row he only said was real.
        raise ApiError(
            ErrorCode.CATALOG_QUARANTINE_ALREADY_IN_CATALOG,
            409,
            message=(
                "This row names a product that is already in the catalog. Nothing was added "
                "and nothing was changed: recognize the row as that product, or correct the "
                "name if it is a different product."
            ),
            details={
                "existing_medication_id": str(existing.id),
                "existing_product": str(existing.trade_name),
            },
        )

    run = await _accept_through_pipeline(session, actor=actor, row=row, payload=payload)
    batch = run["batch"]
    released = run["released"]

    medication_id = (
        await session.execute(
            text(
                "SELECT target_id FROM catalog_batch_facts"
                " WHERE batch_id = :b AND entity_kind = :kind AND field = 'trade_name_en'"
                " AND status = 'applied' LIMIT 1"
            ).bindparams(b=batch.id, kind=ENTITY_IDENTITY)
        )
    ).scalar_one_or_none()
    if medication_id is None:
        raise ApiError(
            ErrorCode.CATALOG_BATCH_STAGE,
            409,
            message="The acceptance did not produce a product; nothing was recorded.",
        )

    stored_decision = "corrected" if cleaned else "accepted"
    await session.execute(
        text(
            "UPDATE catalog_quarantine SET status = 'released', decision = :decision,"
            " decided_by = :actor, decided_at = NOW(), decision_note = :note,"
            " corrected_payload = cast(:corrected AS jsonb), medication_id = :medication,"
            " duplicate_of_medication_id = :duplicate, release_batch_id = :batch,"
            " updated_by = :actor WHERE id = :id"
        ).bindparams(
            id=quarantine_id,
            decision=stored_decision,
            actor=actor.id,
            note=(note or None),
            corrected=(json.dumps(payload, ensure_ascii=False, default=str) if cleaned else None),
            medication=medication_id,
            # An accepted row created a product, so there is no product it duplicated.
            duplicate=None,
            batch=batch.id,
        )
    )
    await audit_service.record(
        session,
        AuditAction.CATALOG_QUARANTINE_ACCEPTED,
        actor=actor,
        entity_type="catalog_quarantine",
        entity_id=quarantine_id,
        metadata={
            "decision": stored_decision,
            "reason_code": str(row.reason_code),
            "corrected_fields": sorted(cleaned),
            "medication_id": str(medication_id),
            "batch_code": batch.batch_code,
            "facts_released": int(released.get("facts", 0)),
            "note": note,
        },
    )
    if commit:
        await session.commit()
    return {
        "id": str(quarantine_id),
        "status": "released",
        "decision": stored_decision,
        "medication_id": str(medication_id),
        "product_changed": True,
        "corrected_fields": sorted(cleaned),
        "batch_code": batch.batch_code,
        "facts_released": int(released.get("facts", 0)),
    }
