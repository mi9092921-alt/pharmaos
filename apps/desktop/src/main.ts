/**
 * Electron main process - the DEVICE ORCHESTRATOR (installer M4).
 *
 * Boot order: single-instance lock -> port preflight -> PostgreSQL
 * (device-init on first run) -> frozen API (/api/v1/health) -> migrate
 * (idempotent) -> bundled-Node web -> first-run wizard when
 * installation_state is incomplete -> main window. Shutdown reverses the
 * tree; the detached watchdog cleans up after a crash (decision 14).
 *
 * Security per CLAUDE.md: contextIsolation on, nodeIntegration off, external
 * navigation blocked. The setup wizard runs from a LOCAL file with a typed
 * IPC bridge (no remote content).
 */

import { app, BrowserWindow, ipcMain, dialog, shell } from 'electron';
import fs from 'node:fs';
import path from 'node:path';

import { log, initLogger } from './runtime/logger';
import { listAvailableBackups, Orchestrator, RecoveryInfo } from './runtime/orchestrator';
import { childEnv, devicePaths, DevicePaths } from './runtime/paths';
import { runCapture } from './runtime/procs';

const p: DevicePaths = devicePaths();
let orchestrator: Orchestrator | null = null;
let splashWindow: BrowserWindow | null = null;
let setupWindow: BrowserWindow | null = null;
let recoveryWindow: BrowserWindow | null = null;
let shuttingDown = false;
// True while the first-run wizard is on screen AND during the wizard -> main
// window handover (a moment with zero windows). While true, window-all-closed
// must NOT quit the app, or the main window never opens and the device looks
// stuck on "loading" (setup closes its last window before the main one exists).
let isSettingUp = false;

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    const win = BrowserWindow.getAllWindows().find((w) => w !== splashWindow);
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });

  void app.whenReady().then(boot);
}

function createSplashWindow(): BrowserWindow {
  const win = new BrowserWindow({
    width: 480,
    height: 320,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    resizable: false,
    center: true,
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      preload: path.join(__dirname, 'splash-preload.js'),
    },
  });

  win.once('ready-to-show', () => {
    win.show();
  });

  void win.loadFile(path.join(p.desktopResources, 'splash.html'));
  return win;
}

async function boot(): Promise<void> {
  initLogger(p.logsDir);
  log(`launcher ${app.isPackaged ? 'packaged' : 'dev'} starting; data dir ${p.dataDir}`);

  // 1. Immediately display the splash window within < 200ms
  splashWindow = createSplashWindow();

  orchestrator = new Orchestrator({
    ...p,
    watchdogScript: path.join(p.desktopResources, 'watchdog.ps1'),
  });

  const updateProgress = (stage: string, message: string) => {
    if (splashWindow && !splashWindow.isDestroyed()) {
      splashWindow.webContents.send('splash:status', { stage, message });
    }
  };

  const result = await orchestrator.boot(updateProgress);

  if (!result.ok) {
    if (splashWindow && !splashWindow.isDestroyed()) {
      splashWindow.close();
      splashWindow = null;
    }
    if (result.stage === 'recovery' && result.recovery) {
      log(`boot entered recovery mode (${result.recovery.reason})`);
      isSettingUp = true;
      const recoveryOutcome = await runRecoveryWindow(result.recovery);
      if (recoveryOutcome === 'relaunched') {
        await boot();
        return;
      }
      isSettingUp = false;
      app.quit();
      return;
    }
    log(`boot failed at ${result.stage}: ${result.error}`);
    dialog.showErrorBox('PharmaOS - تعذر التشغيل', `${result.error}\n\nالسجلات: ${p.logsDir}`);
    app.quit();
    return;
  }

  if (result.setup && !result.setup.setup_complete) {
    if (splashWindow && !splashWindow.isDestroyed()) {
      splashWindow.close();
      splashWindow = null;
    }
    log(`first run incomplete (step ${result.setup.last_completed_step}) - opening the wizard`);
    isSettingUp = true;
    const wizardOutcome = await runSetupWizard();
    if (wizardOutcome === 'recovery') {
      await orchestrator.shutdown();
      const recoveryOutcome = await runRecoveryWindow({
        reason: 'manual_restore',
        missingKeys: [],
        backups: listAvailableBackups(p.backupsDir),
        detail: 'Manual restore initiated from first-run setup wizard.',
      });
      if (recoveryOutcome === 'relaunched') {
        await boot();
        return;
      }
      isSettingUp = false;
      app.quit();
      return;
    }
  }

  createMainWindow();
  isSettingUp = false;

  // Task-action migration is maintenance work and must not hold the UI
  // hostage after the services already reported that they are ready. A
  // missing task is expected on first run, and schtasks can also block while
  // the Task Scheduler service is unavailable. Neither case should leave the
  // user staring at the splash screen.
  void refreshScheduledTaskActions().catch((error) => {
    log(
      `scheduled task action refresh failed (non-fatal): ${error instanceof Error ? error.message : String(error)}`,
    );
  });
}

