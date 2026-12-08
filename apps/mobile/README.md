# PharmaOS Mobile (Android, R1)

Read-only LAN client for the PharmaOS API (plan Rev 5.9, D1/D2/D20).

## Setup (needs network; not run in the build sandbox)

    cd apps/mobile
    npx expo install expo-router react-native-safe-area-context react-native-screens \
      expo-secure-store expo-localization expo-camera @tanstack/react-query
    npx expo prebuild --platform android      # after M0 G1c decides D19
    npm run android

Dependency versions are resolved by `expo install` against the SDK 58 manifest on
purpose: pinning guessed versions in a scaffold would be a wrong pin, not a decision.

## What is wired today

- `src/api/client.ts` — the single HTTP client: Bearer token from SecureStore, no
  cookie, `Cache-Control: no-store`, envelope unwrapping, `E-MOB-*`/`E-AUTH-*`
  mapped to typed failures.
- `src/api/types.ts` — the eleven response shapes, transcribed from plan §6.2.
- `src/api/queries.ts` — TanStack Query hooks, one per route, with the branch id
  as part of the key and a 60s staleness badge.
- `app/` — Expo Router screens: dashboard, alerts, inventory, expiry, shortages,
  notifications, barcode.

## Not done yet (blocked, not skipped)

- Android Keystore module + runtime trust anchor + OkHttp factory (M0 G1c, needs a
  real phone; D19 decides between factory replacement and a native module).
- Pairing (QR) and the `/auth/mobile/*` routes: they are M1 server work.
- `network_security_config` with `cleartextTrafficPermitted=false`: lands with the
  prebuild above, after G1c.
