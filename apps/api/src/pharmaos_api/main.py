"""Application factory.

- Unified ApiResponse envelope for success and errors (CLAUDE.md).
- No stack traces or sensitive data ever reach the client (forbidden action #6).
- The local API binds to 127.0.0.1 only (see run()).
"""

import asyncio
import contextlib
import datetime as dt
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import cast

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from pharmaos_api.branch_access import branch_scope_guard
from pharmaos_api.deps import get_current_user, require_permission
from pharmaos_api.errors import ApiError, ErrorCode, error_envelope, success_envelope
from pharmaos_api.middleware import (
    LicenseGateMiddleware,
    LoginRateLimitMiddleware,
    MaintenanceGateMiddleware,
    SecurityHeadersMiddleware,
    TillPrinterMiddleware,
)
from pharmaos_api.models import User
from pharmaos_api.routers import (
    access_audit,
    alerts,
    auth,
    backup,
    cashier,
    catalog,
    catalog_import,
    catalog_pipeline,
    catalog_trust,
    compliance,
    config,
    customers,
    devices,
    exchanges,
    finance,
    inventory,
    mobile,
    mobile_auth,
    mobile_pairing,
    notifications,
    parked,
    permissions,
    pos,
    prescriptions,
    printer_setup,
    purchases,
    receivables,
    reports,
    returns,
    roles,
    setup,
    shortages,
    stocktake,
    system_health,
    till_printers,
    tills,
    users,
)
from pharmaos_api.routers import (
    health as health_router,
)
from pharmaos_api.routers import (
    license as license_router,
)
from pharmaos_api.security.client_identity import ClientIdentityMiddleware

logger = logging.getLogger(__name__)


async def _boot_inventory_maintenance() -> None:
    """Verify the derived inventory cache at boot and self-heal any drift.

    CLAUDE.md invariant: cached_quantity == SUM(active batches) — rebuilt
    periodically and AT BOOT. This runs once on startup so a device coming back
    online (e.g. after the M12 PostgreSQL-restart scenario) always serves a
    correct cache. It must never block or crash startup.
    """
    from pharmaos_api.config import get_settings

    if get_settings().pharmaos_env == "test":
        return  # tests manage their own data; no boot maintenance
    try:
        from pharmaos_api.db import get_session_factory
        from pharmaos_api.services import inventory_service

        async with get_session_factory()() as session:
            summary = await inventory_service.boot_check_and_heal(session)
        healed = {bid: s for bid, s in summary.items() if s.get("healed")}
        if healed:
            logger.warning("inventory cache drift healed at boot: %s", healed)
        else:
            logger.info("inventory cache verified at boot (%d branch(es))", len(summary))
    except Exception:  # boot maintenance is best-effort — never stop the API
        logger.exception("inventory boot maintenance skipped (non-fatal)")


async def _boot_alert_evaluation() -> None:
    """Evaluate ALERT_RULES once at startup (P3-M6, ratified D6 — boot / CLI /
    on-demand, no scheduler). Runs AFTER inventory maintenance so a drift alert
    means the healer itself could not restore the invariant. Best-effort: an
    alerts failure must never stop the API (plan convention #8)."""
    from pharmaos_api.config import get_settings

    if get_settings().pharmaos_env == "test":
        return  # tests manage their own data and call the service directly
    try:
        from pharmaos_api.db import get_session_factory
        from pharmaos_api.services import alerts_service

        async with get_session_factory()() as session:
            summary = await alerts_service.evaluate_all(session)
        results = cast("list[dict[str, object]]", summary["results"])
        created = sum(cast("int", r["created"]) for r in results)
        logger.info(
            "alerts evaluated at boot: %s branch(es), %s created",
            summary["branches"],
            created,
        )
    except Exception:  # boot maintenance is best-effort — never stop the API
        logger.exception("alert evaluation at boot skipped (non-fatal)")