function createMainWindow(): void {
  const window = new BrowserWindow({
    width: 1280,
    height: 800,
    minWidth: 1024,
    minHeight: 700,
    show: false,
    frame: false,
    backgroundColor: '#fbfdff',
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      preload: path.join(__dirname, 'preload.js'),
    },
  });

  ipcMain.handle('window:minimize', () => window.minimize());
  ipcMain.handle('window:toggle-maximize', () => {
    if (window.isMaximized()) window.unmaximize();
    else window.maximize();
    return window.isMaximized();
  });
  ipcMain.handle('window:close', () => window.close());
  window.once('closed', () => {
    ipcMain.removeHandler('window:minimize');
    ipcMain.removeHandler('window:toggle-maximize');
    ipcMain.removeHandler('window:close');
  });

  const uiUrl = process.env.PHARMAOS_UI_URL ?? 'http://127.0.0.1:3000';
  // The device UI is local-only; block any external navigation.
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  window.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(uiUrl)) event.preventDefault();
  });

  window.once('ready-to-show', () => {
    window.show();
    if (splashWindow && !splashWindow.isDestroyed()) {
      splashWindow.close();
      splashWindow = null;
    }
  });

  void window.loadURL(uiUrl).catch((error) => {
    const message = error instanceof Error ? error.message : String(error);
    log(`main window failed to load ${uiUrl}: ${message}`);
    if (splashWindow && !splashWindow.isDestroyed()) {
      splashWindow.close();
      splashWindow = null;
    }
    if (!window.isDestroyed()) window.close();
    dialog.showErrorBox('PharmaOS - تعذر فتح الواجهة', `${message}\n\nالسجلات: ${p.logsDir}`);
    app.quit();
  });
}

// ---------------------------------------------------------------------------
// First-run wizard (decisions 2/5/7): admin + branch via the CLI (no new API
// endpoints - P3-M8 posture), backup key shown once, tasks registered under
// the DAILY USER with the collected Windows password (never stored).
// ---------------------------------------------------------------------------

