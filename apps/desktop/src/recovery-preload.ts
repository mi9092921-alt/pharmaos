/**
 * Recovery-window preload: typed contextBridge for restoring from a backup key
 * or performing a guarded fresh reset when device keystore secrets are missing.
 */

import { contextBridge, ipcRenderer } from 'electron';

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
  logsDir: string;
}

contextBridge.exposeInMainWorld('pharmaosRecovery', {
  getInfo: () => ipcRenderer.invoke('recovery:info') as Promise<RecoveryInfo>,
  pickBackupFile: () =>
    ipcRenderer.invoke('recovery:pick-file') as Promise<{ canceled: boolean; path?: string }>,
  restoreWithKey: (input: { backupPath: string; backupKey: string }) =>
    ipcRenderer.invoke('recovery:restore', input) as Promise<{ ok: boolean; error?: string }>,
  resetDevice: () =>
    ipcRenderer.invoke('recovery:reset') as Promise<{ ok: boolean; error?: string }>,
  relaunch: () => ipcRenderer.invoke('recovery:relaunch') as Promise<void>,
  openLogs: () => ipcRenderer.invoke('recovery:open-logs') as Promise<void>,
});