async def _boot_email_drain() -> None:
    """Drain the queued email channel through the configured provider once at
    startup (P3-M7, ratified D5/D6 — after alert evaluation so rows it just
    queued are the first candidates). The NoopEmailProvider default keeps
    every row pending; a failure must never stop the API (plan convention #8)."""
    from pharmaos_api.config import get_settings

    if get_settings().pharmaos_env == "test":
        return  # tests call the drain directly
    try:
        from pharmaos_api.db import get_session_factory
        from pharmaos_api.services import notification_service

        async with get_session_factory()() as session:
            out = await notification_service.dispatch_pending_email(session)
        if out["attempted"] or out["skipped"]:
            logger.info("email drain at boot: %s", out)
    except Exception:  # boot maintenance is best-effort — never stop the API
        logger.exception("email drain at boot skipped (non-fatal)")


async def _run_boot_migrations() -> None:
    """Run database migrations in-process at boot (decision 7).

    Ensures no separate CLI process is needed.

    Wave 1 §3: an upgrade is gated. Pending migrations on an existing database
    first take a mandatory encrypted backup (recorded in upgrade_state.json);
    if that backup fails, migrations do NOT run and readiness reports
    `upgrade_backup_failed` — a half-upgraded pharmacy is worse than an old
    schema that still sells. A fresh device has nothing to lose and skips it.

    Fail-open is for the environment, not for bugs: a backup that cannot be
    taken, a migration that rolled back, or a database that is down leave the
    API serving the schema it is on. An unexpected error (a settings field that
    does not exist, a bad import, a config error) is a defect in THIS build and
    is never swallowed — it flags readiness, so the device is reported not
    ready instead of booting quietly on a stale schema.
    """
    import asyncpg

    from pharmaos_api.config import get_settings
    from pharmaos_api.migrations_runner import MigrationError
    from pharmaos_api.services import upgrade_gate

    if get_settings().pharmaos_env == "test":
        return
    try:
        from pharmaos_api.migrations_runner import (
            _load_migrations,
            _load_seeds,
            default_migrations_dir,
            default_seeds_dir,
            run_migrations_async,
        )
        from pharmaos_api.services import backup_service

        s = get_settings()
        migrations = _load_migrations(default_migrations_dir())
        backup_dir = backup_service.default_backup_dir()
        preflight = await upgrade_gate.preflight(
            s.resolved_database_url,
            migrations=migrations,
            backup_dir=backup_dir,
            min_free_bytes=int(s.disk_free_min_bytes),
        )
        raw_blockers = preflight.get("blockers")
        blockers = raw_blockers if isinstance(raw_blockers, list) else []
        if blockers:
            logger.warning("upgrade preflight: %s", "; ".join(str(b) for b in blockers))
        if preflight.get("backup_required"):
            logger.info(
                "upgrade pending: %d migration(s) will be applied after a pre-upgrade backup",
                len(preflight.get("pending") or []),  # type: ignore[arg-type]
            )

        report = await run_migrations_async(
            s.resolved_database_url,
            migrations=migrations,
            seeds=_load_seeds(default_seeds_dir()),
            # R-05: the one mandatory backup before an upgrade touches the schema.
            # It is the same encrypted backup the upgrade gate takes (same
            # create_backup_job into default_backup_dir), so the boot path wires
            # it through the runner hook only - never both, or an upgrade would
            # dump the database twice. If it fails the pending migrations are NOT
            # applied and the API keeps serving the schema it is on.
            before_pending=backup_service.pre_migration_backup_hook(hold_maintenance_lock=True),
        )
        applied = report.get("applied")
        if applied:
            logger.info("boot migrations applied: %s", applied)
    except upgrade_gate.UpgradeBlockedError as exc:
        # Deliberate fail-open: the gate refused to start the upgrade, so nothing
        # was migrated. Readiness already reports upgrade_backup_failed and the
        # pharmacy keeps selling on the schema it is on.
        logger.warning("boot migrations refused by the upgrade gate (non-fatal): %s", exc)
    except MigrationError as exc:
        # A migration (or the safeguard the runner wraps in one) failed and was
        # rolled back. The database is still consistent at the last version that
        # committed; readiness reports the gate block or schema_mismatch.
        logger.error("boot migrations did not complete (non-fatal): %s", exc)
    except (ConnectionError, OSError, asyncpg.PostgresError) as exc:
        # The database is down or refused the connection: an environment
        # condition, not a defect in this build. Readiness reports db_unreachable.
        logger.warning("boot migrations skipped, database unavailable (non-fatal): %s", exc)
    except Exception as exc:
        # Anything left is a defect in THIS build: a settings field that does not
        # exist, a bad import, an inconsistent config. Swallowing it as
        # "non-fatal" booted the API on a stale schema with nothing but a log
        # line nobody on the till reads, so it is flagged for readiness and
        # logged as critical instead.
        upgrade_gate.record_boot_error(exc)
        logger.critical(
            "boot migrations aborted by an unexpected error - readiness will refuse",
            exc_info=exc,
        )