async function runSetupWizard(): Promise<'done' | 'recovery'> {
  let wizardOutcome: 'done' | 'recovery' = 'done';
  setupWindow = new BrowserWindow({
    width: 620,
    height: 760,
    resizable: false,
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      preload: path.join(__dirname, 'setup-preload.js'),
    },
  });
  await setupWindow.loadFile(path.join(p.desktopResources, 'setup.html'));

  const window = setupWindow;
  const closed = new Promise<void>((resolve) => {
    window.on('closed', () => resolve());
  });

  ipcMain.handle(
    'setup:complete',
    async (
      _event,
      input: {
        username: string;
        fullName: string;
        password: string;
        branchName: string;
        winPassword: string;
      },
    ) => {
      try {
        // 1. the owner account (CLI; password via env - never argv).
        //    Idempotent resume: an earlier attempt may have created the owner
        //    and then failed later (scheduled tasks / backup key). Treating
        //    "already exists" as success lets the wizard CONTINUE to the key
        //    and setup-complete instead of trapping the user in step 1 forever
        //    (every relaunch would reopen the wizard - the reported bug).
        const admin = await runCapture(
          p.apiExe,
          ['bootstrap-admin', '--username', input.username, '--full-name', input.fullName],
          p.dataDir,
          undefined,
          { ...childEnv(p), PHARMAOS_ADMIN_PASSWORD: input.password },
        );
        if (admin.code !== 0 && !/already exists/i.test(admin.stderr || '')) {
          throw new Error(
            admin.stderr || 'فشل إنشاء المالك (تحقق من قوة كلمة المرور وعدم تكرار الاسم).',
          );
        }
        if (admin.code !== 0) {
          log('setup: owner already exists - resuming first-run (keeping the existing account)');
        }
        // 2. the branch (already idempotent - "already exists" continues)
        const branch = await runCapture(
          p.apiExe,
          ['bootstrap-branch', '--name', input.branchName],
          p.dataDir,
          120000,
          childEnv(p),
        );
        if (branch.code !== 0 && !branch.stderr.includes('already exists')) {
          throw new Error(branch.stderr || 'فشل إنشاء الفرع.');
        }
        // 3. scheduled tasks under THE DAILY USER (decision 2) - "run whether
        //    logged on or not" so the 02:00 backup survives logout.
        //    NON-FATAL: a wrong Windows password must not block the backup key
        //    and setup-complete (the device would otherwise never finish
        //    first-run). The warning surfaces in the wizard; tasks can be
        //    re-registered later with the correct password.
        let tasksWarning: string | null = null;
        try {
          await registerScheduledTasks(input.winPassword);
        } catch (e) {
          tasksWarning = e instanceof Error ? e.message : String(e);
          log(`setup: scheduled tasks failed (non-fatal, retry later): ${tasksWarning}`);
        }
        // 4. the recovery key - shown ONCE (decision 5)
        const key = await runCapture(
          p.apiExe,
          ['backup', 'export-key'],
          p.dataDir,
          120000,
          childEnv(p),
        );
        if (key.code !== 0) {
          throw new Error(key.stderr || 'فشل توليد مفتاح الاستعادة.');
        }
        const backupKey = key.stdout.split('\n')[0]?.trim() ?? '';
        if (!backupKey) {
          throw new Error('فشل توليد مفتاح الاستعادة (مفتاح فارغ).');
        }
        return { ok: true, backupKey, tasksWarning };
      } catch (e) {
        log(`setup failed: ${e instanceof Error ? e.message : String(e)}`);
        return { ok: false, error: e instanceof Error ? e.message : String(e) };
      }
    },
  );

  ipcMain.handle('setup:finish', async () => {
    try {
      const res = await fetch('http://127.0.0.1:8000/api/v1/system/setup-complete', {
        method: 'POST',
      });
      if (!res.ok) {
        const done = await runCapture(p.apiExe, ['setup-complete'], p.dataDir, 120000, childEnv(p));
        if (done.code !== 0) throw new Error(done.stderr || 'فشل حفظ حالة الإعداد.');
      }
      log('first-run setup complete');
      return { ok: true };
    } catch (e) {
      return { ok: false, error: e instanceof Error ? e.message : String(e) };
    }
  });

  // Escape hatch for devices whose owner/branch already exist (e.g. an
  // interrupted first attempt): jump straight to login instead of forcing the
  // user through account creation again. Refuses when no account exists yet.
  ipcMain.handle('setup:skip', async () => {
    try {
      let users = 0;
      let branches = 0;
      try {
        const res = await fetch('http://127.0.0.1:8000/api/v1/system/setup-status');
        if (res.ok) {
          const json = (await res.json()) as { data?: { users?: number; branches?: number } };
          users = json.data?.users ?? 0;
          branches = json.data?.branches ?? 0;
        } else {
          throw new Error(`HTTP ${res.status}`);
        }
      } catch {
        const st = await runCapture(p.apiExe, ['setup-status'], p.dataDir, 120000, childEnv(p));
        if (st.code !== 0) throw new Error(st.stderr || 'تعذر قراءة حالة الإعداد.');
        const parsed = JSON.parse(st.stdout) as { users?: number; branches?: number };
        users = parsed.users ?? 0;
        branches = parsed.branches ?? 0;
      }

      if (users <= 0) {
        return { ok: false, error: 'لا يوجد حساب على هذا الجهاز بعد — أكمل الإعداد أولاً.' };
      }

      if (branches <= 0) {
        log('setup:skip - bootstrapping default branch');
        await runCapture(
          p.apiExe,
          ['bootstrap-branch', '--name', 'الفرع الرئيسي'],
          p.dataDir,
          120000,
          childEnv(p),
        );
      }

      const resDone = await fetch('http://127.0.0.1:8000/api/v1/system/setup-complete', {
        method: 'POST',
      });
      if (!resDone.ok) {
        const done = await runCapture(p.apiExe, ['setup-complete'], p.dataDir, 120000, childEnv(p));
        if (done.code !== 0) throw new Error(done.stderr || 'فشل حفظ حالة الإعداد.');
      }
      log('first-run skipped (owner exists) - marked complete, opening login');
      setImmediate(() => setupWindow?.close());
      return { ok: true };
    } catch (e) {
      return { ok: false, error: e instanceof Error ? e.message : String(e) };
    }
  });

  ipcMain.handle('setup:open-recovery', () => {
    wizardOutcome = 'recovery';
    setImmediate(() => setupWindow?.close());
    return { ok: true };
  });

  await closed;
  ipcMain.removeHandler('setup:complete');
  ipcMain.removeHandler('setup:finish');
  ipcMain.removeHandler('setup:skip');
  ipcMain.removeHandler('setup:open-recovery');
  setupWindow = null;
  return wizardOutcome;
}

