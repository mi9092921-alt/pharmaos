"""Operational CLI.

bootstrap-admin: create the first super_admin user (Phase 0 acceptance:
"clean copy -> docker compose up -> migrate -> super_admin login").

The super_admin ROLE row is upserted here by code (the same code-defined
role the M7 seeder maintains) — never created by hand in the DB.
Credentials come from arguments/environment — never hardcoded (forbidden #4).

backup create / backup restore-drill / backup export-key / backup import-key /
backup restore: operational entry points for the encrypted-backup subsystem.
export-key prints the backup key ONCE for the owner to store OFFLINE — it is
the recovery root; import-key brings it back on a fresh device (never as a
command-line argument — process lists/shell history must not see it); restore
is the safe cluster-level path (staging -> verify -> promote, decision 11).

migrate: apply pending SQL migrations + re-apply code-defined seeds with the
EXACT semantics of packages/db/scripts/apply-migrations.sh (the bash script
stays the CI path; the device has no bash/psql — asyncpg only).

compliance-drain: branch-wide ETA/EDA outbox drain for the scheduled task —
no actor (audit rows carry NULL actor = system, by design) and FAIL-CLOSED in
production when only the local simulator is configured.

Every maintenance command (backup/restore/migrate/catalog-seed and the
first-run flow) holds the device-wide maintenance mutex — a 02:00 scheduled
backup can never collide with a manual restore.

Usage:
    python -m pharmaos_api.cli bootstrap-admin --username <name> --full-name <name>
    (password via PHARMAOS_ADMIN_PASSWORD env var or interactive prompt)
    python -m pharmaos_api.cli backup create [--backup-dir PATH] [--no-cloud]
    python -m pharmaos_api.cli backup restore-drill --file PATH --drill-database-url URL
    python -m pharmaos_api.cli backup export-key
    python -m pharmaos_api.cli backup import-key [--stdin]
    python -m pharmaos_api.cli backup restore --file PATH [--pgdata DIR]
    python -m pharmaos_api.cli migrate [--preflight-only]
    python -m pharmaos_api.cli health
    python -m pharmaos_api.cli support-bundle --out PATH
    python -m pharmaos_api.cli compliance-drain
"""

import argparse
import asyncio
import getpass
import json as _json
import logging
import os
import pathlib
import sys
import uuid
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import func, select

from pharmaos_api.db import get_session_factory
from pharmaos_api.maintenance import MaintenanceBusyError, maintenance_lock
from pharmaos_api.models import Role, User
from pharmaos_api.security.passwords import hash_password, validate_password_policy
from pharmaos_api.timeutil import pharmacy_today

SUPER_ADMIN_ROLE_CODE = "super_admin"
SUPER_ADMIN_ROLE_NAME_AR = "مالك النظام"

# Exit code for "another maintenance operation is running" — schedulers can
# distinguish it from a real failure (StartWhenAvailable retries later).
MAINTENANCE_BUSY_EXIT = 5
logger = logging.getLogger(__name__)


