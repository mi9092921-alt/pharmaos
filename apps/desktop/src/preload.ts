/**
 * Preload — the only bridge between renderer and main (context-isolated).
 * Phase 0 exposes app metadata only; Phase 1 adds the printing/drawer IPC
 * surface (ESC/POS) behind explicit, narrow channels.
 */

import { contextBridge, ipcRenderer } from 'electron';

contextBridge.exposeInMainWorld('pharmaos', {
  platform: process.platform,
  appVersion: process.env.npm_package_version ?? '1.1.0',
  windowControls: {
    minimize: () => ipcRenderer.invoke('window:minimize'),
    toggleMaximize: () => ipcRenderer.invoke('window:toggle-maximize'),
    close: () => ipcRenderer.invoke('window:close'),
  },
});
