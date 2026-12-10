"""Encrypted database backup, safe cluster-level restore, one-way cloud copy.

Design (CLAUDE.md + installer decisions 9/10/11):
- pg_dump (custom format) + an EMERGENCY COPY of the keystore keys (JWT pair,
  field-encryption key, and the DB password) are bundled into a tar archive,
  encrypted as ONE AES-256-GCM blob with the INDEPENDENT backup key. Without
  the key copy a lost device would make restore impossible; with the DB
  password included, cross-device recovery is self-contained (DPAPI keys are
  not portable — the backup envelope is the transport).
- One-way cloud copy: upload-only to a Supabase Storage bucket
  (BACKUP_CLOUD_BUCKET) using SUPABASE_URL + SUPABASE_ANON_KEY with an
  insert-only storage policy. The device never holds the service-role key and
  never gains read/delete on the bucket — device theft cannot reach history.
- Restore drill: decrypt -> pg_restore into a scratch database -> sanity
  checks. "A backup that was never restored is not a backup."
- Device restore is CLUSTER-LEVEL and fail-safe (restore_to_cluster): a
  staging cluster is built and verified FIRST — the live cluster is only
  swapped in after verification passes, with pgdata.previous as the rollback
  point. A failure at any step leaves the running device untouched.

The backup key itself must be exported ONCE by the owner (CLI: backup
export-key) and kept offline — it is the recovery root. Restoring on a fresh
device requires `backup import-key` FIRST (never as a command-line argument);
restore never silently generates a key (decision 10).
"""

import asyncio
import datetime as dt
import hashlib
import io
import json
import logging
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import quote, urlparse

import asyncpg
import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from pharmaos_api import __version__, pg_bin
from pharmaos_api.security import keystore
from pharmaos_api.utils_async import run_coro_sync

logger = logging.getLogger(__name__)

_NONCE_SIZE = 12
_BACKUP_CONTEXT = b"pharmaos.backup.v1"
BACKUP_SUFFIX = ".pharmaos-backup"
CHECKSUM_SUFFIX = ".sha256"
STATUS_FILENAME = "backup_status.json"
BACKUP_FORMAT = "pharmaos.backup.v1"
# Newest schema this runtime understands (keep in lockstep with migrations —
# a backup from a NEWER device must be rejected, not half-restored).
SUPPORTED_SCHEMA_VERSION = "20261210001700"
# PG 17 per docs/versions.md — pg_restore/dump are major-locked.
EXPECTED_PG_MAJOR = 17
LIVE_PORT = 5433
STAGING_PORT = 55433
_READY_TIMEOUT_SECONDS = 30


class BackupError(RuntimeError):
    """Backup/restore failed (decryption, members, verification)."""


class BackupKeyMissingError(BackupError):
    """No backup key in the keystore — `backup import-key` has not run."""


class BackupKeyMismatchError(BackupError):
    """The stored backup key does not decrypt this backup."""


class BackupIncompatibleError(BackupError):
    """The backup is not compatible with this runtime (format/PG major/schema)."""


def _database_url() -> str:
    from pharmaos_api.config import get_settings

    return get_settings().resolved_database_url


def default_backup_dir() -> Path:
    """Device: <data dir>/backups. Dev/CI: BACKUP_PATH or ./backups."""
    from pharmaos_api.config import default_data_dir, is_production_process

    if is_production_process():
        return default_data_dir() / "backups"
    env = os.environ.get("BACKUP_PATH")
    return Path(env) if env else Path("./backups")


def _run(
    cmd: list[str], *, input: bytes | None = None, timeout: int = 600
) -> subprocess.CompletedProcess[bytes]:
    """Run a postgres client tool; raise with its stderr on failure."""
    result = subprocess.run(  # noqa: S603
        cmd, capture_output=True, check=False, input=input, timeout=timeout
    )
    if result.returncode != 0:
        stderr_head = result.stderr.decode(errors="replace")[:500]
        raise BackupError(f"{cmd[0]} failed (rc={result.returncode}): {stderr_head}")
    return result


def _keys_bundle() -> bytes:
    """Emergency key copy: JWT pair + field key + DB password + clock key.

    The clock HMAC key joins the envelope (P4 §M2) so a cross-device restore
    heals instead of ending in key_lost. Absent only on devices that never
    activated/rotated one yet (null tolerated on read for old backups).
    """
    private_pem, public_pem = keystore.ensure_jwt_keypair()
    field_key = keystore.ensure_encryption_key()
    clock_key = keystore.get_clock_hmac_key()
    return json.dumps(
        {
            "jwt_private_key_pem": private_pem,
            "jwt_public_key_pem": public_pem,
            "encryption_key_hex": field_key.hex(),
            "db_password": keystore.get_db_password(),
            "clock_hmac_key_hex": clock_key.hex() if clock_key is not None else None,
        }
    ).encode("utf-8")


def _server_facts(url: str) -> dict[str, object]:
    """{postgres_major, schema_version} of the server behind `url` (best
    effort — None when unreachable/pre-migration; the compatibility gate
    treats unknown as unverifiable)."""

    async def _q() -> dict[str, object]:
        facts: dict[str, object] = {"postgres_major": None, "schema_version": None}
        try:
            conn = await asyncpg.connect(url, timeout=10)
        except Exception:
            return facts
        try:
            num = await conn.fetchval("SELECT current_setting('server_version_num')::int")
            if num is not None:
                facts["postgres_major"] = int(num) // 10000
            try:
                version = await conn.fetchval("SELECT MAX(version) FROM _pharmaos_migrations")
                if version is not None:
                    # versions are stored as full file stems
                    # (YYYYMMDDHHMMSS_description) — compare on the numeric
                    # stamp prefix only.
                    facts["schema_version"] = str(version).split("_", 1)[0]
            except Exception:  # table missing on a pre-migration cluster
                logger.debug("no _pharmaos_migrations on the backed-up cluster")
        finally:
            await conn.close()
        return facts

    return run_coro_sync(_q())


