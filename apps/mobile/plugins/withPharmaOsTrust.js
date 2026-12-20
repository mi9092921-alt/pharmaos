/**
 * Config plugin: install the pinned OkHttp client factory in MainApplication
 * (D19 option A) and block cleartext traffic. Written, never run — see
 * modules/pharmaos-device/UNVERIFIED.md.
 */
const { withAndroidManifest, withMainApplication, AndroidConfig } = require('expo/config-plugins');

const IMPORT = 'import expo.modules.pharmaosdevice.PharmaOsOkHttpFactory';
const INSTALL = `
    // PharmaOS: one HTTP client, pinned to the runtime root (plan §5.2, D19)
    PharmaOsOkHttpFactory.install(this)
`;

function withMainApplicationPatch(config) {
  return withMainApplication(config, (cfg) => {
    let src = cfg.modResults.contents;
    if (!src.includes(IMPORT)) {
      src = src.replace(/(package [^\n]+\n)/, `$1${IMPORT}\n`);
    }
    if (!src.includes('PharmaOsOkHttpFactory.install')) {
      src = src.replace(/override fun onCreate\(\)\s*\{/, (m) => `${m}${INSTALL}`);
    }
    cfg.modResults.contents = src;
    return cfg;
  });
}

function withCleartextBlocked(config) {
  return withAndroidManifest(config, (cfg) => {
    const app = AndroidConfig.Manifest.getMainApplicationOrThrow(cfg.modResults);
    app.$['android:usesCleartextTraffic'] = 'false';
    return cfg;
  });
}

module.exports = (config) => withCleartextBlocked(withMainApplicationPatch(config));
