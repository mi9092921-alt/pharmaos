/**
 * The orchestrator (installer M4): starts/stops the device stack in order -
 *   preflight ports -> PostgreSQL (device-init on first run) -> API
 *   (wait /api/v1/health) -> migrate (idempotent) -> web (wait /) ->
 *   setup state -> main window; shutdown reverses it. The watchdog cleans up
 *   after a crash (decision 14).
 */

import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';

import { log } from './logger';
import { childEnv, DevicePaths } from './paths';
import { ManagedProcess, killTree, runCapture, spawnDetached, spawnWatchdog } from './procs';
import { preflightPorts } from './ports';

const PG_PORT = 5433;
const API_PORT = 8000;
const WEB_PORT = 3000;

export interface OrchestratorPaths extends DevicePaths {
  watchdogScript: string;
}

export type BootStage =
  | 'preflight'
  | 'postgres'
  | 'api'
  | 'migrate'
  | 'web'
  | 'setup'
  | 'recovery'
  | 'ready';

export interface BackupFileSummary {
  name: string;
  path: string;
  sizeBytes: number;
  modifiedAt: string;
}

export interface RecoveryInfo {
  reason: 'keystore_missing' | 'keystore_unavailable' | 'manual_restore';
  missingKeys: string[];
  backups: BackupFileSummary[];
  detail: string;
}

export interface BootResult {
  ok: boolean;
  stage: BootStage;
  error?: string;
  recovery?: RecoveryInfo;
  /** The CLI's setup-status JSON when the stack is up (first-run wizard). */
  setup?: {
    users: number;
    branches: number;
    setup_complete: boolean;
    last_completed_step: string;
  };
}

const REQUIRED_BOOT_KEYS = [
  'DB_PASSWORD',
  'JWT_PRIVATE_KEY',
  'JWT_PUBLIC_KEY',
  'ENCRYPTION_KEY',
] as const;

export function listAvailableBackups(backupsDir: string): BackupFileSummary[] {
  try {
    if (!fs.existsSync(backupsDir)) return [];
    return fs
      .readdirSync(backupsDir, { withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.name.toLowerCase().endsWith('.pharmaos-backup'))
      .map((entry) => {
        const fullPath = path.join(backupsDir, entry.name);
        const stat = fs.statSync(fullPath);
        return {
          name: entry.name,
          path: fullPath,
          sizeBytes: stat.size,
          modifiedAt: stat.mtime.toISOString(),
        };
      })
      .sort((a, b) => b.modifiedAt.localeCompare(a.modifiedAt));
  } catch {
    return [];
  }
}

async function inspectDeviceRecovery(
  p: DevicePaths,
  env: NodeJS.ProcessEnv,
): Promise<RecoveryInfo | null> {
  try {
    const res = await runCapture(p.apiExe, ['device-health'], p.dataDir, 30000, env);
    if (res.code !== 0) {
      const detail = (res.stderr || res.stdout).trim();
      if (/keystore|KeystoreUnavailableError|device initialization unavailable/i.test(detail)) {
        return {
          reason: 'keystore_unavailable',
          missingKeys: [...REQUIRED_BOOT_KEYS],
          backups: listAvailableBackups(p.backupsDir),
          detail,
        };
      }
      return null;
    }
    const parsed = JSON.parse(res.stdout) as {
      cluster_present?: boolean | null;
      keystore?: Record<string, boolean>;
    };
    if (!parsed.cluster_present || !parsed.keystore) return null;
    const missingKeys = REQUIRED_BOOT_KEYS.filter((k) => parsed.keystore?.[k] === false);
    if (missingKeys.length === 0) return null;
    return {
      reason: 'keystore_missing',
      missingKeys,
      backups: listAvailableBackups(p.backupsDir),
      detail: `Cluster exists at ${p.pgData}, but keystore is missing: ${missingKeys.join(', ')}`,
    };
  } catch (e) {
    log(`boot: device-health check skipped: ${e instanceof Error ? e.message : String(e)}`);
    return null;
  }
}

/**
 * Wave 1 §3 — readiness after an upgrade.
 *
 * `/api/v1/health` only says the process is up. `/api/v1/health/ready` says the
 * database is at the schema THIS build expects, and names the reason when it is
 * not (`upgrade_backup_failed`, `schema_mismatch`, `db_unreachable`,
 * `boot_migration_error`). Opening a window onto a database the build does not
 * understand is how a pharmacy ends up selling from wrong data, so boot stops
 * with the reason instead.
 */
interface ReadinessBody {
  status?: string;
  reason?: string;
  detail?: string;
  schema?: string | null;
  expected_schema?: string | null;
}

/**
 * What the pharmacist reads when boot stops on readiness.
 *
 * "Nothing was migrated" is only true when the failure happened before the first
 * migration ran, which is every gate or environment failure readiness reports.
 * A defect in the build (`boot_migration_error`) can in principle land after some
 * migrations committed, so it gets its own wording: it promises nothing about the
 * schema and asks for the message to reach support.
 */
function readinessStopMessage(reason: string, detail: string | undefined, logsDir: string): string {
  if (reason === 'boot_migration_error') {
    return (
      `This version of PharmaOS could not finish preparing the database (${reason}): ` +
      `${detail ?? 'unexpected error'}. ` +
      'It will not open on a database it may not have finished upgrading. ' +
      'Your data has not been deleted. Show this message to support. ' +
      `Logs: ${logsDir}`
    );
  }
  return (
    `The database is not at the schema this version expects (${reason}). ` +
    'Nothing was migrated: the previous schema and your data are intact. ' +
    `Logs: ${logsDir}`
  );
}

async function fetchReadiness(apiPort: number): Promise<ReadinessBody | null> {
  try {
    const res = await fetch(`http://127.0.0.1:${apiPort}/api/v1/health/ready`);
    return (await res.json()) as ReadinessBody;
  } catch (e) {
    log(`boot: readiness query failed: ${e instanceof Error ? e.message : String(e)}`);
    return null;
  }
}

async function waitHttp(url: string, timeoutMs: number, what: string): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const ok = await new Promise<boolean>((resolve) => {
      const req = http.get(url, { timeout: 2000 }, (res) => {
        res.resume();
        resolve((res.statusCode ?? 500) < 500);
      });
      req.on('error', () => resolve(false));
      req.on('timeout', () => {
        req.destroy();
        resolve(false);
      });
    });
    if (ok) return;
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`${what} did not become healthy at ${url} within ${timeoutMs / 1000}s`);
}