async def _bootstrap_admin(username: str, full_name: str, password: str) -> int:
    violations = validate_password_policy(password)
    if violations:
        print(f"password policy violations: {', '.join(violations)}", file=sys.stderr)
        return 2

    async with get_session_factory()() as session:
        existing_user = (
            await session.execute(
                select(func.count()).select_from(User).where(User.is_deleted.is_(False))
            )
        ).scalar_one()
        if existing_user > 0:
            print(
                "a user already exists on this device - the first-run step is "
                "already done (open PharmaOS and log in).",
                file=sys.stderr,
            )
            return 1

        role = (
            await session.execute(select(Role).where(Role.code == SUPER_ADMIN_ROLE_CODE))
        ).scalar_one_or_none()
        if role is None:
            role = Role(
                code=SUPER_ADMIN_ROLE_CODE, name_ar=SUPER_ADMIN_ROLE_NAME_AR, is_system=True
            )
            session.add(role)
            await session.flush()

        existing = (
            await session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if existing is not None:
            print(f"user '{username}' already exists — nothing to do.", file=sys.stderr)
            return 1

        user = User(
            username=username,
            full_name=full_name,
            password_hash=hash_password(password),
            role_id=role.id,
        )
        session.add(user)
        await session.commit()
        print(f"super_admin '{username}' created.")
        return 0


def _backup_create(backup_dir: Path, *, cloud: bool) -> int:
    from pharmaos_api.config import get_settings
    from pharmaos_api.services import backup_service

    try:
        result = backup_service.create_backup_job(backup_dir, cloud=cloud)
        print(f"backup created: {backup_dir / str(result['file_name'])}")
        print("checksum sidecar: written")
        if result["secondary_file_name"]:
            print(f"secondary copy: {result['secondary_file_name']}")
        if cloud:
            print(
                "cloud copy: uploaded"
                if result["cloud_uploaded"]
                else "cloud copy: skipped (not configured)"
            )
        if result["pruned_count"]:
            print(
                f"retention: pruned {result['pruned_count']} old backup(s) "
                f"(keeping newest {get_settings().backup_keep_count})"
            )
        return 0
    except Exception as exc:
        logger.exception("Backup job failed (directory=%s)", backup_dir)
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1


def _backup_restore_drill(backup_file: Path, drill_database_url: str) -> int:
    from pharmaos_api.services import backup_service

    counts = backup_service.restore_drill(backup_file, drill_database_url=drill_database_url)
    print(f"restore drill OK: {counts}")
    return 0


def _backup_export_key() -> int:
    from pharmaos_api.security import keystore

    key = keystore.ensure_backup_key().hex()
    keystore.mark_backup_key_exported()
    print(key)
    print(
        "⚠️  Store this backup key OFFLINE (paper/sealed envelope). "
        "Without it, backups cannot be restored after device loss.",
        file=sys.stderr,
    )
    return 0


def _backup_import_key(*, use_stdin: bool) -> int:
    """Import the offline recovery key — NEVER from a command-line argument
    (process lists, shell history and scheduler logs would capture it)."""
    from pharmaos_api.services import backup_service

    key = sys.stdin.read() if use_stdin else getpass.getpass("offline backup key (hex): ")
    try:
        backup_service.import_backup_key(key)
    except ValueError as exc:
        print(f"invalid backup key: {exc}", file=sys.stderr)
        return 2
    print("backup key imported (marked owner-provided) — keep the paper copy safe.")
    return 0


def _backup_import_keys(backup_file: Path) -> int:
    """Import ONLY the clock HMAC key from a backup (P4 §M2).

    Refuses when a key already exists, touches no DB and no other secret.
    Full `restore` REPLACES secrets on promotion; `import-keys` is the
    surgical complement for a device whose DB is fine but key is lost.
    """
    from pharmaos_api.services import backup_service

    try:
        members = backup_service.decrypt_backup(backup_file)
        keys = backup_service.parse_keys_bundle(members, require_db_password=False)
        backup_service.import_clock_key_only(keys)
    except Exception as exc:
        print(f"import-keys failed: {exc}", file=sys.stderr)
        return 1
    print("clock HMAC key imported — no other secret touched, no DB touched.")
    return 0


def _backup_restore(backup_file: Path, pgdata: Path, live_port: int, staging_port: int) -> int:
    """Safe cluster-level restore: staging -> verify -> promote (decision 11).
    Any failure rolls the device back to exactly its pre-restore state."""
    from pharmaos_api.services import backup_service

    try:
        report = backup_service.restore_to_cluster(
            backup_file,
            pgdata_dir=pgdata,
            live_port=live_port,
            staging_port=staging_port,
        )
    except Exception as exc:
        print(f"restore failed: {exc}", file=sys.stderr)
        return 1
    print("restore promoted and verified:")
    print(_json.dumps(report, indent=2, default=str))
    return 0


def _migrate(
    database_url: str | None,
    migrations_dir: str | None,
    seeds_dir: str | None,
    preflight_only: bool = False,
) -> int:
    """Device migration path (decision 7) — bash-script semantics, asyncpg.

    Wave 1 §3: the upgrade gate runs first. A database that already has a
    schema takes a mandatory encrypted backup before the first migration
    statement; a failed backup aborts the upgrade (exit 4) instead of leaving a
    half-upgraded pharmacy. `--preflight-only` prints the plan and changes
    nothing — that is what the installer and a support call use.
    """
    from pharmaos_api.config import get_settings
    from pharmaos_api.migrations_runner import (
        MigrationError,
        _load_migrations,
        default_migrations_dir,
        run_migrations,
    )
    from pharmaos_api.services import backup_service, upgrade_gate
    from pharmaos_api.utils_async import run_coro_sync

    settings = get_settings()
    dsn = database_url or settings.resolved_database_url
    resolved_migrations_dir = Path(migrations_dir) if migrations_dir else default_migrations_dir()
    migrations = _load_migrations(resolved_migrations_dir)
    backup_dir = backup_service.default_backup_dir()
    preflight = run_coro_sync(
        upgrade_gate.preflight(
            dsn,
            migrations=migrations,
            backup_dir=backup_dir,
            min_free_bytes=int(settings.disk_free_min_bytes),
        )
    )
    if preflight_only:
        print(_json.dumps(preflight, indent=2, default=str))
        return 0

    try:
        # `main()` already holds the device-wide maintenance lock for migrate.
        upgrade_state = upgrade_gate.ensure_pre_migration_backup(
            backup_dir=backup_dir, report=preflight, lock_held=True
        )
    except upgrade_gate.UpgradeBlockedError as exc:
        print(f"migrate blocked before applying anything: {exc}", file=sys.stderr)
        return 4

    try:
        report = run_migrations(
            dsn,
            migrations_dir=resolved_migrations_dir,
            seeds_dir=Path(seeds_dir) if seeds_dir else None,
        )
    except MigrationError as exc:
        print(f"migrate failed: {exc}", file=sys.stderr)
        if upgrade_state is not None:
            print(
                "the pre-upgrade backup recorded in "
                f"{backup_dir / upgrade_gate.UPGRADE_STATE_FILENAME} is the rollback point "
                f"({upgrade_state.get('backup_file')})",
                file=sys.stderr,
            )
        return 1
    print(
        _json.dumps(
            {
                "applied": report["applied"],
                "skipped": len(report["skipped"]),  # type: ignore[arg-type]
                "ledger_mismatches": report.get("ledger_mismatches", 0),
                "seeds": report["seeds"],
                "pre_upgrade_backup": (
                    upgrade_state.get("backup_file") if upgrade_state is not None else None
                ),
            },
            indent=2,
        )
    )
    return 0


#: Redaction for the support bundle. A support zip leaves the pharmacy, so it
#: carries logs and diagnostics and never a secret (Wave 1 §4).
_SECRET_LINE_PATTERNS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "private_key",
    "-----begin",
    "backup_key",
    "db_password",
    "encryption_key",
    "cookie",
)


def _redact_line(line: str) -> str:
    lowered = line.lower()
    if any(pattern in lowered for pattern in _SECRET_LINE_PATTERNS):
        return "[redacted]\n"
    return line


def _support_bundle(out: Path, logs_dir: Path | None) -> int:
    """Zip the logs + diagnostics a support call needs, with secrets removed.

    Contents: redacted log files, the backup status file, the upgrade receipt,
    the operational health report and a versions line. Never the database, never
    the keystore, never an env dump.
    """
    import zipfile

    from pharmaos_api import __version__
    from pharmaos_api.config import default_data_dir, get_settings
    from pharmaos_api.services import backup_service, operational_health
    from pharmaos_api.utils_async import run_coro_sync

    settings = get_settings()
    data_dir = default_data_dir()
    log_root = logs_dir or (data_dir / "logs")
    backup_dir = backup_service.default_backup_dir()
    out.parent.mkdir(parents=True, exist_ok=True)

    def _health() -> dict[str, object]:
        from pharmaos_api.db import get_session_factory

        async def _go() -> dict[str, object]:
            async with get_session_factory()() as session:
                return await operational_health.build_report(session)

        return run_coro_sync(_go())

    try:
        health = _health()
    except Exception as exc:  # noqa: BLE001 - a bundle without health still helps
        health = {"error": f"operational health unavailable: {exc}"}

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(
            "versions.txt",
            f"app_version={__version__}\n"
            f"environment={settings.pharmaos_env}\n"
            f"expected_schema={backup_service.SUPPORTED_SCHEMA_VERSION}\n",
        )
        bundle.writestr("operational-health.json", _json.dumps(health, indent=2, default=str))
        status_file = backup_dir / backup_service.STATUS_FILENAME
        if status_file.is_file():
            bundle.writestr(
                "backup-status.json",
                status_file.read_text(encoding="utf-8", errors="replace"),
            )
        upgrade_file = backup_dir / "upgrade_state.json"
        if upgrade_file.is_file():
            bundle.writestr(
                "upgrade-state.json",
                upgrade_file.read_text(encoding="utf-8", errors="replace"),
            )
        if log_root.is_dir():
            for log_file in sorted(log_root.glob("*.log"))[-20:]:
                try:
                    text = log_file.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                redacted = "".join(_redact_line(line) for line in text.splitlines(True))
                bundle.writestr(f"logs/{log_file.name}", redacted)
    print(str(out))
    return 0


async def _health_report() -> int:
    """Print the operational health report (same payload as the dashboard)."""
    from pharmaos_api.db import get_session_factory
    from pharmaos_api.services import operational_health

    async with get_session_factory()() as session:
        report = await operational_health.build_report(session)
    print(_json.dumps(report, indent=2, default=str))
    return 0