async def _boot_ddi_sync() -> None:
    """Ensure approved DDI dataset ingredients exist in DB and backfill unmapped meds."""
    from pharmaos_api.config import get_settings

    if get_settings().pharmaos_env == "test":
        return
    try:
        from pharmaos_api.db import get_session_factory
        from pharmaos_api.services import ddi_service

        async with get_session_factory()() as session:
            out = await ddi_service.backfill_ddi_catalog_and_mappings(session)
        if out["ingredients_ensured"] or out["mappings_created"]:
            logger.info("DDI boot sync: %s", out)
    except Exception:  # boot maintenance is best-effort — never stop the API
        logger.exception("DDI boot sync skipped (non-fatal)")


async def _run_background_boot_maintenance() -> None:
    """Non-blocking background boot maintenance.

    Performs DDI catalog sync, inventory healing, alert evaluation, and email drain.
    """
    await _boot_ddi_sync()
    await _boot_inventory_maintenance()
    await _boot_alert_evaluation()
    await _boot_email_drain()


async def _boot_license_evaluation() -> None:
    """Boot: evaluate license state (fail-closed) (P4 §4)."""
    from pharmaos_api.config import ConfigError
    from pharmaos_api.db import get_session_factory
    from pharmaos_api.licensing import runtime
    from pharmaos_api.licensing.external_stores import default_providers
    from pharmaos_api.licensing.hwid import compute_hwid
    from pharmaos_api.licensing.state import evaluate_license
    from pharmaos_api.licensing.vendor_key import vendor_public_key
    from pharmaos_api.security.keystore import KeystoreUnavailableError

    # HWID is a recovery identifier, not a database-dependent value. Compute it
    # before opening the DB so a missing keystore never hides the device code
    # that support needs to issue a recovery license.
    machine_hwid: str | None = None
    try:
        machine_hwid = compute_hwid()
    except Exception:
        logger.exception("boot license evaluation could not compute the device HWID")

    try:
        public_key = vendor_public_key()
    except Exception:
        # vendor_key missing or broken -> error state (not tamper)
        runtime.set_state(
            runtime.LicenseRuntimeState(
                status=runtime.STATUS_ERROR,
                hwid=machine_hwid,
                diagnostic=runtime.DIAGNOSTIC_LICENSE_EVALUATION,
            )
        )
        return

    try:
        await evaluate_license(
            get_session_factory(),
            public_key=public_key,
            external_providers=default_providers(),
            hwid=machine_hwid,
        )
    except KeystoreUnavailableError:
        # The OS keystore itself failed to answer (read error, fail-closed in
        # production): the same device-keystore recovery diagnostic as a missing
        # DB_PASSWORD, not the generic license-evaluation one.
        logger.exception("boot license evaluation blocked: device keystore unavailable")
        runtime.set_state(
            runtime.LicenseRuntimeState(
                status=runtime.STATUS_ERROR,
                hwid=machine_hwid,
                diagnostic=runtime.DIAGNOSTIC_DEVICE_KEYSTORE,
            )
        )
    except ConfigError as exc:
        # A provisioned device with a missing DB_PASSWORD is a device-keystore
        # recovery problem, not a license-file problem. Keep the HWID visible
        # and give the gate a stable recovery diagnostic.
        logger.exception("boot license evaluation blocked by device configuration")
        diagnostic = (
            runtime.DIAGNOSTIC_DEVICE_KEYSTORE
            if "keystore" in str(exc).lower() or "db_password" in str(exc).lower()
            else runtime.DIAGNOSTIC_LICENSE_EVALUATION
        )
        runtime.set_state(
            runtime.LicenseRuntimeState(
                status=runtime.STATUS_ERROR,
                hwid=machine_hwid,
                diagnostic=diagnostic,
            )
        )
    except Exception:
        logger.exception("boot license evaluation failed")
        runtime.set_state(
            runtime.LicenseRuntimeState(
                status=runtime.STATUS_ERROR,
                hwid=machine_hwid,
                diagnostic=runtime.DIAGNOSTIC_LICENSE_EVALUATION,
            )
        )


