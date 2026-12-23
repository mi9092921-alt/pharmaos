"""Permission catalog endpoints."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import require_capability
from pharmaos_api.errors import success_envelope
from pharmaos_api.services.access_management_service import permission_catalog
from pharmaos_api.services.authorization_service import CATALOG_READ

router = APIRouter(prefix="/api/v1/permissions", tags=["permissions"])


@router.get("")
async def list_permissions(
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_capability(CATALOG_READ)),
) -> dict[str, object]:
    rows = await permission_catalog(session)
    return success_envelope(
        [
            {
                "code": row.code,
                "module": row.module,
                "resource": row.resource,
                "action": row.action,
                "name_ar": row.name_ar,
                "name_en": row.name_en,
                "description": row.description,
                "risk_level": row.risk_level,
                "delegable": row.delegable,
                "requires_step_up": row.requires_step_up,
                "scope": row.scope,
                "status": row.status,
            }
            for row in rows
        ]
    )