async def _compliance_drain() -> int:
    """Branch-wide ETA/EDA outbox drain (decisions 8): every active branch,
    actor=None (audit actor_user_id NULL = system, by design), fail-closed in
    production when only the local simulator is configured. Designed for the
    15-minute scheduled task — no interactive context, no branch argument."""
    from pharmaos_api.models import Branch
    from pharmaos_api.services.compliance import ereceipt_service, tt_service

    out: dict[str, object] = {}
    async with get_session_factory()() as session:
        branches = (
            (await session.execute(select(Branch).where(Branch.is_deleted.is_(False))))
            .scalars()
            .all()
        )
        for branch in branches:
            out[str(branch.id)] = {
                "ereceipts": await ereceipt_service.drain(session, branch_id=branch.id),
                "tt_events": await tt_service.drain(session, branch_id=branch.id),
            }
    print(_json.dumps({"branches": out}, indent=2, default=str))
    return 0


async def _bootstrap_branch(name: str) -> int:
    """Create the first branch (country/currency from settings — EG/EGP default)."""
    from pharmaos_api.config import get_settings
    from pharmaos_api.models import Branch

    s = get_settings()
    async with get_session_factory()() as session:
        existing = (
            (await session.execute(select(Branch).where(Branch.is_deleted.is_(False))))
            .scalars()
            .first()
        )
        if existing is not None:
            print(f"branch already exists: {existing.name} ({existing.id})", file=sys.stderr)
            return 1
        branch = Branch(name=name, country_code=s.country_code, currency_code=s.default_currency)
        session.add(branch)
        await session.commit()
        print(f"branch created: {branch.id}")
        return 0


async def _ddi_review_status() -> int:
    """Print the active DDI dataset record and whether its review is attested."""
    from pharmaos_api.services import ddi_service

    async with get_session_factory()() as session:
        state = await ddi_service.get_active_dataset_review(session)
    if state is None:
        print("no active DDI dataset record", file=sys.stderr)
        return 1
    for key, value in state.items():
        print(f"{key}: {value}")
    if state["release_status"] == "CLINICALLY_APPROVED" and (
        state["review_attestation"] != "attested"
    ):
        print(
            "WARNING: release_status claims CLINICALLY_APPROVED but no review is attested "
            "(no recorded evidence). Run ddi-attest-review after a real clinical review.",
            file=sys.stderr,
        )
    return 0


async def _ddi_attest_review(
    username: str, password: str, dataset_version: str, evidence: str
) -> int:
    """A pharmacist / owner records that THEY reviewed `dataset_version`.

    Re-authenticates with the person's own password (a shell on the device is not
    enough) and requires an evidence reference. Never run on someone's behalf."""
    from pharmaos_api.errors import ApiError
    from pharmaos_api.security.passwords import verify_password
    from pharmaos_api.services import ddi_service

    async with get_session_factory()() as session:
        actor = (
            await session.execute(
                select(User).where(User.username == username, User.is_deleted.is_(False))
            )
        ).scalar_one_or_none()
        if (
            actor is None
            or not actor.is_active
            or not verify_password(actor.password_hash, password)
        ):
            print("authentication failed", file=sys.stderr)
            return 1
        try:
            state = await ddi_service.attest_dataset_review(
                session, actor=actor, dataset_version=dataset_version, evidence_ref=evidence
            )
        except ApiError as exc:
            print(f"refused: {exc.code} {exc.message}", file=sys.stderr)
            return 1
    print(f"attested: {state.get('dataset_version')} by {username}")
    return 0


async def _skeleton_demo_data() -> int:
    """Walking-skeleton demo data: one medication (box/strip/tablet + barcode + batch).

    Exists so the M12 hardware test (scan -> sale -> print) can run on a fresh
    device BEFORE Phase 1 catalog seeding. Idempotent by barcode.
    """
    import datetime as dt
    from decimal import Decimal

    from pharmaos_api.models import (
        Branch,
        Medication,
        MedicationBarcode,
        MedicationBatch,
    )
    from pharmaos_api.models.catalog import MedicationPackaging as Packaging

    demo_barcode = "6224000000017"
    async with get_session_factory()() as session:
        branch = (
            (await session.execute(select(Branch).where(Branch.is_deleted.is_(False))))
            .scalars()
            .first()
        )
        if branch is None:
            print("no branch — run bootstrap-branch first.", file=sys.stderr)
            return 1
        exists = (
            await session.execute(
                select(MedicationBarcode).where(MedicationBarcode.barcode == demo_barcode)
            )
        ).scalar_one_or_none()
        if exists is not None:
            print("demo data already present.", file=sys.stderr)
            return 1

        from sqlalchemy import text as sql_text

        from pharmaos_api.models.base import Base  # noqa: F401  (explicit models below)

        unit_ids: dict[str, str] = {}
        for name_ar in ("علبة", "شريط", "قرص"):
            row = (
                await session.execute(
                    sql_text(
                        "INSERT INTO units (name_ar) VALUES (:n) "
                        "ON CONFLICT (name_ar) DO UPDATE SET name_ar=EXCLUDED.name_ar RETURNING id"
                    ).bindparams(n=name_ar)
                )
            ).scalar_one()
            unit_ids[name_ar] = str(row)

        med = Medication(trade_name="Panadol Demo 500mg", trade_name_ar="بنادول تجريبي ٥٠٠")
        session.add(med)
        await session.flush()

        levels = [
            Packaging(
                medication_id=med.id,
                level=1,
                unit_id=unit_ids["علبة"],
                name_ar="علبة",
                qty_in_parent=None,
                selling_price=Decimal("90.00"),
            ),
            Packaging(
                medication_id=med.id,
                level=2,
                unit_id=unit_ids["شريط"],
                name_ar="شريط",
                qty_in_parent=Decimal(3),
                selling_price=Decimal("30.00"),
                is_default_sale=True,
            ),
            Packaging(
                medication_id=med.id,
                level=3,
                unit_id=unit_ids["قرص"],
                name_ar="قرص",
                qty_in_parent=Decimal(10),
                selling_price=Decimal("3.50"),
            ),
        ]
        session.add_all(levels)
        await session.flush()

        session.add(MedicationBarcode(medication_id=med.id, barcode=demo_barcode, is_primary=True))
        session.add(
            MedicationBatch(
                branch_id=branch.id,
                medication_id=med.id,
                batch_number="DEMO-001",
                expiry_date=pharmacy_today() + dt.timedelta(days=365),
                quantity=Decimal(300),
                purchase_price=Decimal("2.00"),
            )
        )
        await session.commit()
        print(f"demo medication ready — barcode: {demo_barcode} (300 tablets in stock)")
        return 0


