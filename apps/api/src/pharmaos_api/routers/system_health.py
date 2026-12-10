"""Operational health endpoints for the pharmacy owner (Wave 1 §5).

`/operational-health` is the one screen that answers "is my system healthy?":
database, backup (both destinations), disk, pending external operations,
printer, app version and the newest operational errors.

Read-only, permission `settings.view` (super_admin, branch_manager). It is a
business route like the backup controls, so the license gate still applies —
a locked-out device does not hand out diagnostics before activation.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.db import get_session
from pharmaos_api.deps import require_permission
from pharmaos_api.errors import success_envelope
from pharmaos_api.services import operational_health

router = APIRouter(prefix="/api/v1/system", tags=["system-health"])

_owner = Depends(require_permission("settings.view"))


@router.get("/operational-health")
async def operational_health_report(
    session: AsyncSession = Depends(get_session),
    _: None = _owner,
) -> dict[str, object]:
    """Full owner dashboard payload (one round-trip, every section independent)."""
    report = await operational_health.build_report(session)
    return success_envelope(report)


@router.get("/backup-health")
async def backup_health_report(_: None = _owner) -> dict[str, object]:
    """Backup-only slice for the small badge that polls more often than the page."""
    return success_envelope(operational_health._backup_section())