/**
 * PostgreSQL's initdb deliberately hardens the data files and can remove the
 * daily user's inherited ACL.  The launcher runs as that same daily user, so
 * restore Modify explicitly for only the current account before pg_ctl starts.
 * The wildcard avoids changing the protected pgdata directory ACL itself.
 */
async function ensurePgDataAccess(dataDir: string, pgData: string): Promise<void> {
  const identity = await runCapture('whoami.exe', [], dataDir, 10000);
  const account = identity.stdout.trim().split(/\r?\n/, 1)[0] ?? '';
  if (identity.code !== 0 || !/^[^\\\r\n]+\\[^\\\r\n]+$/.test(account)) {
    throw new Error(
      `could not resolve the Windows account for PostgreSQL ACLs: ${identity.stderr || identity.stdout}`,
    );
  }

  const acl = await runCapture(
    'icacls.exe',
    [path.join(pgData, '*'), '/grant:r', `${account}:(M)`, '/T', '/C'],
    dataDir,
    120000,
  );
  const output = `${acl.stdout}\n${acl.stderr}`;
  if (acl.code !== 0 || /Failed processing\s+[1-9]\d*/i.test(output)) {
    throw new Error(`could not grant PostgreSQL data access to ${account}: ${output.trim()}`);
  }
  log(`boot: PostgreSQL data ACL ready for ${account}`);
}

/**
 * The licensing reconciler keeps one MAC-authenticated record at
 * <dataDir>\license-store.json. The installer pre-creates that file with
 * Modify for the Users group (install-steps.ps1), but an upgrade/repair run
 * or a wiped data root can leave it missing while the data root itself stays
 * read-only (Users:RX) — every licensing write then fails with
 * EACCES/EPERM, the state machine degrades to "error" and the middleware
 * 503s all business routes (observed live in the 2026-10-30 VM round).
 * Probe writability at boot and log a loud, actionable warning so this
 * failure mode is visible instead of surfacing as a silent 503 storm.
 * The launcher deliberately cannot self-heal here: the data root is
 * admin-owned by design, so only the installer (elevated) can fix the ACL.
 */
async function ensureLicenseStoreAccess(dataDir: string): Promise<void> {
  const licenseStore = path.join(dataDir, 'license-store.json');
  let handle;
  try {
    // 'a' creates the file when missing and never truncates existing content.
    handle = await fs.promises.open(licenseStore, 'a');
  } catch (e) {
    log(
      `boot: WARNING license store is not writable (${licenseStore}): ` +
        `${e instanceof Error ? e.message : String(e)} — activation and licensing ` +
        `writes will fail and business routes will return 503. Re-run the installer ` +
        `as administrator, or grant the daily user Modify on the file.`,
    );
    return;
  }
  await handle.close();
  log('boot: license store writable');
}