async def _skeleton_sale(barcode: str, qty: str, print_host: str | None, out_file: str) -> int:
    """The M12 vertical slice: scan -> sale (FEFO, atomic) -> ESC/POS receipt."""
    from decimal import Decimal

    from sqlalchemy import select as sa_select

    from pharmaos_api.models import Branch, InvoiceItem, User
    from pharmaos_api.printing.escpos import ReceiptData, ReceiptLine, build_receipt, send_raw
    from pharmaos_api.services import sales_service

    async with get_session_factory()() as session:
        branch = (
            (await session.execute(sa_select(Branch).where(Branch.is_deleted.is_(False))))
            .scalars()
            .first()
        )
        cashier = (
            (await session.execute(sa_select(User).where(User.is_deleted.is_(False))))
            .scalars()
            .first()
        )
        if branch is None or cashier is None:
            print(
                "need a branch and a user — run bootstrap-branch / bootstrap-admin.",
                file=sys.stderr,
            )
            return 1

        scan = await sales_service.resolve_barcode(session, barcode)
        invoice = await sales_service.create_sale(
            session,
            branch_id=branch.id,
            lines=[sales_service.SaleLine(barcode=barcode, quantity=Decimal(qty))],
            cashier=cashier,
        )
        items = (
            (
                await session.execute(
                    sa_select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id)
                )
            )
            .scalars()
            .all()
        )

        payload = build_receipt(
            ReceiptData(
                pharmacy_name="PharmaOS",
                branch_name=branch.name,
                invoice_number=invoice.invoice_number,
                created_at_display=invoice.created_at.strftime("%Y-%m-%d %H:%M"),
                lines=[
                    ReceiptLine(
                        name=scan.trade_name_ar or scan.trade_name,
                        quantity=item.quantity,
                        unit_name=scan.packaging_name_ar,
                        line_total=item.line_total,
                    )
                    for item in items
                ],
                subtotal=invoice.subtotal,
                discount=invoice.discount_amount,
                total=invoice.total,
                currency_symbol="ج.م",
                thank_you_message="شكراً لزيارتكم — نتمنى لكم الشفاء العاجل",
            )
        )
        summary = f"total {invoice.total} {invoice.currency_code}"
        print(f"sale completed: {invoice.invoice_number} — {summary}")
        if print_host:
            send_raw(payload, host=print_host)
            print(f"receipt sent to printer at {print_host}:9100 (drawer pulse included)")
        else:
            # One-shot CLI write; blocking I/O is fine here (no event-loop traffic).
            with open(out_file, "wb") as fh:  # noqa: ASYNC230
                fh.write(payload)
            print(f"no printer host given — ESC/POS bytes written to {out_file}")
        return 0


async def _catalog_seed(file_path: str, price_source: str, update_prices: bool) -> int:
    """P1-M6: seed/import the catalog from CSV (CC0 dataset) or XLSX (staff template).
    --update-prices: the same file also refreshes existing items' level-1 prices
    (old -> new recorded in price history) — the monthly price-list path."""
    from pharmaos_api.services.seed_service import seed_catalog

    async with get_session_factory()() as session:
        report = await seed_catalog(
            session,
            file_path=Path(file_path),
            price_source=price_source,
            update_prices=update_prices,
        )
    print(_json.dumps(report.as_dict(), ensure_ascii=False, indent=1))
    return 0 if not report.errors else 3


async def _catalog_workbook(
    file_path: str | None,
    *,
    dry_run: bool,
    limit: int | None,
    offset: int,
    report_path: str | None,
    purge_demo: bool,
) -> int:
    """WAVE 3 slice 2: import the pharmacy's workbook as catalog, or purge demo stock.

    --dry-run runs every stage for real and rolls back, so the counts are the counts
    the real import would produce.
    """
    import json as _json

    from pharmaos_api.catalog_workbook_import import import_workbook, purge_demo_stock
    from pharmaos_api.models import User

    async with get_session_factory()() as session:
        actor = (
            await session.execute(
                select(User).where(User.is_deleted.is_(False)).order_by(User.created_at).limit(1)
            )
        ).scalar_one_or_none()
        if actor is None:
            print("no user exists yet: create the first admin before importing")
            return 5

        if purge_demo:
            removed = await purge_demo_stock(session, actor=actor)
            print(_json.dumps({"demo_stock_removed": removed}, ensure_ascii=False))
            return 0

        if file_path is None:
            print("--file is required unless --purge-demo is given")
            return 2
        counts = await import_workbook(
            session, actor=actor, path=file_path, dry_run=dry_run, limit=limit, offset=offset
        )
    payload = counts.as_dict()
    payload["dry_run"] = dry_run
    text_out = _json.dumps(payload, ensure_ascii=False, indent=1)
    print(text_out)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as handle:  # noqa: ASYNC230
            handle.write(text_out)
    return 0


async def _inventory_maintenance(command: str) -> int:
    """P1-M7/M11: drift check / cache rebuild / expiry sweep (periodic + at boot)."""
    import json as _json

    from pharmaos_api.models import Branch
    from pharmaos_api.services import inventory_service

    async with get_session_factory()() as session:
        out: dict[str, object] = {}
        if command == "expiry-sweep":
            out["expiry_sweep"] = await inventory_service.expiry_sweep(session)
        else:
            branches = (
                (await session.execute(select(Branch).where(Branch.is_deleted.is_(False))))
                .scalars()
                .all()
            )
            for branch in branches:
                if command == "rebuild":
                    out[str(branch.id)] = {
                        "rows": await inventory_service.rebuild_cache(session, branch.id)
                    }
                else:
                    drift = await inventory_service.drift_check(session, branch.id)
                    out[str(branch.id)] = {"drift_rows": drift}
    print(_json.dumps(out, ensure_ascii=False, indent=1))
    if command == "check" and any(v["drift_rows"] for v in out.values()):  # type: ignore[index]
        return 4
    return 0


async def _catalog_cold_chain_review(csv_path: str | None) -> list[Sequence[object]]:
    """Stocktake M2: the is_cold_chain keyword backfill is a heuristic — this
    review lists the DISAGREEMENTS for a human pass right after migrating:
    (a) storage_conditions suggests cold but the flag is unset (false
    negatives would MISS the fridge in the daily-quick scope);
    (b) the flag is set with no cold keyword (false positives)."""
    import json as _json

    from sqlalchemy import text as _text

    async with get_session_factory()() as session:
        rows = (await session.execute(_text("""
                    SELECT id, trade_name, trade_name_ar, storage_conditions AS sc,
                           is_cold_chain
                    FROM medications
                    WHERE NOT is_deleted
                      AND (
                        (storage_conditions IS NOT NULL AND NOT is_cold_chain
                         AND (sc ~* :pat))
                        OR (is_cold_chain AND (storage_conditions IS NULL
                                               OR NOT (sc ~* :pat)))
                      )
                    ORDER BY trade_name
                    """).bindparams(pat="تبريد|ثلاجة|2-8|2–8|cold|refriger"))).all()
    out = [
        {
            "id": str(r[0]),
            "trade_name": r[1],
            "trade_name_ar": r[2],
            "storage_conditions": r[3],
            "is_cold_chain": r[4],
        }
        for r in rows
    ]
    print(_json.dumps(out, ensure_ascii=False, indent=1))
    print(f"candidates: {len(out)}", file=sys.stderr)
    return list(rows)