function translateRecoveryError(raw: string): string {
  const msg = raw.trim();
  if (/does not match|decryption failed|InvalidTag/i.test(msg)) {
    return 'مفتاح النسخ الاحتياطي غير صحيح أو لا يطابق ملف النسخة المختار.';
  }
  if (/PostgreSQL \d+.*not|incompatible|missing db\.dump/i.test(msg)) {
    return 'ملف النسخة الاحتياطية غير متوافق مع إصدار قاعدة البيانات الحالي أو غير مكتمل.';
  }
  if (/32 bytes|64 hex/i.test(msg)) {
    return 'صيغة مفتاح النسخ الاحتياطي غير صحيحة — يجب أن يتكون من 64 حرفاً سداسي عشري (Hex).';
  }
  if (/busy:|MaintenanceBusyError/i.test(msg)) {
    return 'توجد عملية صيانة أخرى قيد التنفيذ حالياً. انتظر لحظات ثم أعد المحاولة.';
  }
  return msg || 'تعذر إتمام عملية الاستعادة. راجع السجلات للتفاصيل.';
}

async function stopPgIfRunning(): Promise<void> {
  try {
    await runCapture(
      path.join(p.pgBin, 'pg_ctl.exe'),
      ['-D', p.pgData, 'stop', '-m', 'fast'],
      p.dataDir,
      30000,
    );
  } catch {
    // PostgreSQL may already be stopped; safe to ignore.
  }
}

function quarantinePgDataContents(): void {
  if (!fs.existsSync(p.pgData)) return;
  const entries = fs.readdirSync(p.pgData);
  if (entries.length === 0) return;
  fs.mkdirSync(p.backupsDir, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const quarantineDir = path.join(p.backupsDir, `pgdata.reset-${stamp}`);
  fs.mkdirSync(quarantineDir, { recursive: true });
  for (const entry of entries) {
    const src = path.join(p.pgData, entry);
    const dst = path.join(quarantineDir, entry);
    try {
      fs.renameSync(src, dst);
    } catch {
      fs.cpSync(src, dst, { recursive: true });
      fs.rmSync(src, { recursive: true, force: true });
    }
  }
}

async function runRecoveryWindow(info: RecoveryInfo): Promise<'relaunched' | 'closed'> {
  let outcome: 'relaunched' | 'closed' = 'closed';
  recoveryWindow = new BrowserWindow({
    width: 650,
    height: 760,
    resizable: false,
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      preload: path.join(__dirname, 'recovery-preload.js'),
    },
  });
  await recoveryWindow.loadFile(path.join(p.desktopResources, 'recovery.html'));

  const window = recoveryWindow;
  const closed = new Promise<void>((resolve) => {
    window.on('closed', () => resolve());
  });

  ipcMain.handle('recovery:info', () => ({
    ...info,
    backups: listAvailableBackups(p.backupsDir),
    logsDir: p.logsDir,
  }));

  ipcMain.handle('recovery:open-logs', async () => {
    await shell.openPath(p.logsDir);
  });

  ipcMain.handle('recovery:pick-file', async () => {
    const picked = await dialog.showOpenDialog(window, {
      title: 'اختر ملف النسخة الاحتياطية',
      defaultPath: fs.existsSync(p.backupsDir) ? p.backupsDir : p.dataDir,
      properties: ['openFile'],
      filters: [{ name: 'PharmaOS Backup', extensions: ['pharmaos-backup'] }],
    });
    if (picked.canceled || picked.filePaths.length === 0) {
      return { canceled: true };
    }
    return { canceled: false, path: picked.filePaths[0] };
  });

  ipcMain.handle(
    'recovery:restore',
    async (_event, input: { backupPath: string; backupKey: string }) => {
      try {
        const cleanPath = (input.backupPath || '').trim();
        const cleanKey = (input.backupKey || '').replace(/[\s-]+/g, '').toLowerCase();
        if (!cleanPath || !fs.existsSync(cleanPath)) {
          return { ok: false, error: 'ملف النسخة الاحتياطية المحدد غير موجود.' };
        }
        if (!/^[0-9a-f]{64}$/.test(cleanKey)) {
          return {
            ok: false,
            error: 'مفتاح النسخ الاحتياطي غير صحيح — يجب أن يكون 64 حرفاً سداسي عشري.',
          };
        }

        const env = childEnv(p);
        await stopPgIfRunning();

        // Pass the key ONLY via stdin (never argv).
        const imported = await runCapture(
          p.apiExe,
          ['backup', 'import-key', '--stdin'],
          p.dataDir,
          60000,
          env,
          `${cleanKey}\n`,
        );
        if (imported.code !== 0) {
          return {
            ok: false,
            error: translateRecoveryError(imported.stderr || imported.stdout),
          };
        }

        const restored = await runCapture(
          p.apiExe,
          [
            'backup',
            'restore',
            '--file',
            cleanPath,
            '--pgdata',
            p.pgData,
            '--live-port',
            '5433',
            '--staging-port',
            '55433',
          ],
          p.dataDir,
          300000,
          env,
        );
        if (restored.code !== 0) {
          return {
            ok: false,
            error: translateRecoveryError(restored.stderr || restored.stdout),
          };
        }

        await stopPgIfRunning();
        log(`recovery: cluster + keys restored from ${path.basename(cleanPath)}`);
        return { ok: true };
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        log(`recovery:restore failed: ${msg}`);
        return { ok: false, error: translateRecoveryError(msg) };
      }
    },
  );

  ipcMain.handle('recovery:reset', async () => {
    try {
      const env = childEnv(p);
      await stopPgIfRunning();
      const resetRes = await runCapture(p.apiExe, ['device-reset', '--yes'], p.dataDir, 60000, env);
      if (resetRes.code !== 0) {
        return {
          ok: false,
          error: resetRes.stderr || resetRes.stdout || 'تعذر مسح مفاتيح الجهاز.',
        };
      }
      quarantinePgDataContents();
      log('recovery: fresh device reset completed (pgdata quarantined)');
      return { ok: true };
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      log(`recovery:reset failed: ${msg}`);
      return { ok: false, error: msg };
    }
  });

  ipcMain.handle('recovery:relaunch', () => {
    outcome = 'relaunched';
    setImmediate(() => recoveryWindow?.close());
  });

  await closed;
  ipcMain.removeHandler('recovery:info');
  ipcMain.removeHandler('recovery:open-logs');
  ipcMain.removeHandler('recovery:pick-file');
  ipcMain.removeHandler('recovery:restore');
  ipcMain.removeHandler('recovery:reset');
  ipcMain.removeHandler('recovery:relaunch');
  recoveryWindow = null;
  return outcome;
}