def create_backup(backup_dir: Path, *, database_url: str | None = None) -> Path:
    """Produce an encrypted backup file and return its path."""
    url = database_url or _database_url()
    backup_dir.mkdir(parents=True, exist_ok=True)

    dump = _run([str(pg_bin.resolve("pg_dump")), "--format=custom", "--dbname", url]).stdout

    facts = _server_facts(url)
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tar:

        def _add(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = int(dt.datetime.now(dt.UTC).timestamp())
            tar.addfile(info, io.BytesIO(data))

        _add("db.dump", dump)
        _add("keys.json", _keys_bundle())
        _add(
            "meta.json",
            json.dumps(
                {
                    "created_at": dt.datetime.now(dt.UTC).isoformat(),
                    "format": BACKUP_FORMAT,
                    "app_version": __version__,
                    "schema_version": facts["schema_version"],
                    "postgres_major": facts["postgres_major"],
                }
            ).encode("utf-8"),
        )

    nonce = os.urandom(_NONCE_SIZE)
    blob = nonce + AESGCM(keystore.ensure_backup_key()).encrypt(
        nonce, tar_buf.getvalue(), _BACKUP_CONTEXT
    )

    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = backup_dir / f"pharmaos_{stamp}{BACKUP_SUFFIX}"
    # Two backups inside the same second (a retry after a failed upload, a
    # manual backup right after the scheduled one) would otherwise share a name
    # and silently REPLACE the first file — losing a restore point while the job
    # still reports success. Suffix instead of overwrite.
    if out_path.exists():
        out_path = backup_dir / f"pharmaos_{stamp}-{uuid.uuid4().hex[:6]}{BACKUP_SUFFIX}"
    temporary = out_path.with_name(f".{out_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_bytes(blob)
        os.chmod(temporary, 0o600)
        os.replace(temporary, out_path)
        write_checksum(out_path)
    finally:
        temporary.unlink(missing_ok=True)
    logger.info("Backup created: %s (%d bytes)", out_path, len(blob))
    return out_path


def _write_backup_status(backup_dir: Path, payload: dict[str, object]) -> None:
    """Atomically record the latest backup job outcome without secrets."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / STATUS_FILENAME
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def record_backup_success(
    backup_dir: Path,
    backup_file: Path,
    *,
    secondary_file: Path | None = None,
    secondary_verified: bool | None = None,
) -> None:
    """Record a successful primary backup for operators and diagnostics.

    The second destination is part of the record (Wave 1 §2): a job whose
    USB/external-disk copy failed is not a success, and the health screen must
    be able to say which of the two destinations holds the newest file.
    """
    try:
        _write_backup_status(
            backup_dir,
            {
                "status": "success",
                "completed_at": dt.datetime.now(dt.UTC).isoformat(),
                "backup_file": backup_file.name,
                "secondary_file": secondary_file.name if secondary_file else None,
                "secondary_verified": secondary_verified,
                "error": None,
            },
        )
    except OSError:
        logger.exception("Could not write backup success status in %s", backup_dir)


def record_backup_failure(backup_dir: Path, error: BaseException) -> None:
    """Record a failed scheduled/manual backup without exposing secrets."""
    try:
        _write_backup_status(
            backup_dir,
            {
                "status": "failure",
                "completed_at": dt.datetime.now(dt.UTC).isoformat(),
                "backup_file": None,
                "error": str(error)[:500],
            },
        )
    except OSError:
        logger.exception("Could not write backup failure status in %s", backup_dir)


def create_backup_job(backup_dir: Path, *, cloud: bool) -> dict[str, object]:
    """Run one complete manual/scheduled backup job.

    The caller owns the device-wide maintenance lock. Keeping the lock at the
    caller lets the CLI and HTTP route share exactly the same job without
    acquiring the non-recursive lock twice.
    """

    from pharmaos_api.config import get_settings

    try:
        backup_file = create_backup(backup_dir)
        if not verify_checksum(backup_file):
            raise BackupError("backup checksum verification failed")

        settings = get_settings()
        secondary_file: Path | None = None
        secondary_verified: bool | None = None
        if settings.backup_secondary_path:
            # A second destination only counts once its copy has been read
            # back and hashed: a USB stick that fills up mid-copy leaves a
            # plausible-looking file, and only the hash catches that.
            secondary_file = copy_to_secondary(backup_file, settings.backup_secondary_path)
            secondary_verified = verify_checksum(secondary_file)
            if not secondary_verified:
                raise BackupError(
                    "secondary backup copy failed checksum verification " f"({secondary_file})"
                )
        uploaded = upload_to_cloud(backup_file) if cloud else False
        deleted = prune_old_backups(backup_dir, keep=settings.backup_keep_count)
        pruned_secondary: list[Path] = []
        if settings.backup_secondary_path:
            pruned_secondary = prune_old_backups(
                settings.backup_secondary_path.expanduser(), keep=settings.backup_keep_count
            )
        record_backup_success(
            backup_dir,
            backup_file,
            secondary_file=secondary_file,
            secondary_verified=secondary_verified,
        )
        return {
            "file_name": backup_file.name,
            "size_bytes": backup_file.stat().st_size,
            "sha256": hashlib.sha256(backup_file.read_bytes()).hexdigest(),
            "secondary_file_name": secondary_file.name if secondary_file else None,
            "secondary_verified": secondary_verified,
            "cloud_uploaded": uploaded,
            "pruned_count": len(deleted),
            "secondary_pruned_count": len(pruned_secondary),
        }
    except Exception as exc:
        record_backup_failure(backup_dir, exc)
        raise


def pre_migration_backup_hook(
    *, hold_maintenance_lock: bool
) -> Callable[[list[str]], Awaitable[None]]:
    """Build the ``before_pending`` hook for the migration runner (R-05).

    Takes a full encrypted, checksum-verified backup before an upgrade touches
    the schema. ``hold_maintenance_lock`` is True when the caller does NOT
    already own the device-wide lock (API boot); the CLI ``migrate`` command
    holds it itself, and the lock is not re-entrant.
    """

    def _job(pending: list[str]) -> None:
        from pharmaos_api.config import get_settings

        if not get_settings().pre_migration_backup:
            logger.warning(
                "pre-migration backup DISABLED by configuration; applying %d migration(s) "
                "without a safety backup",
                len(pending),
            )
            return
        logger.info("taking pre-migration backup before applying %d migration(s)", len(pending))
        backup_dir = default_backup_dir()
        from pharmaos_api.services import upgrade_gate

        try:
            if hold_maintenance_lock:
                from pharmaos_api.maintenance import maintenance_lock

                with maintenance_lock():
                    result = create_backup_job(backup_dir, cloud=False)
            else:
                result = create_backup_job(backup_dir, cloud=False)
        except Exception as exc:
            # Record it for readiness before the runner wraps it in MigrationError
            # and the boot path deliberately carries on with the old schema: this
            # is the only place the reason survives for the installer to read.
            upgrade_gate.record_backup_failure(str(exc))
            raise
        logger.info("pre-migration backup ready: %s", result["file_name"])

    async def _hook(pending: list[str]) -> None:
        # create_backup shells out to pg_dump and blocks: keep the loop free.
        await asyncio.to_thread(_job, pending)

    return _hook


def write_checksum(backup_file: Path) -> Path:
    """SHA-256 sidecar next to the backup: integrity can be checked WITHOUT
    the backup key (corruption vs tampering; tampering is caught by GCM at
    decrypt anyway, but a silent bit-rot shows up here immediately)."""
    digest = hashlib.sha256(backup_file.read_bytes()).hexdigest()
    sidecar = backup_file.with_name(backup_file.name + CHECKSUM_SUFFIX)
    sidecar.write_text(f"{digest}  {backup_file.name}\n", encoding="ascii")
    return sidecar


def verify_checksum(backup_file: Path) -> bool:
    """True when the sidecar exists and the file still hashes to it."""
    sidecar = backup_file.with_name(backup_file.name + CHECKSUM_SUFFIX)
    if not sidecar.is_file():
        return False
    expected = sidecar.read_text(encoding="ascii").split()[0].strip().lower()
    return hashlib.sha256(backup_file.read_bytes()).hexdigest() == expected


def prune_old_backups(backup_dir: Path, *, keep: int) -> list[Path]:
    """Retention (release-prep phase 2): keep the newest `keep` backups,
    delete older ones with their checksum sidecars. Returns what was deleted.
    Refuses to run with keep < 1 — a config mistake must not wipe history."""
    if keep < 1:
        raise ValueError("backup retention must keep at least one backup")
    backups = sorted(
        (p for p in backup_dir.glob(f"*{BACKUP_SUFFIX}") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
    )
    victims = backups[:-keep] if len(backups) > keep else []
    for victim in victims:
        victim.with_name(victim.name + CHECKSUM_SUFFIX).unlink(missing_ok=True)
        victim.unlink()
    return victims


def copy_to_secondary(backup_file: Path, secondary_dir: Path) -> Path:
    """Atomically copy a completed backup to a second local destination.

    The destination is copied only after encryption has completed. A temporary
    file plus ``os.replace`` prevents a scheduled job or a power loss from
    leaving a plausible-looking partial backup at the second destination.
    """
    source = backup_file.resolve()
    destination_dir = secondary_dir.expanduser().resolve()
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / source.name
    if destination == source:
        raise BackupError("secondary backup path must differ from the primary path")
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
        os.chmod(destination, 0o600)
        write_checksum(destination)
    finally:
        temporary.unlink(missing_ok=True)
    logger.info("Backup copied to secondary destination: %s", destination)
    return destination


def decrypt_backup(backup_file: Path) -> dict[str, bytes]:
    """Decrypt a backup file and return its members {name: bytes}.

    NEVER generates a key (decision 10): a missing key is a loud error, and a
    wrong key explains the import-key path instead of failing cryptically."""
    key = keystore.get_backup_key()
    if key is None:
        raise BackupKeyMissingError(
            "no backup key in the keystore — import the offline recovery key "
            "first: pharmaos-api backup import-key"
        )
    blob = backup_file.read_bytes()
    nonce, ciphertext = blob[:_NONCE_SIZE], blob[_NONCE_SIZE:]
    try:
        tar_bytes = AESGCM(key).decrypt(nonce, ciphertext, _BACKUP_CONTEXT)
    except InvalidTag as exc:
        hint = (
            " The stored key was auto-generated on THIS device — if the backup "
            "came from another device, import ITS offline key first."
            if not keystore.backup_key_imported()
            else ""
        )
        raise BackupKeyMismatchError(
            "backup decryption failed — the stored backup key does not match this backup." + hint
        ) from exc
    members: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r") as tar:
        for member in tar.getmembers():
            extracted = tar.extractfile(member)
            if extracted is not None:
                members[member.name] = extracted.read()
    return members


def import_backup_key(key_hex: str) -> None:
    """Store the owner's offline recovery key (decision 10). The key is never
    accepted as a command-line argument — hidden prompt or stdin only."""
    cleaned = key_hex.strip().lower()
    if len(cleaned) != 64 or any(c not in "0123456789abcdef" for c in cleaned):
        raise ValueError("the backup key must be exactly 32 bytes (64 hex characters)")
    keystore.set_secret(keystore.BACKUP_KEY_NAME, cleaned)
    keystore.mark_backup_key_imported()
    logger.info("Offline backup key imported (marked as owner-provided).")


def _parse_meta(members: dict[str, bytes]) -> dict[str, object]:
    if "meta.json" not in members:
        raise BackupError("backup is missing meta.json")
    try:
        meta = json.loads(members["meta.json"])
    except json.JSONDecodeError as exc:
        raise BackupError("meta.json is not valid JSON — backup is corrupt") from exc
    if meta.get("format") != BACKUP_FORMAT:
        raise BackupIncompatibleError(
            f"unsupported backup format {meta.get('format')!r} — expected {BACKUP_FORMAT!r}"
        )
    return meta  # type: ignore[no-any-return]


def _check_compatibility(meta: dict[str, object], *, our_pg_major: int) -> None:
    """Reject, before touching the live cluster, anything this runtime cannot
    faithfully restore (decision 9): unknown PG major, or a schema NEWER than
    the one this runtime ships."""
    backup_major = meta.get("postgres_major")
    if backup_major is not None:
        try:
            major = int(str(backup_major).strip())
        except (TypeError, ValueError):
            # Unreadable is not "probably fine": the gate must refuse before the
            # cluster is touched, with its own error rather than a raw ValueError.
            raise BackupIncompatibleError(
                f"backup metadata carries an unreadable PostgreSQL major "
                f"({backup_major!r}) — refusing to restore"
            ) from None
        if major != our_pg_major:
            raise BackupIncompatibleError(
                f"backup was taken on PostgreSQL {backup_major}; this runtime ships "
                f"PostgreSQL {our_pg_major} — restore on matching binaries instead"
            )
    schema = str(meta.get("schema_version") or "").split("_", 1)[0]
    if not schema:
        # No version at all is not "probably fine": a backup of unknown vintage
        # must be refused before the cluster is touched, exactly like garbage.
        raise BackupIncompatibleError(
            "backup metadata carries no schema version — refusing to restore"
        )
    if not any(ch.isdigit() for ch in schema):
        # A version string with no digits parses as 0, which is never "newer" and
        # would let a backup of unknown vintage through. Refuse instead.
        raise BackupIncompatibleError(
            f"backup schema version {schema!r} is unreadable — refusing to restore"
        )
    # Compare as numbers, not strings: a string compare only holds while both
    # versions are the same width, so a 15-digit version would sort BELOW a
    # 14-digit one and a newer backup would slip past this gate.
    if schema and _schema_number(schema) > _schema_number(SUPPORTED_SCHEMA_VERSION):
        raise BackupIncompatibleError(
            f"backup schema {schema} is NEWER than this runtime supports "
            f"({SUPPORTED_SCHEMA_VERSION}) — upgrade PharmaOS first"
        )


def _schema_number(version: str) -> int:
    """The numeric value of a schema version, ignoring any suffix or punctuation."""
    digits = "".join(ch for ch in version if ch.isdigit())
    return int(digits) if digits else 0


def parse_keys_bundle(
    members: dict[str, bytes], *, require_db_password: bool = True
) -> dict[str, object]:
    """Public read of the bundled keys (restore + `backup import-keys`).

    Thin public alias over the internal parser — same fail-closed errors,
    no private-module reaching from the CLI layer.
    """
    return _parse_keys(members, require_db_password=require_db_password)


def _parse_keys(
    members: dict[str, bytes], *, require_db_password: bool = True
) -> dict[str, object]:
    if "keys.json" not in members:
        raise BackupError("backup is missing keys.json — restore would be impossible")
    try:
        keys = json.loads(members["keys.json"])
    except json.JSONDecodeError as exc:
        raise BackupError("keys.json is not valid JSON — backup is corrupt") from exc
    if not keys.get("db_password"):
        if not require_db_password:
            return keys  # type: ignore[no-any-return]  # drill: creds come from its URL
        # Cross-device restore requires the bundled password; same-device may
        # still fall back to the live keystore (older backup, same DPAPI store).
        fallback = keystore.get_db_password()
        if not fallback:
            raise BackupIncompatibleError(
                "backup predates the DB-password bundle and this keystore has no "
                "DB_PASSWORD — re-take the backup on the source device first"
            )
        keys["db_password"] = fallback
    return keys  # type: ignore[no-any-return]


# --------------------------------------------------------------------------
# Cluster-level safe restore (decision 11)
# --------------------------------------------------------------------------

_STAGING_PREFIX = ".restore-staging-"
_INPLACE_PREVIOUS_NAME = ".pgdata.previous"
_PREPARING_MARKER_NAME = ".restore-preparing"
# The post-restore mobile review marker (plan §5.4). It lives in pgdata, is
# written before the swap and cleared by the API boot path once the review ran.
_RESTORE_REVIEW_MARKER_NAME = ".restore-review-pending"
_PROMOTING_MARKER_NAME = ".restore-promoting"
_OBSOLETE_PREFIX = ".restore-obsolete-"

_LIVE_SECRETS = (
    keystore.JWT_PRIVATE_KEY_NAME,
    keystore.JWT_PUBLIC_KEY_NAME,
    keystore.ENCRYPTION_KEY_NAME,
    keystore.DB_PASSWORD_NAME,
    keystore.CLOCK_HMAC_KEY_NAME,
)


def _dsn(user: str, password: str, port: int, db_name: str) -> str:
    return f"postgresql://{user}:{quote(password, safe='')}@127.0.0.1:{port}/{db_name}"


def _conf_file(cluster_dir: Path) -> Path:
    return cluster_dir / "postgresql.conf"


def _pin_cluster_config(cluster_dir: Path, *, port: int) -> None:
    """Pin the runtime contract on a freshly initdb'd cluster.

    These durability settings are intentionally explicit rather than relying on
    PostgreSQL defaults; the installer smoke gate asserts the same contract.
    """
    with _conf_file(cluster_dir).open("a", encoding="utf-8") as fh:
        fh.write(
            "\n"
            "listen_addresses = '127.0.0.1'\n"
            f"port = {port}\n"
            "wal_level = 'replica'\n"
            "synchronous_commit = 'on'\n"
            "fsync = 'on'\n"
            "full_page_writes = 'on'\n"
        )
        if os.name != "nt":
            fh.write("unix_socket_directories = '/tmp'\n")


def _set_conf_port(cluster_dir: Path, *, port: int) -> None:
    """Rewrite the pinned port (staging -> live promotion keeps the contract)."""
    conf = _conf_file(cluster_dir)
    lines = conf.read_text(encoding="utf-8").splitlines(keepends=True)
    conf.write_text(
        "".join(f"port = {port}\n" if line.startswith("port = ") else line for line in lines),
        encoding="utf-8",
    )


def _secure_delete(path: Path) -> None:
    """Best-effort overwrite+delete for transient secret files (NTFS journaling
    makes true secure deletion impossible; this raises the bar)."""
    try:
        size = path.stat().st_size
        with path.open("r+b") as fh:
            fh.write(os.urandom(size))
            fh.flush()
            os.fsync(fh.fileno())
        path.unlink()
    except OSError:
        path.unlink(missing_ok=True)


def _pg_ctl(pgdata: Path, *args: str) -> None:
    _run([str(pg_bin.resolve("pg_ctl")), "-D", str(pgdata), *args])


def _pg_ctl_start(pgdata: Path, logfile: Path) -> None:
    """pg_ctl start WITHOUT captured pipes.

    pg_ctl detaches postgres.exe; if we capture stdout/stderr, the detached
    server inherits those pipe handles and keeps them open forever —
    subprocess.communicate() then hangs even after pg_ctl exits (Windows
    handle inheritance). The -l logfile is the diagnostic channel instead."""
    result = subprocess.run(  # noqa: S603
        [
            str(pg_bin.resolve("pg_ctl")),
            "-D",
            str(pgdata),
            "start",
            "-l",
            str(logfile),
        ],
        check=False,
        timeout=120,
    )
    if result.returncode != 0:
        # PostgreSQL 17's Windows pg_ctl can fail to create its restricted
        # token in some packaged/user-session environments (Win32 error 87),
        # even though postgres.exe can start the already-initialized cluster.
        # Keep pg_ctl as the primary path, but provide a bounded fallback so
        # backup restore is usable on the actual Windows device. Shutdown is
        # still performed through pg_ctl, using the normal postmaster.pid.
        if os.name == "nt":
            postgres = pg_bin.resolve("postgres")
            creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            with logfile.open("ab") as log_handle:
                process = subprocess.Popen(  # noqa: S603
                    [str(postgres), "-D", str(pgdata)],
                    stdin=subprocess.DEVNULL,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    close_fds=True,
                    creationflags=creationflags,
                )
            time.sleep(0.25)
            if process.poll() is None:
                logger.warning(
                    "pg_ctl start failed (rc=%s); started postgres.exe directly for cluster %s",
                    result.returncode,
                    pgdata,
                )
                return
        details = ""
        if logfile.is_file():
            try:
                log_text = logfile.read_text(encoding="utf-8", errors="replace").strip()
                if log_text:
                    details = f":\n{log_text}"
            except Exception:  # noqa: BLE001
                logger.debug("could not read pg_ctl logfile %s", logfile, exc_info=True)
        raise BackupError(f"pg_ctl start failed (rc={result.returncode}) — see {logfile}{details}")


def _wait_ready(port: int, *, timeout: int = _READY_TIMEOUT_SECONDS) -> None:
    pg_isready = pg_bin.resolve("pg_isready")
    for _ in range(timeout * 2):
        result = subprocess.run(  # noqa: S603
            [str(pg_isready), "-h", "127.0.0.1", "-p", str(port)],
            capture_output=True,
            check=False,
            timeout=10,
        )
        if result.returncode == 0:
            return
        time.sleep(0.5)
    raise BackupError(f"PostgreSQL on port {port} did not become ready in {timeout}s")


def _stop_cluster(pgdata: Path, *, tolerate_not_running: bool) -> None:
    if tolerate_not_running and not (pgdata / "PG_VERSION").is_file():
        # Destroyed/empty dir (disaster restore) or never-provisioned path -
        # pg_ctl would only say "not a database cluster directory".
        logger.info("no cluster at %s - nothing to stop", pgdata)
        return
    try:
        _pg_ctl(pgdata, "stop", "-m", "fast")
    except BackupError as exc:
        msg = str(exc)
        stale = (
            "No such process" in msg  # force-killed server left a stale pidfile
            or "not running" in msg
            or "does not exist" in msg
        )
        if tolerate_not_running and stale:
            (pgdata / "postmaster.pid").unlink(missing_ok=True)
            logger.info("cluster at %s was not running (stale pidfile removed)", pgdata)
            return
        raise


def _init_staging(
    staging_dir: Path, *, db_user: str, db_password: str, port: int = STAGING_PORT
) -> None:
    """initdb with the runtime contract (decision 12): SCRAM auth, builtin
    C.UTF-8 (deterministic Arabic collation, no OS locale dependency),
    UTF-8, superuser = the app role with the RESTORED password."""
    initdb = pg_bin.resolve("initdb")
    # The device data root is intentionally read-only for the daily user;
    # only pgdata/logs/backups are writable. Keep the transient initdb secret
    # in a private per-user temp directory instead of relaxing the root ACL.
    pw_dir = Path(tempfile.mkdtemp(prefix="pharmaos-pg-"))
    pwfile = pw_dir / f".pg-pwfile-{uuid.uuid4().hex[:8]}"
    try:
        pwfile.write_text(db_password + "\n", encoding="utf-8")
        _run(
            [
                str(initdb),
                "-D",
                str(staging_dir),
                "-U",
                db_user,
                "-A",
                "scram-sha-256",
                "--pwfile",
                str(pwfile),
                "--encoding=UTF8",
                "--locale-provider=builtin",
                "--builtin-locale=C.UTF-8",
            ]
        )
    finally:
        _secure_delete(pwfile)
        try:
            pw_dir.rmdir()
        except OSError:
            logger.warning("could not remove temporary initdb secret directory %s", pw_dir)
    _pin_cluster_config(staging_dir, port=port)


async def _verify_staging_async(
    *,
    port: int,
    db_user: str,
    db_password: str,
    db_name: str,
    encryption_key: bytes | None = None,
) -> dict[str, object]:
    dsn = _dsn(db_user, db_password, port, db_name)
    conn = await asyncpg.connect(dsn)
    try:
        missing = [
            table
            for table in ("users", "permissions", "installation_state")
            if await conn.fetchval("SELECT to_regclass($1) IS NULL", f"public.{table}")
        ]
        if missing:
            raise BackupError(f"restored schema is missing core tables: {', '.join(missing)}")
        users = int(await conn.fetchval("SELECT COUNT(*) FROM users") or 0)
        permissions = int(await conn.fetchval("SELECT COUNT(*) FROM permissions") or 0)
        # Encrypted-field spot check (decision 11): a real ciphertext must
        # decrypt with the RESTORED field key + the exact column context.
        encrypted_checked = False
        row = await conn.fetchrow(
            "SELECT national_id_encrypted FROM customers "
            "WHERE national_id_encrypted IS NOT NULL LIMIT 1"
        )
        decrypted_sample: str | None = None
        if row is not None:
            from pharmaos_api.security.crypto import decrypt_field
            from pharmaos_api.services.customer_service import NATIONAL_ID_CONTEXT

            plaintext = decrypt_field(
                bytes(row["national_id_encrypted"]),
                context=NATIONAL_ID_CONTEXT,
                key=encryption_key,
            )
            decrypted_sample = plaintext[:3] + "…"  # never log full PII
            encrypted_checked = True
    finally:
        await conn.close()
    return {
        "users": users,
        "permissions": permissions,
        "encrypted_field_verified": encrypted_checked,
        "encrypted_sample": decrypted_sample,
    }


def _verify_staging(
    *,
    port: int,
    db_user: str,
    db_password: str,
    db_name: str,
    encryption_key: bytes | None = None,
) -> dict[str, object]:
    return run_coro_sync(
        _verify_staging_async(
            port=port,
            db_user=db_user,
            db_password=db_password,
            db_name=db_name,
            encryption_key=encryption_key,
        )
    )


def _capture_live_secrets() -> dict[str, str | None]:
    return {name: keystore.get_secret(name) for name in _LIVE_SECRETS}


def _import_restored_secrets(keys: dict[str, object]) -> None:
    keystore.set_secret(keystore.JWT_PRIVATE_KEY_NAME, str(keys["jwt_private_key_pem"]))
    keystore.set_secret(keystore.JWT_PUBLIC_KEY_NAME, str(keys["jwt_public_key_pem"]))
    keystore.set_secret(keystore.ENCRYPTION_KEY_NAME, str(keys["encryption_key_hex"]).lower())
    keystore.set_db_password(str(keys["db_password"]))
    # P4 §M2: the clock key rides the same envelope — old backups predate it
    # (null/absent tolerated), newer ones restore it so the chain verifies.
    clock_hex = keys.get("clock_hmac_key_hex")
    if clock_hex:
        keystore.set_clock_hmac_key(bytes.fromhex(str(clock_hex).lower()))


def import_clock_key_only(keys: dict[str, object]) -> None:
    """`backup import-keys`: import ONLY the clock HMAC key from a backup.

    Refuses when a key already exists (never overwrite live state), touches
    no DB and no other secret — the documented cross-device heal path that
    complements (never replaces) a full `restore`.
    """
    if keystore.get_clock_hmac_key() is not None:
        raise BackupError(
            "a clock HMAC key already exists — refusing to overwrite "
            "(use a full restore or device-reset first)"
        )
    clock_hex = keys.get("clock_hmac_key_hex")
    if not clock_hex:
        raise BackupIncompatibleError(
            "backup predates the clock-key bundle (clock_hmac_key_hex missing) — "
            "re-take the backup on the source device first"
        )
    try:
        keystore.set_clock_hmac_key(bytes.fromhex(str(clock_hex).lower()))
    except ValueError as exc:
        raise BackupError("clock_hmac_key_hex is malformed — backup is corrupt") from exc


def _restore_live_secrets(saved: dict[str, str | None]) -> None:
    for name, value in saved.items():
        if value is None:
            keystore.delete_secret(name)
        else:
            keystore.set_secret(name, value)


def _is_dir_writable(path: Path) -> bool:
    if not path.is_dir():
        return False
    probe: Path | None = None
    try:
        fd, name = tempfile.mkstemp(prefix=".pharmaos-write-probe-", dir=path)
        os.close(fd)
        probe = Path(name)
        return True
    except OSError:
        return False
    finally:
        if probe is not None:
            probe.unlink(missing_ok=True)


def _resolve_restore_log_dir(pgdata_dir: Path) -> Path:
    """Choose a writable log directory without assuming pgdata's parent is writable.

    On Windows devices (installer decision 3), ProgramData\\PharmaOS is
    read-only (Users:RX) while logs/, backups/, and pgdata/ are writable.
    """
    from pharmaos_api.config import default_data_dir

    for candidate in (
        pgdata_dir.parent / "logs",
        pgdata_dir.parent,
        default_data_dir() / "logs",
    ):
        if _is_dir_writable(candidate):
            return candidate
    return Path(tempfile.gettempdir())


def _mark_restore_review_pending(pgdata_dir: Path) -> None:
    from pharmaos_api.services import restore_marker

    restore_marker.mark_pending(pgdata_dir)


def _clear_restore_review_marker(pgdata_dir: Path) -> None:
    from pharmaos_api.services import restore_marker

    restore_marker.clear(pgdata_dir)


def _is_internal_restore_entry(name: str) -> bool:
    return (
        name
        in {
            _INPLACE_PREVIOUS_NAME,
            _PREPARING_MARKER_NAME,
            _PROMOTING_MARKER_NAME,
            _RESTORE_REVIEW_MARKER_NAME,
        }
        or name.startswith(_STAGING_PREFIX)
        or name.startswith(_OBSOLETE_PREFIX)
    )


def _move_dir_contents(src: Path, dst: Path, *, skip_internal: bool = False) -> None:
    for entry in list(src.iterdir()):
        if skip_internal and _is_internal_restore_entry(entry.name):
            continue
        entry.rename(dst / entry.name)


def _clear_cluster_entries(pgdata_dir: Path) -> None:
    for entry in list(pgdata_dir.iterdir()):
        if _is_internal_restore_entry(entry.name):
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _cleanup_restore_work_dirs(pgdata_dir: Path) -> None:
    for entry in list(pgdata_dir.iterdir()):
        if entry.name.startswith((_STAGING_PREFIX, _OBSOLETE_PREFIX)):
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)


def _rollback_inplace_swap(pgdata_dir: Path, previous_dir: Path) -> None:
    """Restore pre-swap cluster entries from .pgdata.previous inside pgdata."""
    preparing_marker = pgdata_dir / _PREPARING_MARKER_NAME
    promoting_marker = pgdata_dir / _PROMOTING_MARKER_NAME
    if not preparing_marker.exists():
        # Step 2 (promoting) or Phase 3/4 may have left partial/new cluster entries.
        _clear_cluster_entries(pgdata_dir)
        preparing_marker.write_text("1", encoding="utf-8")
        promoting_marker.unlink(missing_ok=True)
    _move_dir_contents(previous_dir, pgdata_dir)
    previous_dir.rmdir()
    preparing_marker.unlink(missing_ok=True)


def recover_interrupted_swap(pgdata_dir: Path) -> bool:
    """Recover an interrupted cluster-swap restore without needing parent write access.

    Handles both legacy sibling ``pgdata.previous`` swaps and in-place
    ``.pgdata.previous`` swaps inside ``pgdata_dir``. Returns True when a
    recovery happened (called at restore start; M4 also calls it at boot).
    """
    previous_sibling = pgdata_dir.parent / "pgdata.previous"
    if not pgdata_dir.exists() and previous_sibling.exists():
        os.rename(previous_sibling, pgdata_dir)
        logger.warning("recovered interrupted restore swap: pgdata.previous -> pgdata")
        return True
    if not pgdata_dir.is_dir():
        return False

    _cleanup_restore_work_dirs(pgdata_dir)
    inplace_previous = pgdata_dir / _INPLACE_PREVIOUS_NAME
    if inplace_previous.is_dir():
        _stop_cluster(pgdata_dir, tolerate_not_running=True)
        _rollback_inplace_swap(pgdata_dir, inplace_previous)
        logger.warning("recovered interrupted in-place restore swap: .pgdata.previous -> pgdata")
        return True

    (pgdata_dir / _PREPARING_MARKER_NAME).unlink(missing_ok=True)
    (pgdata_dir / _PROMOTING_MARKER_NAME).unlink(missing_ok=True)
    return False


def restore_to_cluster(
    backup_file: Path,
    *,
    pgdata_dir: Path,
    live_port: int = LIVE_PORT,
    staging_port: int = STAGING_PORT,
    stop_api: Callable[[], None] | None = None,
    start_api: Callable[[], None] | None = None,
) -> dict[str, object]:
    """Safe cluster-level restore (decision 11).

    Order: decrypt + compatibility gates (live untouched) -> staging cluster
    initdb'd with the runtime contract -> pg_restore -> verify (schema,
    counts, real encrypted-field decrypt) -> ONLY THEN stop the live cluster,
    keep .pgdata.previous, swap contents inside pgdata_dir (so pgdata's parent
    can stay read-only on Windows), import the restored secrets, re-run
    migrate (seeds), restart. Any failure rolls the swap and the keystore back
    — the device ends exactly as it started.
    """
    from pharmaos_api.config import get_settings

    settings = get_settings()
    db_user, db_name = settings.db_user, settings.db_name
    pgdata_dir = pgdata_dir.resolve()
    recover_interrupted_swap(pgdata_dir)

    # --- Phase 1: read + gate (the live cluster is NOT touched) -------------
    members = decrypt_backup(backup_file)
    meta = _parse_meta(members)
    our_major = pg_bin.version_major(pg_bin.resolve("initdb"))
    if our_major is not None:
        _check_compatibility(meta, our_pg_major=our_major)
    else:  # pragma: no cover - --version parse failure on bundled binaries
        logger.warning("could not determine bundled PG major — skipping major gate")
    if "db.dump" not in members:
        raise BackupError("backup is missing db.dump")
    keys = _parse_keys(members)
    db_password = str(keys["db_password"])

    # --- Phase 2: build + verify staging (live still serving) ---------------
    # Stage and swap inside the writable pgdata directory (and write logs into
    # logs/) because ProgramData\PharmaOS stays read-only (Users:RX) by design.
    log_dir = _resolve_restore_log_dir(pgdata_dir)
    staging_logfile = log_dir / "pharmaos-pg-staging.log"
    live_logfile = log_dir / "pharmaos-pg.log"
    staging_dir = pgdata_dir / f"{_STAGING_PREFIX}{uuid.uuid4().hex[:8]}"
    previous_dir = pgdata_dir / _INPLACE_PREVIOUS_NAME
    preparing_marker = pgdata_dir / _PREPARING_MARKER_NAME
    promoting_marker = pgdata_dir / _PROMOTING_MARKER_NAME
    swapped = False
    try:
        staging_dir.mkdir(parents=True)
        _init_staging(
            staging_dir,
            db_user=db_user,
            db_password=db_password,
            port=staging_port,
        )
        _pg_ctl_start(staging_dir, staging_logfile)
        _wait_ready(staging_port)

        async def _create_db() -> None:
            conn = await asyncpg.connect(_dsn(db_user, db_password, staging_port, "postgres"))
            try:
                await conn.execute(f'CREATE DATABASE "{db_name}"')
            finally:
                await conn.close()

        run_coro_sync(_create_db())
        _run(
            [
                str(pg_bin.resolve("pg_restore")),
                "--no-owner",
                "--dbname",
                _dsn(db_user, db_password, staging_port, db_name),
            ],
            input=members["db.dump"],
        )
        verification = _verify_staging(
            port=staging_port,
            db_user=db_user,
            db_password=db_password,
            db_name=db_name,
            encryption_key=bytes.fromhex(str(keys["encryption_key_hex"])),
        )
        logger.info("staging verification passed: %s", verification)
        # The staging server MUST be down before its contents are moved —
        # a running server holds open handles (rename would fail on Windows)
        # and a copied-under-it data dir would corrupt the promotion.
        _stop_cluster(staging_dir, tolerate_not_running=True)

        # --- Phase 3: swap (the only moment the live cluster is down) -------
        # From here on the database may be older than the mobile device rows the
        # pharmacy approved, so the marker must survive any crash: the API boot
        # path parks every device before it serves a single request.
        _mark_restore_review_pending(pgdata_dir)
        if stop_api is not None:
            stop_api()
        _stop_cluster(pgdata_dir, tolerate_not_running=True)
        saved_secrets = _capture_live_secrets()
        previous_dir.mkdir()
        preparing_marker.write_text("1", encoding="utf-8")
        _move_dir_contents(pgdata_dir, previous_dir, skip_internal=True)
        _set_conf_port(staging_dir, port=live_port)
        promoting_marker.write_text("1", encoding="utf-8")
        preparing_marker.unlink(missing_ok=True)
        _move_dir_contents(staging_dir, pgdata_dir)
        promoting_marker.unlink(missing_ok=True)
        staging_dir.rmdir()
        if os.name != "nt":
            # A freshly recreated empty pgdata_dir (e.g. disaster restore) keeps
            # umask permissions like 0755; PostgreSQL requires 0700 or 0750.
            os.chmod(pgdata_dir, 0o700)
        swapped = True

        # --- Phase 4: restart + restored secrets + post-promotion verify ----
        try:
            _pg_ctl_start(pgdata_dir, live_logfile)
            _wait_ready(live_port)
            _import_restored_secrets(keys)
            from pharmaos_api.migrations_runner import run_migrations

            migrations = run_migrations(
                _dsn(db_user, db_password, live_port, db_name),
                seeds_dir=None,  # default seeds dir — same as the CLI
            )
            if start_api is not None:
                start_api()
        except Exception:
            # Roll the device back to the exact pre-restore state.
            logger.exception("post-promotion step failed — rolling the swap back")
            _stop_cluster(pgdata_dir, tolerate_not_running=True)
            _rollback_inplace_swap(pgdata_dir, previous_dir)
            if (pgdata_dir / "PG_VERSION").is_file():
                _pg_ctl_start(pgdata_dir, live_logfile)
                _wait_ready(live_port)
            _restore_live_secrets(saved_secrets)
            # The live data is back as it was, so no review is owed.
            _clear_restore_review_marker(pgdata_dir)
            if start_api is not None:
                start_api()
            raise
        obsolete_dir = pgdata_dir / f"{_OBSOLETE_PREFIX}{uuid.uuid4().hex[:8]}"
        os.rename(previous_dir, obsolete_dir)
        shutil.rmtree(obsolete_dir, ignore_errors=True)
        logger.info("restore promoted and verified — rollback point removed")
        return {"verification": verification, "migrations": migrations}
    finally:
        if not swapped and staging_dir.exists():
            _stop_cluster(staging_dir, tolerate_not_running=True)
            shutil.rmtree(staging_dir, ignore_errors=True)
        if not swapped:
            preparing_marker.unlink(missing_ok=True)
            promoting_marker.unlink(missing_ok=True)
            _clear_restore_review_marker(pgdata_dir)
            logger.info("restore aborted before promotion — live cluster untouched")


def restore_drill(backup_file: Path, *, drill_database_url: str) -> dict[str, int]:
    """Restore into a DISPOSABLE database and return table counts (sanity check).

    Never points at the live database — the caller supplies a scratch DB URL.
    """
    members = decrypt_backup(backup_file)
    if "db.dump" not in members or "keys.json" not in members:
        raise BackupError("backup is missing required members")

    _run(
        [
            str(pg_bin.resolve("pg_restore")),
            "--clean",
            "--if-exists",
            "--no-owner",
            "--dbname",
            drill_database_url,
        ],
        input=members["db.dump"],
    )

    # ONE statement returning five named rows, not five statements in one `-c`.
    # psql 14 prints only the LAST result of a multi-statement `-c` while psql 15+
    # prints them all, so on a machine whose PATH psql is older the drill read one
    # line, failed the five-count check, and reported a healthy backup as broken.
    # A UNION ALL is one result set on every version, and the counts stay named.
    out = _run(
        [
            str(pg_bin.resolve("psql")),
            drill_database_url,
            "-tA",
            "-F",
            "|",
            "-c",
            "SELECT 'users', COUNT(*) FROM users "
            "UNION ALL SELECT 'permissions', COUNT(*) FROM permissions "
            "UNION ALL SELECT 'medications', COUNT(*) FROM medications "
            "UNION ALL SELECT 'invoices', COUNT(*) FROM invoices "
            "UNION ALL SELECT 'audit_logs', COUNT(*) FROM audit_logs",
        ]
    ).stdout
    counts: dict[str, int] = {}
    for line in out.decode().strip().splitlines():
        if not line.strip():
            continue
        name, _, raw = line.partition("|")
        counts[name.strip()] = int(raw.strip())
    expected = ("users", "permissions", "medications", "invoices", "audit_logs")
    missing = [name for name in expected if name not in counts]
    if missing:
        raise BackupError(f"restore drill returned an unexpected count set (missing {missing})")
    _parse_keys(members, require_db_password=False)  # keys bundle must parse
    return {name: counts[name] for name in expected}


def upload_to_cloud(backup_file: Path) -> bool:
    """One-way encrypted copy to Supabase Storage. Returns False (with a warning)
    when the cloud is not configured yet — backup remains local-only."""
    supabase_url = os.environ.get("SUPABASE_URL", "")
    anon_key = os.environ.get("SUPABASE_ANON_KEY", "")
    bucket = os.environ.get("BACKUP_CLOUD_BUCKET", "")
    if not (supabase_url and anon_key and bucket):
        logger.warning("Cloud backup not configured (SUPABASE_URL/ANON_KEY/BACKUP_CLOUD_BUCKET).")
        return False

    host = urlparse(supabase_url).netloc
    if not host:
        raise BackupError("SUPABASE_URL is not a valid URL")

    object_path = f"{backup_file.name}"
    endpoint = f"{supabase_url.rstrip('/')}/storage/v1/object/{bucket}/{object_path}"
    response = httpx.post(
        endpoint,
        content=backup_file.read_bytes(),
        headers={
            "Authorization": f"Bearer {anon_key}",
            "apikey": anon_key,
            "Content-Type": "application/octet-stream",
            "x-upsert": "false",  # one-way: never overwrite history
        },
        timeout=120,
    )
    if response.status_code not in (200, 201):
        raise BackupError(f"cloud upload failed: HTTP {response.status_code}")
    logger.info("Backup uploaded to cloud bucket '%s' as '%s'.", bucket, object_path)
    return True


# ---------------------------------------------------------------------------
# Wave 1 §2 — destination health, retention policy, free-space guard
# ---------------------------------------------------------------------------

#: The retention rule in one place so the operator docs, the health screen and
#: the prune call cannot drift apart. Every configured destination keeps the
#: newest N encrypted backups (N = settings.backup_keep_count, default 14 ≈ two
#: weeks of daily backups); the newest file is never pruned, and a keep value
#: below 1 is refused rather than treated as "delete everything".
RETENTION_POLICY: dict[str, object] = {
    "unit": "encrypted backup files per destination",
    "default_keep": 14,
    "minimum_keep": 1,
    "destinations": "primary, secondary (USB/external disk), optional cloud copy",
    "rule": (
        "keep the newest N backups on EVERY configured destination; prune oldest first; "
        "never prune the newest file; refuse keep < 1"
    ),
}


def retention_keep() -> int:
    """Effective keep count for this device (never below the policy minimum)."""
    from pharmaos_api.config import get_settings

    configured = int(get_settings().backup_keep_count)
    minimum = RETENTION_POLICY["minimum_keep"]
    return max(configured, minimum if isinstance(minimum, int) else 1)


def read_backup_status(backup_dir: Path) -> dict[str, object] | None:
    """The last recorded backup job outcome, or None when nothing was recorded.

    Read-only and tolerant: a truncated status file (power loss during the
    write is already prevented by the atomic replace) must never raise on the
    health path.
    """
    target = backup_dir / STATUS_FILENAME
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def free_space_report(path: Path) -> dict[str, object]:
    """Free/total bytes for the volume holding `path` (its nearest existing parent).

    The dashboard and the pre-update gate both need this: a backup that cannot
    be written because the disk is full is the same failure as no backup at
    all, only later.
    """
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
    except OSError as exc:
        return {
            "path": str(path),
            "exists": probe.exists(),
            "free_bytes": None,
            "total_bytes": None,
            "free_percent": None,
            "error": str(exc)[:200],
        }
    free_percent = round(100.0 * usage.free / usage.total, 1) if usage.total else 0.0
    return {
        "path": str(path),
        "exists": probe.exists(),
        "free_bytes": usage.free,
        "total_bytes": usage.total,
        "free_percent": free_percent,
        "error": None,
    }


def destination_snapshot(destination: Path, *, now: dt.datetime | None = None) -> dict[str, object]:
    """State of ONE backup destination: newest file, its age, its integrity.

    `newest_checksum_ok` is the honest answer to "is there a usable backup
    here" — a file whose sidecar hash no longer matches is corruption, not a
    backup, and the dashboard must say so instead of showing a green tick.
    """
    moment = now or dt.datetime.now(dt.UTC)
    snapshot: dict[str, object] = {
        "path": str(destination),
        "exists": destination.is_dir(),
        "writable": _is_dir_writable(destination),
        "backup_count": 0,
        "newest_file": None,
        "newest_age_hours": None,
        "newest_checksum_ok": None,
        "newest_size_bytes": None,
    }
    snapshot.update(
        {
            key: value
            for key, value in free_space_report(destination).items()
            if key in ("free_bytes", "total_bytes", "free_percent")
        }
    )
    if not destination.is_dir():
        return snapshot
    files: list[Path] = []
    try:
        files = sorted(
            (p for p in destination.glob(f"*{BACKUP_SUFFIX}") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
        )
    except OSError as exc:
        snapshot["error"] = str(exc)[:200]
        return snapshot
    snapshot["backup_count"] = len(files)
    if not files:
        return snapshot
    newest = files[-1]
    stat = newest.stat()
    snapshot["newest_file"] = newest.name
    snapshot["newest_size_bytes"] = stat.st_size
    snapshot["newest_age_hours"] = round((moment.timestamp() - stat.st_mtime) / 3600, 1)
    snapshot["newest_checksum_ok"] = verify_checksum(newest)
    return snapshot


def backup_health(
    *,
    backup_dir: Path,
    secondary_dir: Path | None,
    min_free_bytes: int,
    max_age_hours: float,
    now: dt.datetime | None = None,
) -> dict[str, object]:
    """One honest verdict over the whole backup subsystem (Wave 1 §2).

    Every problem is listed with a stable code so the dashboard, the alert
    rules and the support bundle can agree without re-deriving the state:
      backup_never_run, backup_job_failed, backup_stale, backup_corrupt,
      disk_space_low, secondary_missing, secondary_stale, secondary_corrupt
    """
    issues: list[dict[str, object]] = []
    primary = destination_snapshot(backup_dir, now=now)
    secondary = destination_snapshot(secondary_dir, now=now) if secondary_dir is not None else None
    status = read_backup_status(backup_dir)

    if status is not None and status.get("status") == "failure":
        issues.append(
            {
                "code": "backup_job_failed",
                "detail": str(status.get("error") or "")[:300],
                "at": status.get("completed_at"),
            }
        )

    if not primary["backup_count"]:
        issues.append({"code": "backup_never_run", "detail": "no encrypted backup on the device"})
    else:
        if primary["newest_checksum_ok"] is False:
            issues.append(
                {"code": "backup_corrupt", "detail": f"checksum mismatch: {primary['newest_file']}"}
            )
        age = primary["newest_age_hours"]
        if isinstance(age, (int, float)) and age > max_age_hours:
            issues.append(
                {
                    "code": "backup_stale",
                    "detail": f"newest backup is {age}h old (limit {max_age_hours}h)",
                }
            )

    free_bytes = primary.get("free_bytes")
    if isinstance(free_bytes, int) and free_bytes < min_free_bytes:
        issues.append(
            {
                "code": "disk_space_low",
                "detail": f"{free_bytes} bytes free on the backup volume "
                f"(minimum {min_free_bytes})",
            }
        )

    if secondary_dir is not None and secondary is not None:
        if not secondary["exists"]:
            issues.append(
                {"code": "secondary_missing", "detail": f"{secondary_dir} is not reachable"}
            )
        elif not secondary["backup_count"]:
            issues.append(
                {
                    "code": "secondary_stale",
                    "detail": "second destination holds no backup yet",
                }
            )
        else:
            if secondary["newest_checksum_ok"] is False:
                issues.append(
                    {
                        "code": "secondary_corrupt",
                        "detail": f"checksum mismatch: {secondary['newest_file']}",
                    }
                )
            sec_age = secondary["newest_age_hours"]
            if isinstance(sec_age, (int, float)) and sec_age > max_age_hours:
                issues.append(
                    {
                        "code": "secondary_stale",
                        "detail": f"newest copy on the second destination is {sec_age}h old",
                    }
                )

    return {
        "state": "ok" if not issues else "attention",
        "issues": issues,
        "last_job": status,
        "primary": primary,
        "secondary": secondary,
        "policy": dict(RETENTION_POLICY),
        "max_age_hours": max_age_hours,
        "min_free_bytes": min_free_bytes,
    }