async def _license_periodic_task() -> None:
    """Periodically re-evaluate license state every 15 minutes (P4 §4).

    Clean cancellation on shutdown; cycle failure sets STATUS_ERROR (never silent pass).
    """
    interval_seconds = 900  # 15 minutes
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await _boot_license_evaluation()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("license periodic check failed")
            from pharmaos_api.licensing import runtime

            current = runtime.get_state()
            if current is not None and current.status not in (
                runtime.STATUS_TAMPER,
                runtime.STATUS_KEY_LOST,
            ):
                runtime.set_state(
                    runtime.LicenseRuntimeState(
                        status=runtime.STATUS_ERROR,
                        hwid=current.hwid if current is not None else None,
                        diagnostic=runtime.DIAGNOSTIC_LICENSE_EVALUATION,
                    )
                )


async def _apply_pending_restore_review() -> None:
    """After a backup restore, park every mobile device before serving (plan §5.4).

    Runs in the boot path, before the app accepts a request: a restored database
    still says its devices are approved, and they are not — the owner has to
    re-approve each one (E-MOB-009).
    """
    from pharmaos_api.config import default_data_dir, get_settings
    from pharmaos_api.db import get_session_factory
    from pharmaos_api.services import restore_marker
    from pharmaos_api.services.mobile_auth import apply_pending_restore_review

    if get_settings().pharmaos_env == "test":
        return
    pgdata_dir = default_data_dir() / "pgdata"
    if not restore_marker.is_pending(pgdata_dir):
        return
    async with get_session_factory()() as session:
        await apply_pending_restore_review(session, pgdata_dir)


async def _reconcile_till_gateway() -> None:
    """Regenerate the till gateway config from the registry at start-up.

    Covers the crash window where the config was written and the gateway
    reloaded, then the process died before the registry commit: the file is one
    step ahead of the database, and the next start puts it back. Never fatal: a
    device that cannot reach its gateway still has to boot.
    """
    from pharmaos_api.services import till_gateway_service

    try:
        await till_gateway_service.reconcile()
    except Exception:  # noqa: BLE001 - never block boot on the gateway
        logger.exception("could not reconcile the till gateway at boot")


async def _close_interrupted_imports() -> None:
    """Fail catalog imports a stopped API left mid-flight.

    A 'running' job whose process is gone is not running. Left alone it shows a
    spinner forever AND blocks every later import (one at a time), so the boot
    path closes it with a reason the screen can act on. Boot must not die here:
    an import bookkeeping problem is not a reason to refuse to serve.
    """
    from pharmaos_api.db import get_session_factory
    from pharmaos_api.services import catalog_import_jobs

    try:
        async with get_session_factory()() as session:
            closed = await catalog_import_jobs.mark_interrupted(session)
        if closed:
            logger.warning("closed %d interrupted catalog import(s) at boot", closed)
    except Exception:  # noqa: BLE001 - never block boot on bookkeeping
        logger.exception("could not close interrupted catalog imports at boot")


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    await _run_boot_migrations()
    await _apply_pending_restore_review()
    await _close_interrupted_imports()
    await _reconcile_till_gateway()

    # P4-M2: evaluate license at boot (fail-closed)
    await _boot_license_evaluation()

    task = asyncio.create_task(_run_background_boot_maintenance())

    # P4-M2: periodic license evaluation task
    scheduler_task: asyncio.Task[None] | None = None
    if getattr(_app.state, "license_scheduler", True):
        scheduler_task = asyncio.create_task(_license_periodic_task())

    try:
        yield
    finally:
        task.cancel()
        if scheduler_task is not None:
            scheduler_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await scheduler_task