def _write_cold_chain_csv(csv_path: str, rows: list[Sequence[object]]) -> None:
    import csv as _csv

    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = _csv.writer(fh)
        w.writerow(["id", "trade_name", "trade_name_ar", "storage_conditions", "is_cold_chain"])
        for r in rows:
            w.writerow([str(r[0]), r[1], r[2], r[3], r[4]])
    print(f"CSV written: {csv_path}")


async def _alerts_evaluate() -> int:
    """Evaluate ALERT_RULES for every active branch (P3-M6, ratified D6 —
    boot / CLI / on-demand; cron-able on the device like expiry-sweep)."""
    import json as _json

    from pharmaos_api.services import alerts_service

    async with get_session_factory()() as session:
        out = await alerts_service.evaluate_all(session)
    print(_json.dumps(out, indent=2, default=str))
    return 0


async def _notifications_drain_email() -> int:
    """Drain queued email notifications through the configured provider
    (P3-M7, ratified D5/D6 — cron-able on the device like alerts-evaluate).
    The NoopEmailProvider default keeps every row pending (nothing claimed,
    nothing lost); a configured provider marks sent_at only on an actual
    send."""
    import json as _json

    from pharmaos_api.services import notification_service

    async with get_session_factory()() as session:
        out = await notification_service.dispatch_pending_email(session)
    print(_json.dumps(out, indent=2))
    return 0


def _device_init(pgdata: str | None) -> int:
    """First-run device provisioning (installer decisions 1/12) - runs in the
    DAILY USER's session so DPAPI keys are minted by the account that will
    read them forever. Generates the DB password in memory, initdb's the
    cluster with the runtime contract (SCRAM + builtin C.UTF-8), stores
    DB_PASSWORD in the keystore, and securely deletes the transient pwfile.
    Idempotent: refuses to run twice (a second run would create a cluster the
    keystore cannot authenticate to)."""
    from pathlib import Path as _Path

    from pharmaos_api.config import default_data_dir, get_settings
    from pharmaos_api.security import keystore
    from pharmaos_api.services import backup_service

    s = get_settings()
    pgdata_dir = _Path(pgdata) if pgdata else default_data_dir() / "pgdata"
    stored = keystore.get_db_password()
    cluster_ready = (pgdata_dir / "PG_VERSION").is_file()

    if cluster_ready and not stored:
        # Never point a new password at an existing cluster. The database may
        # contain encrypted production data and the other DPAPI secrets may
        # still be recoverable under the original Windows profile.
        print(
            "device keystore is missing DB_PASSWORD while an existing PostgreSQL "
            "cluster is present; refusing reinitialization. Restore the original "
            "Windows keystore or an encrypted PharmaOS backup.",
            file=sys.stderr,
        )
        return 3

    if stored and cluster_ready:
        print(
            "device already provisioned (keystore + cluster present) - nothing to do.",
            file=sys.stderr,
        )
        return 1

    # The DPAPI-stored password is the recovery root for the CLUSTER: when the
    # keystore survived but pgdata was wiped (or the reverse), re-create the
    # cluster WITH the stored password instead of failing - the device heals.
    password = stored or os.urandom(24).hex()  # URL-safe hex; strong (192 bits)
    # The installer grants Modify to pgdata itself, but not to its parent
    # (ProgramData\PharmaOS). Keep all recovery work inside writable paths;
    # renaming pgdata beside itself fails for a normal daily Windows user.
    pgdata_dir.mkdir(parents=True, exist_ok=True)
    if not cluster_ready and any(pgdata_dir.iterdir()):
        # initdb requires an empty/nonexistent dir. Quarantine leftovers in the
        # writable backups directory rather than renaming pgdata itself.
        quarantine = default_data_dir() / "backups" / f"pgdata.broken-{uuid.uuid4().hex[:8]}"
        quarantine.mkdir(parents=True, exist_ok=False)
        for entry in list(pgdata_dir.iterdir()):
            entry.rename(quarantine / entry.name)
        print(f"quarantined unusable pgdata at {quarantine}", file=sys.stderr)

    # Provision all non-rotating secrets in the same Windows user context as
    # the DB password *before* initdb. initdb creates PG_VERSION very early;
    # doing it first leaves a false "provisioned" marker when Credential
    # Manager rejects a key write, which strands the next startup in recovery.
    keystore.ensure_jwt_keypair()
    keystore.ensure_encryption_key()
    keystore.ensure_backup_key()
    keystore.set_db_password(password)

    # Build the cluster inside the writable pgdata directory and publish its
    # contents only after initdb and the pinned configuration have completed.
    # The parent is intentionally not writable for daily users, so a sibling
    # staging directory under ProgramData cannot be used here.
    staging_dir = pgdata_dir / f".pgdata-init-{uuid.uuid4().hex[:8]}"
    try:
        backup_service._init_staging(
            staging_dir, db_user=s.db_user, db_password=password, port=s.db_port
        )
        leftovers = [entry for entry in pgdata_dir.iterdir() if entry != staging_dir]
        if leftovers:
            raise RuntimeError(
                "PostgreSQL data directory became non-empty during initialization: "
                f"{', '.join(str(entry) for entry in leftovers[:3])}"
            )
        for entry in list(staging_dir.iterdir()):
            entry.rename(pgdata_dir / entry.name)
        staging_dir.rmdir()
    except Exception:
        # Preserve the failed init for support instead of deleting evidence.
        if staging_dir.exists():
            failed_dir = pgdata_dir / f".pgdata-init-failed-{uuid.uuid4().hex[:8]}"
            try:
                staging_dir.rename(failed_dir)
                print(f"preserved failed PostgreSQL init at {failed_dir}", file=sys.stderr)
            except OSError:
                logger.exception("could not preserve failed PostgreSQL init at %s", staging_dir)
        raise

    print(f"device cluster provisioned: {pgdata_dir}")
    print("next: pharmaos-api migrate")
    return 0


def _setup_status_cmd() -> int:
    import json as _json

    from pharmaos_api.models import Branch
    from pharmaos_api.security import keystore

    async def _collect() -> dict[str, object]:
        from pharmaos_api.services import installation_state

        async with get_session_factory()() as session:
            users = int(
                (await session.execute(select(func.count()).select_from(User))).scalar_one()
            )
            branches = int(
                (await session.execute(select(func.count()).select_from(Branch))).scalar_one()
            )
            state = await installation_state.get_all(session)
        return {
            "users": users,
            "branches": branches,
            "setup_complete": state.get("setup_complete") == "1",
            "last_completed_step": state.get("last_completed_step", "none"),
            "backup_key_exported": keystore.backup_key_exported(),
        }

    print(_json.dumps(asyncio.run(_collect()), indent=2))
    return 0


