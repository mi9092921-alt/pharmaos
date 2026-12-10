"""First-run setup: the readiness screen and the finish gate.

One question, asked by the person who just installed the app: "can I sell on
this thing now, and if not, what is missing?" The answer is
``services.first_run_readiness`` — this router only exposes it and enforces the
finish rule.

The finish rule is the part that matters: setup is marked complete only when
every blocking check is *verified*. Not "the last screen was reached", not "the
wizard closed". A device that finishes with no till, or with a licence nobody
activated, would show a green tick it has not earned, and the next person to
open the app would trust it.

``settings.view`` reads (super_admin and branch_manager both need to see what is
missing on the counter they run); finishing needs ``settings.users``, which is
the owner alone — the same rule the existing setup-complete endpoint uses.
"""

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.audit import AuditAction
from pharmaos_api.db import get_session
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.models import User
from pharmaos_api.security import keystore
from pharmaos_api.security.csrf import enforce_csrf
from pharmaos_api.services import audit_service, first_run_readiness, installation_state

router = APIRouter(prefix="/api/v1/setup", tags=["setup"])

_view = Depends(require_permission("settings.view"))
_finish = Depends(require_permission("settings.users"))


@router.get("/readiness", dependencies=[_view])
async def readiness(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Every check, its verdict, and the one next action to offer."""
    return success_envelope(await first_run_readiness.build(session))


@router.post("/finish")
async def finish(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    _: None = _finish,
) -> dict[str, Any]:
    """Mark first-run complete — only when nothing blocking is still open."""
    enforce_csrf(request)
    report = await first_run_readiness.build(session)
    open_keys = list(report["open_blocking"])
    if open_keys:
        raise ApiError(
            ErrorCode.SETUP_NOT_READY,
            409,
            message="The install is not ready: " + ", ".join(open_keys),
            details={"open": open_keys},
        )
    if not keystore.backup_key_exported():
        # Belt and braces: the readiness report already checks this, and a
        # device whose only copy of the backup key is nowhere cannot be
        # recovered. Refuse rather than record a completion we cannot support.
        raise ApiError(ErrorCode.BACKUP_KEY_EXPORT_REQUIRED, 409)

    if await installation_state.is_setup_complete(session):
        return success_envelope({"status": "complete", "already_complete": True})
    await installation_state.set_values(
        session,
        {
            "setup_complete": "1",
            "last_completed_step": "complete",
            "setup_completed_by": user.username,
        },
    )
    await audit_service.record(
        session,
        AuditAction.SETUP_COMPLETED,
        actor=user,
        entity_type="installation",
        entity_id=None,
        metadata={"checks": [c["key"] for c in report["checks"] if c["status"] == "verified"]},
    )
    return success_envelope({"status": "complete"})
