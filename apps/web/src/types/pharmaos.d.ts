export {};

declare global {
  interface Window {
    pharmaos?: {
      platform?: string;
      appVersion?: string;
      windowControls?: {
        minimize: () => Promise<unknown>;
        toggleMaximize: () => Promise<unknown>;
        close: () => Promise<unknown>;
      };
    };
  }
}