def create_app(license_scheduler: bool = True) -> FastAPI:
    app = FastAPI(
        title="PharmaOS API",
        version="1.1.0",
        docs_url=None,
        redoc_url=None,
        # No OpenAPI schema on the device either (P3-M8 OWASP gate: the local
        # API surface should be exactly the endpoints the app calls — nothing
        # self-describing for anything else reading 127.0.0.1).
        openapi_url=None,
        lifespan=_lifespan,
        # F-001: ONE central branch/entity authorization check before every handler.
        dependencies=[Depends(branch_scope_guard)],
    )
    app.state.license_scheduler = license_scheduler

    # Middleware LIFO order (outermost executed first):
    # ClientIdentity (1st) -> SecurityHeaders -> LicenseGate -> LoginRateLimit -> app
    app.add_middleware(LoginRateLimitMiddleware)
    app.add_middleware(MaintenanceGateMiddleware)
    app.add_middleware(LicenseGateMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    # Till printer context: resolves the calling till's own printer for the two
    # endpoints that print (multi-till). Added BEFORE ClientIdentityMiddleware so
    # it runs inside it and can key on the address the gateway vouched for.
    app.add_middleware(TillPrinterMiddleware)
    # Outermost (added last): resolves who the caller really is once, for the
    # rate limiters and for every audit row written inside the request. See
    # security/client_identity.py for the gateway trust rule.
    app.add_middleware(ClientIdentityMiddleware)

    app.include_router(license_router.router)
    app.include_router(backup.router)
    app.include_router(health_router.router)
    app.include_router(system_health.router)
    app.include_router(auth.router)
    app.include_router(pos.router)
    app.include_router(parked.router)
    app.include_router(exchanges.router)
    app.include_router(users.router)
    app.include_router(permissions.router)
    app.include_router(access_audit.router)
    app.include_router(roles.router)
    app.include_router(config.router)
    app.include_router(till_printers.router)
    app.include_router(tills.router)
    app.include_router(printer_setup.router)
    app.include_router(catalog_import.router)
    app.include_router(setup.router)
    app.include_router(catalog.router)
    app.include_router(catalog_pipeline.router)
    app.include_router(catalog_trust.router)
    app.include_router(inventory.router)
    app.include_router(stocktake.router)
    app.include_router(shortages.router)
    app.include_router(alerts.router)
    app.include_router(notifications.router)
    app.include_router(cashier.router)
    app.include_router(purchases.router)
    app.include_router(customers.router)
    app.include_router(receivables.router)
    app.include_router(returns.router)
    app.include_router(prescriptions.router)
    app.include_router(finance.router)
    app.include_router(compliance.router)
    app.include_router(reports.router)
    app.include_router(mobile.router)
    app.include_router(mobile_pairing.router)
    app.include_router(mobile_auth.router)
    app.include_router(devices.router)

    @app.exception_handler(ApiError)
    async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content=error_envelope(exc.code, exc.message, exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Field locations only — never echo submitted values back.
        details = [
            {"loc": [str(part) for part in err.get("loc", [])], "type": err.get("type", "")}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=error_envelope(ErrorCode.VALIDATION_FAILED, "Validation failed.", details),
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        # Routing-level rejections (404 unknown path, 405 wrong method) join the
        # unified envelope too — the client's t(`errors.${code}`) path never
        # meets a bare {"detail": ...} body (P3-M8, E-GEN-001). Starlette's
        # computed headers (e.g. 405's RFC-9110 Allow) are forwarded untouched.
        if exc.status_code == 404:
            message = "The requested resource was not found."
        else:
            message = f"Request rejected with status {exc.status_code}."
        return JSONResponse(
            status_code=exc.status_code,
            content=error_envelope(ErrorCode.NOT_FOUND, message),
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_request: Request, exc: Exception) -> JSONResponse:
        # Real error goes to the log ONLY (forbidden action #6: no stack traces to clients).
        logger.exception("Unhandled error", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content=error_envelope("E-SYS-001", "Unexpected error."),
        )

    @app.get("/api/v1/health", operation_id="health_api_v1_health_get")
    async def health() -> dict[str, object]:
        return success_envelope({"status": "ok"})

    @app.head("/api/v1/health", include_in_schema=False)
    async def health_head() -> Response:
        return Response(status_code=200)

    @app.get("/api/v1/health/ready", operation_id="health_ready_get")
    async def health_ready() -> JSONResponse:
        """G12: usable means database reachable AND schema at this build's version."""
        from pharmaos_api.services.readiness import check_readiness

        report = await check_readiness()
        status_code = 200 if report.get("status") == "ready" else 503
        return JSONResponse(status_code=status_code, content=success_envelope(report))

    @app.get("/api/v1/system/setup-status")
    async def system_setup_status() -> dict[str, object]:
        from sqlalchemy import func, select

        from pharmaos_api.db import get_session_factory
        from pharmaos_api.models import Branch, User
        from pharmaos_api.security import keystore
        from pharmaos_api.services import installation_state

        async with get_session_factory()() as session:
            users = (await session.execute(select(func.count()).select_from(User))).scalar_one()
            branches = (
                await session.execute(select(func.count()).select_from(Branch))
            ).scalar_one()
            state = await installation_state.get_all(session)
        return success_envelope(
            {
                "users": users,
                "branches": branches,
                "setup_complete": state.get("setup_complete") == "1",
                "last_completed_step": state.get("last_completed_step", "none"),
                "backup_key_exported": keystore.backup_key_exported(),
            }
        )

    @app.post("/api/v1/system/setup-complete", response_model=None)
    async def system_setup_complete(
        actor: User = Depends(get_current_user),
        _: None = Depends(require_permission("settings.users")),
    ) -> dict[str, object] | JSONResponse:
        """F-010: finishing first-run setup needs the OWNER's session (settings.users =
        super_admin). Anonymous callers get 401: the desktop shell already falls back to
        the OS-level `pharmaos-api setup-complete` CLI when this returns non-2xx.
        The actor is logged and recorded in installation_state."""
        from pharmaos_api.db import get_session_factory
        from pharmaos_api.security import keystore
        from pharmaos_api.services import installation_state

        if not keystore.backup_key_exported():
            return JSONResponse(
                status_code=409,
                content=error_envelope(
                    ErrorCode.BACKUP_KEY_EXPORT_REQUIRED,
                    "Export and store the offline backup key before finishing setup.",
                ),
            )

        async with get_session_factory()() as session:
            if await installation_state.is_setup_complete(session):
                return success_envelope({"status": "complete", "already_complete": True})
            await installation_state.set_values(
                session,
                {
                    "setup_complete": "1",
                    "last_completed_step": "complete",
                    "setup_completed_by": actor.username,
                    "setup_completed_at": dt.datetime.now(dt.UTC).isoformat(),
                },
            )
        logger.info("first-run setup completed by owner session user=%s", actor.username)
        return success_envelope({"status": "complete"})

    return app


app = create_app()


def run() -> None:
    """Entry point — binds to 127.0.0.1 only (CLAUDE.md local security rule)."""
    import uvicorn

    from pharmaos_api.config import get_settings

    s = get_settings()
    uvicorn.run("pharmaos_api.main:app", host=s.api_host, port=s.api_port)
