"""Quarantine review and coverage — the two screens that make the catalog
trustable (WAVE 3 / slice 3).

  read the held rows, the decided ones and the coverage view   inventory.view
  decide about a held row (accept / correct / reject)          catalog.approve

The split is the same one the pipeline already uses: anybody who works the
inventory can SEE what is waiting and what is missing, and the act of putting a
product into the live catalog stays with the permission that already owns it.
Accepting a held row releases a definition into the catalog exactly as approving a
batch does, so it needs the same signature.

Nothing here returns Arabic or English sentences: reasons, decisions and gaps come
back as stable codes, and the web layer translates them (CLAUDE.md: the API is
bilingual-neutral).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import success_envelope
from pharmaos_api.models import User
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import catalog_coverage_service as coverage
from pharmaos_api.services import catalog_quarantine_service as quarantine

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog-trust"])

_view = Depends(require_permission("inventory.view"))
_decide = Depends(require_permission("catalog.approve"))


class DecisionIn(BaseModel):
    decision: str = Field(max_length=10)
    corrections: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=500)


@router.get("/quarantine")
async def list_quarantine(
    session: AsyncSession = Depends(get_session),
    status: str = Query(default="quarantined", max_length=12),
    reason: str | None = Query(default=None, max_length=40),
    search: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _: None = _view,
) -> dict[str, object]:
    """Rows the import held, with why and what a decision would collide with."""
    return success_envelope(
        await quarantine.list_rows(
            session, status=status, reason=reason, search=search, limit=limit, offset=offset
        )
    )


@router.get("/quarantine/{quarantine_id}")
async def get_quarantine(
    quarantine_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    return success_envelope(await quarantine.get_row(session, quarantine_id))


@router.post("/quarantine/{quarantine_id}/decision")
async def decide_quarantine(
    quarantine_id: uuid.UUID,
    body: DecisionIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    actor: User = Depends(get_current_user),
    _: None = _decide,
) -> dict[str, object]:
    """Accept, correct or reject one held row. The decision records who and when."""
    enforce_csrf(request)
    return success_envelope(
        await quarantine.decide(
            session,
            actor=actor,
            quarantine_id=quarantine_id,
            decision=body.decision,
            corrections=body.corrections,
            note=body.note,
        )
    )


@router.get("/coverage")
async def coverage_summary(
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    """How much of the catalog can be sold today, and what is missing across it."""
    return success_envelope(await coverage.summary(session))


@router.get("/coverage/items")
async def coverage_items(
    session: AsyncSession = Depends(get_session),
    missing: str | None = Query(default=None, max_length=40),
    saleable: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _: None = _view,
) -> dict[str, object]:
    return success_envelope(
        await coverage.items(
            session, missing=missing, saleable=saleable, search=search, limit=limit, offset=offset
        )
    )


@router.get("/coverage/items/{medication_id}")
async def coverage_item(
    medication_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: None = _view,
) -> dict[str, object]:
    return success_envelope(await coverage.item(session, medication_id=medication_id))