export class Orchestrator {
  private procs: ManagedProcess[] = [];
  private stopping = false;

  constructor(private p: OrchestratorPaths) {}

  async boot(onProgress?: (stage: string, message: string) => void): Promise<BootResult> {
    const env = childEnv(this.p);
    try {
      onProgress?.('preflight', 'جاري فحص المنافذ...');
      log('boot: preflight ports');
      const checks = await preflightPorts({
        pgPort: PG_PORT,
        apiPort: API_PORT,
        webPort: WEB_PORT,
      });
      const busy = checks.filter((c) => !c.free);

      // Only invoke PowerShell cleanup if previous session left orphaned processes
      if (busy.length > 0) {
        log(
          `boot: busy ports detected (${busy.map((b) => b.label).join(', ')}), cleaning leftovers`,
        );
        onProgress?.('cleanup', 'جاري إخلاء المنافذ السابقة...');
        await runCapture(
          'powershell.exe',
          ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', this.p.watchdogScript, '-Cleanup'],
          this.p.dataDir,
          15000,
        );
        await new Promise((r) => setTimeout(r, 400));

        const postCleanup = await preflightPorts({
          pgPort: PG_PORT,
          apiPort: API_PORT,
          webPort: WEB_PORT,
        });
        const stillBusy = postCleanup.filter((c) => !c.free);
        if (stillBusy.length > 0) {
          const detail = stillBusy.map((b) => `${b.label} is in use`).join('; ');
          return {
            ok: false,
            stage: 'preflight',
            error: `Ports busy - ${detail}. Close the program using them and reopen PharmaOS.`,
          };
        }
      } else {
        log('boot: all ports free, skipping cleanup');
      }

      // ---- PostgreSQL: device-init on first run, then pg_ctl start --------
      onProgress?.('postgres', 'جاري تشغيل قاعدة البيانات...');
      log('boot: postgres');
      fs.mkdirSync(this.p.logsDir, { recursive: true });
      // Repair the runtime account ACL before checking PG_VERSION. An
      // elevated per-machine install may have created pgdata for a different
      // SID; without this step an unreadable existing cluster looks like a
      // fresh device and device-init reports a misleading missing-key error.
      await ensurePgDataAccess(this.p.dataDir, this.p.pgData);
      if (!fs.existsSync(path.join(this.p.pgData, 'PG_VERSION'))) {
        log('boot: device-init (first run - initdb + keystore)');
        onProgress?.('postgres', 'جاري تهيئة قاعدة البيانات لأول مرة...');
        // Pin the API's provisioning target to the exact path checked above.
        // This prevents a production/dev environment mismatch from making
        // device-init inspect a different pgdata directory than pg_ctl.
        const init = await runCapture(
          this.p.apiExe,
          ['device-init', '--pgdata', this.p.pgData],
          this.p.dataDir,
          300000,
          env,
        );
        if (init.code !== 0) {
          const detail = (init.stderr || init.stdout).trim();
          if (init.code === 3 || /missing DB_PASSWORD|keystore/i.test(detail)) {
            return {
              ok: false,
              stage: 'recovery',
              error: detail,
              recovery: {
                reason: 'keystore_missing',
                missingKeys: [...REQUIRED_BOOT_KEYS],
                backups: listAvailableBackups(this.p.backupsDir),
                detail,
              },
            };
          }
          return {
            ok: false,
            stage: 'postgres',
            error: `device-init failed: ${detail}`,
          };
        }
      }
      // initdb hardens files and may remove inherited ACLs, so apply the
      // account grant once more after first-run provisioning.
      await ensurePgDataAccess(this.p.dataDir, this.p.pgData);
      await ensureLicenseStoreAccess(this.p.dataDir);
      const recoveryNeeded = await inspectDeviceRecovery(this.p, env);
      if (recoveryNeeded) {
        log(
          `boot: recovery required (${recoveryNeeded.reason}; missing: ${recoveryNeeded.missingKeys.join(', ')})`,
        );
        return {
          ok: false,
          stage: 'recovery',
          error: recoveryNeeded.detail,
          recovery: recoveryNeeded,
        };
      }
      const pgStart = await runCapture(
        path.join(this.p.pgBin, 'pg_ctl.exe'),
        ['-D', this.p.pgData, 'start', '-l', path.join(this.p.logsDir, 'pg.log')],
        this.p.dataDir,
      );
      if (
        pgStart.code !== 0 &&
        !/already running|not a database/i.test(pgStart.stderr + pgStart.stdout)
      ) {
        return {
          ok: false,
          stage: 'postgres',
          error: `pg_ctl start failed: ${pgStart.stderr || pgStart.stdout}`,
        };
      }
      // pg_isready (bundled binary) - the DB must answer before the services boot.
      const ready = await runCapture(
        path.join(this.p.pgBin, 'pg_isready.exe'),
        ['-h', '127.0.0.1', '-p', String(PG_PORT)],
        this.p.dataDir,
        60000,
      );
      if (ready.code !== 0) {
        return { ok: false, stage: 'postgres', error: `PostgreSQL not ready: ${ready.stdout}` };
      }

      // ---- Parallel Boot: spawn API and Web concurrently -------------------
      onProgress?.('services', 'جاري تشغيل الخدمات وواجهة المستخدم...');
      log('boot: spawning api & web in parallel');

      const api = spawnDetached(
        this.p.apiExe,
        [],
        this.p.dataDir,
        path.join(this.p.logsDir, 'api.log'),
        env,
      );
      this.procs.push({ name: 'api', child: api, pid: api.pid });

      const web = spawnDetached(
        this.p.nodeExe,
        [this.p.webServerJs],
        this.p.webRoot,
        path.join(this.p.logsDir, 'web.log'),
        {
          ...env,
          PORT: String(WEB_PORT),
          HOSTNAME: '127.0.0.1',
          PHARMAOS_API_INTERNAL_URL: `http://127.0.0.1:${API_PORT}`,
        },
      );
      this.procs.unshift({ name: 'web', child: web, pid: web.pid });

      // Wait for both API health and Web UI readiness in parallel
      await Promise.all([
        waitHttp(`http://127.0.0.1:${API_PORT}/api/v1/health`, 90000, 'API'),
        waitHttp(`http://127.0.0.1:${WEB_PORT}/`, 90000, 'Web UI'),
      ]);

      // ---- watchdog: cleans the tree if THIS process dies (decision 14) ----
      log('boot: watchdog');
      spawnWatchdog(this.p.watchdogScript, process.pid, this.p.dataDir);

      // ---- Wave 1 §3: a refused upgrade must be visible, not silent -------
      const readiness = await fetchReadiness(API_PORT);
      if (readiness && readiness.status && readiness.status !== 'ready') {
        const reason = readiness.reason ?? 'unknown';
        log(`boot: readiness ${readiness.status} (${reason})`);
        return {
          ok: false,
          stage: 'migrate',
          error: readinessStopMessage(reason, readiness.detail, this.p.logsDir),
        };
      }

      // ---- first-run state: query over fast HTTP (falls back to CLI) -------
      onProgress?.('setup', 'جاري فحص حالة النظام...');
      log('boot: setup-status');
      let setup: BootResult['setup'];
      try {
        const res = await fetch(`http://127.0.0.1:${API_PORT}/api/v1/system/setup-status`);
        if (res.ok) {
          const json = (await res.json()) as { success?: boolean; data?: BootResult['setup'] };
          setup = json.data;
        } else {
          throw new Error(`HTTP ${res.status}`);
        }
      } catch (e) {
        log(`boot: setup-status HTTP query failed, falling back to CLI: ${e}`);
        const status = await runCapture(
          this.p.apiExe,
          ['setup-status'],
          this.p.dataDir,
          120000,
          env,
        );
        try {
          setup = JSON.parse(status.stdout) as NonNullable<BootResult['setup']>;
        } catch {
          setup = undefined;
        }
      }

      onProgress?.('ready', 'تم تشغيل النظام بنجاح');
      return { ok: true, stage: 'ready', setup };
    } catch (e) {
      const err = e instanceof Error ? e.message : String(e);
      log(`boot FAILED: ${err}`);
      await this.shutdown();
      if (fs.existsSync(path.join(this.p.pgData, 'PG_VERSION'))) {
        const recovery = await inspectDeviceRecovery(this.p, env);
        if (recovery) {
          return { ok: false, stage: 'recovery', error: err, recovery };
        }
      }
      return { ok: false, stage: 'preflight', error: err };
    }
  }

  /** Reverse-order shutdown; safe to call twice. */
  async shutdown(): Promise<void> {
    if (this.stopping) return;
    this.stopping = true;
    log('shutdown: stopping children (web -> api)');
    for (const proc of this.procs) {
      if (proc.pid) killTree(proc.pid);
    }
    this.procs = [];
    try {
      await runCapture(
        path.join(this.p.pgBin, 'pg_ctl.exe'),
        ['-D', this.p.pgData, 'stop', '-m', 'fast'],
        this.p.dataDir,
        60000,
      );
      log('shutdown: postgres stopped');
    } catch (e) {
      log(`shutdown: pg_ctl stop issue: ${e instanceof Error ? e.message : String(e)}`);
    }
    this.stopping = false;
  }
}