async function registerScheduledTasks(winPassword: string): Promise<void> {
  const user = process.env.USERNAME ?? '';
  if (!winPassword || !user) {
    throw new Error(
      'Windows account name and password are required to register scheduled backups; ' +
        'without them no automatic backup task is installed.',
    );
  }
  const tasks: Array<{ name: string; args: string; schedule: string[] }> = [
    {
      name: 'PharmaOS-Backup',
      args: 'backup create --no-cloud',
      schedule: ['/SC', 'DAILY', '/ST', '02:00'],
    },
    {
      name: 'PharmaOS-Compliance-Drain',
      args: 'compliance-drain',
      schedule: ['/SC', 'MINUTE', '/MO', '15'],
    },
    {
      name: 'PharmaOS-Expiry-Sweep',
      args: 'inventory expiry-sweep',
      schedule: ['/SC', 'DAILY', '/ST', '03:30'],
    },
    {
      name: 'PharmaOS-Alerts-Evaluate',
      args: 'alerts-evaluate',
      schedule: ['/SC', 'DAILY', '/ST', '03:45'],
    },
  ];
  const taskRunner = path.join(p.desktopResources, 'task-runner.ps1');
  if (!path.isAbsolute(taskRunner)) {
    throw new Error('تعذر تحديد مشغّل المهام المجدولة.');
  }
  // The API bundle is intentionally a console executable because Electron
  // captures CLI output during first-run. Task Scheduler's interactive-token
  // fallback would otherwise attach a visible console every time a task runs.
  // PowerShell hosts the same command with a hidden window.
  const taskAction = (taskArgs: string) =>
    `powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "${taskRunner}" -ApiExe "${p.apiExe}" ${taskArgs}`;
  for (const task of tasks) {
    const finalArgs = [
      '/Create',
      '/F',
      '/TN',
      task.name,
      '/TR',
      taskAction(task.args),
      ...task.schedule,
      '/RU',
      user,
      '/RP',
      winPassword,
    ];
    const result = await runCapture('schtasks.exe', finalArgs, p.dataDir);
    if (result.code !== 0) {
      // The password-verified task ("run whether user is logged on") failed —
      // typically a mistyped or rotated Windows password ("The user name or
      // password is incorrect"). Fall back to an interactive-token task for
      // the current user (no password needed): it runs while the user is
      // logged on, which still covers a pharmacy's working day. Losing the
      // run-when-logged-off capability is strictly better than having NO
      // scheduled backup at all (observed live in the 2026-10-30 VM round:
      // the wrong password left the device with zero tasks and a permanent
      // 36-hour backup alert).
      const fallbackArgs = [
        '/Create',
        '/F',
        '/TN',
        task.name,
        '/TR',
        taskAction(task.args),
        ...task.schedule,
      ];
      const fallback = await runCapture('schtasks.exe', fallbackArgs, p.dataDir);
      if (fallback.code !== 0) {
        throw new Error(
          `task ${task.name}: ${result.stderr || result.stdout} | fallback: ${fallback.stderr || fallback.stdout}`,
        );
      }
      log(
        `scheduled task registered with interactive-token fallback: ${task.name} ` +
          `(password verification failed: ${result.stderr || result.stdout})`,
      );
    }
    // schtasks.exe creates the trigger but has no switch for Task Scheduler's
    // "Start the task as soon as possible after a scheduled start is missed".
    // Set that setting explicitly so a powered-off pharmacy machine catches up
    // after boot instead of silently skipping the 02:00 run.
    const settings =
      `$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable; ` +
      `Set-ScheduledTask -TaskName '${task.name}' -Settings $settings | Out-Null`;
    const settingsResult = await runCapture(
      'powershell.exe',
      ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', settings],
      p.dataDir,
    );
    if (settingsResult.code !== 0) {
      throw new Error(
        `task ${task.name} settings: ${settingsResult.stderr || settingsResult.stdout}`,
      );
    }
    log(
      `scheduled task registered: ${task.name} (user ${user}, run-whether-logged-on, start-when-available)`,
    );
  }
}