def _setup_complete() -> int:
    """Flip installation_state.setup_complete (the LAST wizard step - after
    this, a restored device skips the wizard, decision 7)."""
    from pharmaos_api.security import keystore
    from pharmaos_api.services import installation_state

    if not keystore.backup_key_exported():
        print(
            "refusing setup completion: export and store the offline backup key first "
            "(backup export-key).",
            file=sys.stderr,
        )
        return 2

    async def _mark() -> None:
        async with get_session_factory()() as session:
            await installation_state.set_values(
                session,
                {"setup_complete": "1", "last_completed_step": "complete"},
            )

    asyncio.run(_mark())
    print("setup marked complete.")
    return 0


async def _postgres_settings_async(assert_expected: bool) -> int:
    """Print and optionally assert the PostgreSQL durability contract."""
    import asyncpg

    from pharmaos_api.config import get_settings

    expected = {
        "wal_level": "replica",
        "synchronous_commit": "on",
        "fsync": "on",
        "full_page_writes": "on",
    }
    conn = await asyncpg.connect(get_settings().resolved_database_url)
    try:
        actual = {
            name: str(await conn.fetchval("SELECT current_setting($1)", name)) for name in expected
        }
    finally:
        await conn.close()
    print(_json.dumps({"actual": actual, "expected": expected}, indent=2))
    mismatches = {k: (actual[k], v) for k, v in expected.items() if actual[k] != v}
    if assert_expected and mismatches:
        print(f"postgres durability contract FAILED: {mismatches}", file=sys.stderr)
        return 3
    return 0


def _postgres_settings(assert_expected: bool) -> int:
    return asyncio.run(_postgres_settings_async(assert_expected))


def _device_reset() -> int:
    """Delete the device keystore secrets (smoke-test/debug tool). DANGEROUS on
    a device with real data: the encrypted fields become undecryptable unless
    the keys were bundled in a backup. Requires --yes."""
    from pharmaos_api.security import keystore

    names = [
        keystore.DB_PASSWORD_NAME,
        keystore.JWT_PRIVATE_KEY_NAME,
        keystore.JWT_PUBLIC_KEY_NAME,
        keystore.ENCRYPTION_KEY_NAME,
        keystore.BACKUP_KEY_NAME,
        keystore.BACKUP_KEY_IMPORTED_FLAG,
        keystore.BACKUP_KEY_EXPORTED_FLAG,
        keystore.CLOCK_HMAC_KEY_NAME,
    ]
    for name in names:
        keystore.delete_secret(name)
    print(f"deleted {len(names)} keystore entries (service '{keystore.SERVICE_NAME}').")
    return 0


def _device_health() -> int:
    """Print non-secret device/keystore health for support and upgrades."""
    from pharmaos_api.config import default_data_dir
    from pharmaos_api.security import keystore

    data_dir = default_data_dir()

    def _safe_is_file(path: Path) -> bool | None:
        try:
            return path.is_file()
        except OSError:
            # Support may run under a non-owner account that cannot inspect
            # protected pgdata. Unknown is safer and more useful than a crash.
            return None

    result = {
        "data_dir": str(data_dir),
        "cluster_present": _safe_is_file(data_dir / "pgdata" / "PG_VERSION"),
        "license_store_present": _safe_is_file(data_dir / "license-store.json"),
        "keystore": keystore.device_secret_health(),
    }
    print(_json.dumps(result, indent=2, sort_keys=True))
    return 0


def _pki(args: argparse.Namespace) -> int:
    """Root CA and gateway certificate operations (plan §4.5, D18-B)."""
    from pharmaos_api.services import pki_service

    base = pathlib.Path(args.dir) if getattr(args, "dir", None) else pki_service.default_dir()
    try:
        if args.pki_command == "init":
            print(pki_service.dumps(pki_service.init_root(base, force=args.force)))
        elif args.pki_command == "issue-leaf":
            kwargs = {"hosts": args.host}
            if args.days is not None:
                kwargs["days"] = args.days
            print(pki_service.dumps(pki_service.issue_leaf(base, **kwargs)))
        elif args.pki_command == "status":
            print(pki_service.dumps(pki_service.status(base)))
        elif args.pki_command == "caddyfile":
            print(pki_service.caddyfile(base, listen=args.listen, upstream=args.upstream))
        else:  # pragma: no cover - argparse enforces the choices
            return 2
    except pki_service.PkiError as exc:
        print(f"pki: {exc}", file=sys.stderr)
        return 1
    return 0


