"""Read-only audit view for access-management events."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.db import get_session
from pharmaos_api.deps import require_aliased_permission
from pharmaos_api.errors import success_envelope
from pharmaos_api.models import AuditLog

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])
_ACCESS_ACTIONS = (
    AuditAction.USER_PERMISSION_GRANTED,
    AuditAction.USER_PERMISSION_DENIED,
    AuditAction.USER_PERMISSION_RESTORED,
    AuditAction.PRIVILEGE_ESCALATION_DENIED,
    AuditAction.AUTHORIZATION_DENIED,
    AuditAction.ROLE_CREATED,
    AuditAction.ROLE_PERMISSIONS_CHANGED,
    AuditAction.ROLE_DELETED,
    AuditAction.USER_STATUS_CHANGED,
    AuditAction.USER_SESSIONS_REVOKED,
    AuditAction.USER_PASSWORD_CHANGE_REQUIRED,
)


@router.get("/access-events")
async def access_events(
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_aliased_permission("reports.audit", "audit.view")),
) -> dict[str, object]:
    rows = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action.in_(_ACCESS_ACTIONS))
            .order_by(desc(AuditLog.created_at))
            .limit(limit)
        )
    ).scalars()
    return success_envelope(
        [
            {
                "id": str(row.id),
                "action": row.action,
                "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
                "actor_username": row.actor_username,
                "entity_type": row.entity_type,
                "entity_id": str(row.entity_id) if row.entity_id else None,
                "metadata": row.metadata_,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ]
    )
