"""Operational health for the pharmacy owner (WAVE 1 / R-07).

GET /api/v1/system/health-details?branch_id=  — `settings.view`
(super_admin + branch_manager). The liveness probe `/api/v1/health` stays
unauthenticated and minimal; this richer report is permission-gated and
branch-scoped (the central branch guard authorizes ``branch_id``).
"""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import require_permission
from pharmaos_api.errors import success_envelope
from pharmaos_api.services import health_service

router = APIRouter(prefix="/api/v1/system", tags=["health"])


@router.get("/health-details")
async def health_details(
    branch_id: uuid.UUID = Query(),
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_permission("settings.view")),
) -> dict[str, object]:
    return success_envelope(await health_service.health_details(session, branch_id=branch_id))