async def _till_caddyfile(args: argparse.Namespace) -> int:
    """Write the till gateway Caddyfile from the till registry, then reload the gateway.

    The allowlist is the active tills, never a typed list, so the file cannot
    drift from the registry. Refuses (exit 1, reason on stderr) when the gateway
    is off, when the gateway secret is missing, when no till is active, when a
    till address cannot be matched, or when no reload command is configured — in
    every one of those cases nothing is written.
    """
    from pharmaos_api.db import get_session_factory
    from pharmaos_api.security import keystore
    from pharmaos_api.services import pki_service, till_gateway_service

    if args.create_token:
        keystore.ensure_till_gateway_token()
    pki_dir = pathlib.Path(args.dir) if args.dir else pki_service.default_dir()
    async with get_session_factory()() as session:
        try:
            result = await till_gateway_service.apply(
                session, pki_dir=pki_dir, path=args.out, skip_reload=args.no_reload
            )
        except till_gateway_service.TillGatewayError as exc:
            print(f"pki: {exc}", file=sys.stderr)
            return 1
        await session.commit()
    print(pki_service.dumps(result.as_dict()))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pharmaos-api")
    sub = parser.add_subparsers(dest="command", required=True)

    boot = sub.add_parser("bootstrap-admin", help="Create the first super_admin user.")
    boot.add_argument("--username", required=True)
    boot.add_argument("--full-name", required=True)

    backup = sub.add_parser("backup", help="Encrypted backup operations.")
    backup_sub = backup.add_subparsers(dest="backup_command", required=True)
    b_create = backup_sub.add_parser("create", help="Create an encrypted backup now.")
    b_create.add_argument(
        "--backup-dir",
        default=None,
        help="Default: BACKUP_PATH env, or <data dir>/backups on a production device.",
    )
    b_create.add_argument("--no-cloud", action="store_true")
    b_drill = backup_sub.add_parser("restore-drill", help="Restore into a scratch DB and verify.")
    b_drill.add_argument("--file", required=True)
    b_drill.add_argument("--drill-database-url", required=True)
    backup_sub.add_parser("export-key", help="Print the backup key for OFFLINE safekeeping.")
    b_import = backup_sub.add_parser(
        "import-key",
        help="Import the offline recovery key (hidden prompt or --stdin; never an argument).",
    )
    b_import.add_argument(
        "--stdin", action="store_true", help="Read the key from stdin (automation)."
    )
    b_restore = backup_sub.add_parser(
        "restore",
        help="Safe full restore: staging cluster -> verify -> promote (rollback on failure).",
    )
    b_restore.add_argument("--file", required=True)
    b_restore.add_argument(
        "--pgdata",
        default=None,
        help="Live cluster data dir (default: <data dir>/pgdata).",
    )
    b_restore.add_argument("--live-port", type=int, default=5433)
    b_restore.add_argument("--staging-port", type=int, default=55433)
    b_import_keys = backup_sub.add_parser(
        "import-keys",
        help=(
            "Import ONLY the clock HMAC key from a backup "
            "(refuses when one exists; no DB touched)."
        ),
    )
    b_import_keys.add_argument("--file", required=True)

    pki = sub.add_parser("pki", help="The app's own root CA and gateway certificate.")
    pki_sub = pki.add_subparsers(dest="pki_command", required=True)
    p_init = pki_sub.add_parser("init", help="Create the P-256 root CA (once per pharmacy).")
    p_init.add_argument("--dir", default=None, help="PKI directory (default: system data dir).")
    p_init.add_argument("--force", action="store_true", help="Replace an existing root.")
    p_leaf = pki_sub.add_parser(
        "issue-leaf", help="Issue the 90-day gateway certificate for a LAN address."
    )
    p_leaf.add_argument("--dir", default=None)
    p_leaf.add_argument(
        "--host",
        action="append",
        required=True,
        help="LAN IP or DNS name the phone will dial (repeatable).",
    )
    p_leaf.add_argument("--days", type=int, default=None, help="Validity in days (default 90).")
    p_status = pki_sub.add_parser("status", help="Show the root and leaf state as JSON.")
    p_status.add_argument("--dir", default=None)
    p_caddy = pki_sub.add_parser("caddyfile", help="Print the gateway Caddyfile.")
    p_caddy.add_argument("--dir", default=None)
    p_caddy.add_argument("--listen", default=":8443")
    p_caddy.add_argument("--upstream", default="127.0.0.1:8000")
    p_till_caddy = pki_sub.add_parser(
        "till-caddyfile",
        help="Write the till gateway Caddyfile from the till registry and reload Caddy.",
    )
    p_till_caddy.add_argument(
        "--dir", default=None, help="PKI directory (default: system data dir)."
    )
    p_till_caddy.add_argument(
        "--out", default=None, help="Caddyfile path (default: <data dir>/caddy/Caddyfile.tills)."
    )
    p_till_caddy.add_argument(
        "--create-token",
        action="store_true",
        help="Create the gateway secret in the keystore first if it does not exist yet.",
    )
    p_till_caddy.add_argument(
        "--no-reload",
        action="store_true",
        help="Write the file only (first install, before Caddy is running).",
    )

    b_branch = sub.add_parser("bootstrap-branch", help="Create the first branch.")
    b_branch.add_argument("--name", required=True)

    sub.add_parser(
        "ddi-review-status",
        help="Show the active DDI dataset record and whether its clinical review is attested.",
    )
    ddi_att = sub.add_parser(
        "ddi-attest-review",
        help="Record YOUR clinical review of a DDI dataset version (own password).",
    )
    ddi_att.add_argument("--username", required=True)
    ddi_att.add_argument("--dataset-version", required=True)
    ddi_att.add_argument("--evidence", required=True, help="Where the review is recorded.")

    sub.add_parser("skeleton-demo-data", help="Seed one demo medication for the M12 hardware test.")

    b_sale = sub.add_parser("skeleton-sale", help="M12 slice: scan -> sale -> ESC/POS receipt.")
    b_sale.add_argument("--barcode", required=True)
    b_sale.add_argument("--qty", default="1")
    b_sale.add_argument("--print-host", help="Network ESC/POS printer IP (port 9100).")
    b_sale.add_argument("--out-file", default="receipt.escpos.bin")

    c_workbook = sub.add_parser(
        "catalog-workbook",
        help="Import the inventory workbook as catalog (demo stock kept apart).",
    )
    c_workbook.add_argument("--file", default=None, help="Workbook (.xlsx) to import.")
    c_workbook.add_argument(
        "--dry-run",
        action="store_true",
        help="Run every stage and roll back: report the counts, write nothing.",
    )
    c_workbook.add_argument("--limit", type=int, default=None, help="Import at most N rows.")
    c_workbook.add_argument(
        "--offset", type=int, default=0, help="Skip the first N rows (chunked imports)."
    )
    c_workbook.add_argument("--report", default=None, help="Write the counts JSON to this path.")
    c_workbook.add_argument(
        "--purge-demo",
        action="store_true",
        help="Delete the demo stock rows (catalog, prices and batches untouched).",
    )
    c_seed = sub.add_parser("catalog-seed", help="Seed/import catalog from CSV or XLSX.")
    c_seed.add_argument("--file", required=True)
    c_seed.add_argument("--source", default="seed", choices=["seed", "import"])
    c_seed.add_argument(
        "--update-prices",
        action="store_true",
        help="Existing names get their level-1 price updated (old->new in history).",
    )

    inv = sub.add_parser("inventory", help="Inventory cache maintenance.")
    inv_sub = inv.add_subparsers(dest="inventory_command", required=True)
    inv_sub.add_parser("drift-check", help="Verify cached_quantity == SUM(active batches).")
    inv_sub.add_parser("rebuild-cache", help="Rebuild the derived cache from batch truth.")
    inv_sub.add_parser(
        "expiry-sweep", help="Mark past-expiry active batches as expired (cron-able)."
    )
    ccr = sub.add_parser(
        "catalog-cold-chain-review",
        help="Review is_cold_chain candidates (post-migration; CSV with --csv).",
    )
    ccr.add_argument("--csv", default=None, help="Write the review table as CSV to this path.")
    sub.add_parser(
        "alerts-evaluate",
        help="Evaluate ALERT_RULES idempotently for every branch (P3-M6, cron-able).",
    )
    sub.add_parser(
        "notifications-drain-email",
        help="Send queued email notifications via the configured provider (P3-M7, cron-able).",
    )
    sub.add_parser(
        "compliance-drain",
        help="Branch-wide ETA/EDA outbox drain (installer decision 8; cron-able, actor=None).",
    )
    dev_init = sub.add_parser(
        "device-init",
        help="First-run provisioning: DB password, initdb (SCRAM + builtin C.UTF-8), secrets.",
    )
    dev_init.add_argument("--pgdata", default=None, help="Default: <data dir>/pgdata.")
    sub.add_parser(
        "setup-status",
        help="First-run wizard state (users/branches/setup_complete) as JSON.",
    )
    sub.add_parser("setup-complete", help="Mark first-run setup complete.")
    pg_settings = sub.add_parser(
        "postgres-settings", help="Print PostgreSQL durability settings (installer smoke gate)."
    )
    pg_settings.add_argument("--assert", dest="assert_expected", action="store_true")
    dev_reset = sub.add_parser(
        "device-reset",
        help="Delete device keystore secrets (debug tool; --yes required).",
    )
    dev_reset.add_argument("--yes", action="store_true")
    sub.add_parser(
        "device-health",
        help="Print non-secret device and keystore health for support.",
    )
    m_cmd = sub.add_parser(
        "migrate",
        help="Apply pending SQL migrations + re-apply seeds (device path, asyncpg).",
    )
    m_cmd.add_argument("--database-url", default=None)
    m_cmd.add_argument("--migrations-dir", default=None)
    m_cmd.add_argument("--seeds-dir", default=None)
    # Wave 1 §3: show what an upgrade would do (and whether a backup is
    # required) without touching the database.
    m_cmd.add_argument("--preflight-only", action="store_true")

    sb_cmd = sub.add_parser(
        "support-bundle",
        help="Zip redacted logs + diagnostics (no secrets) for a support call.",
    )
    sb_cmd.add_argument("--out", required=True, help="Destination .zip path.")
    sb_cmd.add_argument("--logs-dir", default=None, help="Default: <data dir>/logs.")

    sub.add_parser(
        "health",
        help="Print the operational health report (database, backup, disk, queues).",
    )

    args = parser.parse_args(argv)

    # One device-wide maintenance lock around every maintenance command —
    # a scheduled backup can never collide with a restore/migrate/seed (ق13).
    # Non-maintenance commands (bootstrap-*, skeleton-*) run without it.
    maintenance_commands = {
        "device-init",
        "backup",
        "migrate",
        "catalog-seed",
        "inventory",
        "alerts-evaluate",
        "compliance-drain",
        "notifications-drain-email",
    }
    try:
        if args.command in maintenance_commands:
            with maintenance_lock():
                return _dispatch(args)
        return _dispatch(args)
    except MaintenanceBusyError as exc:
        print(f"busy: {exc}", file=sys.stderr)
        return MAINTENANCE_BUSY_EXIT
    except Exception as exc:
        # CLI commands are launched by Electron during startup. Never leak a
        # Python traceback into a Windows error dialog; keep the safe failure
        # visible to the orchestrator and log a recovery-oriented message.
        from pharmaos_api.config import ConfigError
        from pharmaos_api.security.keystore import KeystoreUnavailableError

        if args.command == "device-init":
            logger.exception("device-init failed")
            print(f"device-init failed: {exc}", file=sys.stderr)
            return 3
        if isinstance(exc, (ConfigError, KeystoreUnavailableError)):
            print(f"device initialization unavailable: {exc}", file=sys.stderr)
            return 3
        raise