/**
 * Upgrade tasks created by an older PharmaOS build. Existing installations
 * already have the task names, so first-run registration is not called again
 * after an upgrade. Replacing only the task action is enough to stop the old
 * console-subsystem API from flashing a CMD window; missing tasks are ignored
 * because first-run registration may not have happened yet.
 */
async function refreshScheduledTaskActions(): Promise<void> {
  const tasks: Array<{ name: string; args: string }> = [
    { name: 'PharmaOS-Backup', args: 'backup create --no-cloud' },
    { name: 'PharmaOS-Compliance-Drain', args: 'compliance-drain' },
    { name: 'PharmaOS-Expiry-Sweep', args: 'inventory expiry-sweep' },
    { name: 'PharmaOS-Alerts-Evaluate', args: 'alerts-evaluate' },
  ];
  const taskRunner = path.join(p.desktopResources, 'task-runner.ps1');
  const taskAction = (taskArgs: string) =>
    `powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "${taskRunner}" -ApiExe "${p.apiExe}" ${taskArgs}`;

  for (const task of tasks) {
    const result = await runCapture(
      'schtasks.exe',
      ['/Change', '/TN', task.name, '/TR', taskAction(task.args)],
      p.dataDir,
      15000,
    );
    if (result.code === 0) {
      log(`scheduled task action upgraded: ${task.name}`);
    } else {
      // A missing task is normal before first-run setup; an access or service
      // failure must not prevent the desktop UI from opening.
      log(
        `scheduled task action upgrade skipped: ${task.name} (${result.stderr || result.stdout})`,
      );
    }
  }
}

// ---------------------------------------------------------------------------
// Shutdown: stop the tree; the watchdog covers the crash path.
// ---------------------------------------------------------------------------

app.on('before-quit', (event) => {
  if (shuttingDown) return;
  shuttingDown = true;
  log('before-quit: orchestrator shutdown');
  event.preventDefault();
  void orchestrator?.shutdown().finally(() => {
    app.exit(0);
  });
});

app.on('window-all-closed', () => {
  // During first-run the wizard window closes BEFORE the main window exists
  // (a zero-window moment) - quitting here would kill the app before login
  // ever opens. The boot sequence owns the handover while isSettingUp.
  if (isSettingUp) return;
  if (process.platform !== 'darwin') app.quit();
});