def _dispatch(args: argparse.Namespace) -> int:  # noqa: C901 (flat CLI dispatch)
    if args.command == "bootstrap-admin":
        password = os.environ.get("PHARMAOS_ADMIN_PASSWORD") or getpass.getpass(
            "super_admin password: "
        )
        return asyncio.run(_bootstrap_admin(args.username, args.full_name, password))
    if args.command == "backup":
        if args.backup_command == "create":
            from pharmaos_api.services.backup_service import default_backup_dir

            backup_dir = Path(args.backup_dir) if args.backup_dir else default_backup_dir()
            return _backup_create(backup_dir, cloud=not args.no_cloud)
        if args.backup_command == "restore-drill":
            return _backup_restore_drill(Path(args.file), args.drill_database_url)
        if args.backup_command == "export-key":
            return _backup_export_key()
        if args.backup_command == "import-key":
            return _backup_import_key(use_stdin=args.stdin)
        if args.backup_command == "import-keys":
            return _backup_import_keys(Path(args.file))
        if args.backup_command == "restore":
            from pharmaos_api.config import default_data_dir

            pgdata = Path(args.pgdata) if args.pgdata else default_data_dir() / "pgdata"
            return _backup_restore(Path(args.file), pgdata, args.live_port, args.staging_port)
    if args.command == "device-reset":
        if not args.yes:
            print("refusing: pass --yes (this deletes the device secrets).", file=sys.stderr)
            return 2
        return _device_reset()
    if args.command == "device-health":
        return _device_health()
    if args.command == "setup-status":
        return _setup_status_cmd()
    if args.command == "setup-complete":
        return _setup_complete()
    if args.command == "postgres-settings":
        return _postgres_settings(args.assert_expected)
    if args.command == "device-init":
        return _device_init(args.pgdata)
    if args.command == "pki":
        if args.pki_command == "till-caddyfile":
            return asyncio.run(_till_caddyfile(args))
        return _pki(args)
    if args.command == "bootstrap-branch":
        return asyncio.run(_bootstrap_branch(args.name))
    if args.command == "ddi-review-status":
        return asyncio.run(_ddi_review_status())
    if args.command == "ddi-attest-review":
        attest_password = os.environ.get("PHARMAOS_ATTEST_PASSWORD") or getpass.getpass(
            "your password: "
        )
        return asyncio.run(
            _ddi_attest_review(args.username, attest_password, args.dataset_version, args.evidence)
        )
    if args.command == "skeleton-demo-data":
        return asyncio.run(_skeleton_demo_data())
    if args.command == "inventory":
        cmd = {"rebuild-cache": "rebuild", "expiry-sweep": "expiry-sweep"}.get(
            args.inventory_command, "check"
        )
        return asyncio.run(_inventory_maintenance(cmd))
    if args.command == "catalog-cold-chain-review":
        rows = asyncio.run(_catalog_cold_chain_review(args.csv))
        if args.csv:
            _write_cold_chain_csv(args.csv, rows)
        return 0
    if args.command == "alerts-evaluate":
        return asyncio.run(_alerts_evaluate())
    if args.command == "notifications-drain-email":
        return asyncio.run(_notifications_drain_email())
    if args.command == "compliance-drain":
        return asyncio.run(_compliance_drain())
    if args.command == "migrate":
        return _migrate(
            args.database_url,
            args.migrations_dir,
            args.seeds_dir,
            preflight_only=bool(args.preflight_only),
        )
    if args.command == "support-bundle":
        return _support_bundle(Path(args.out), Path(args.logs_dir) if args.logs_dir else None)
    if args.command == "health":
        return asyncio.run(_health_report())
    if args.command == "catalog-workbook":
        return asyncio.run(
            _catalog_workbook(
                args.file,
                dry_run=args.dry_run,
                limit=args.limit,
                offset=args.offset,
                report_path=args.report,
                purge_demo=args.purge_demo,
            )
        )
    if args.command == "catalog-seed":
        return asyncio.run(_catalog_seed(args.file, args.source, args.update_prices))
    if args.command == "skeleton-sale":
        return asyncio.run(_skeleton_sale(args.barcode, args.qty, args.print_host, args.out_file))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
