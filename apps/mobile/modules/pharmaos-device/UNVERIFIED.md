# Device run — what is proven, what is not, and how to close it

Nothing in `apps/mobile` has ever run on an Android device. There is no Android SDK, no
Gradle and no phone in the environment that wrote it. This file is the run sheet for the
machine that does have them: each step says what to do, what a pass looks like, what to
write down, and what to do if it fails.

## Already proven without a device (do not re-do these by hand)

| Check                   | Command                                       | What it proves                                                                                    |
| ----------------------- | --------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| Routes match the server | `pytest tests/test_mobile_client_contract.py` | the client calls all eleven mobile routes; a rename on either side fails                          |
| Every route reachable   | `pytest tests/test_mobile_screen_coverage.py` | every client call is used by a screen, every screen is in the stack                               |
| Error codes handled     | `pytest tests/test_mobile_error_map.py`       | each `E-MOB-*` in the server registry has a phone behaviour, and every Arabic string key resolves |
| Types                   | `cd apps/mobile && npx tsc --noEmit`          | the app compiles against the server's response shapes                                             |
| Unit tests              | `cd apps/mobile && pnpm test`                 | error registry, i18n coverage, pairing client, HTTP client, and session/cache wipe invariants     |
| PKI                     | `pytest tests/test_pki_service.py`            | root/leaf issuance, SAN/EKU, lifetimes, Caddyfile contents                                        |

Those cover logic and contracts. They do **not** cover anything that needs a real Android
runtime: the keystore, TLS pinning, cleartext blocking, lifecycle across reboot, and how the
screens actually look. That is what follows.

## The Windows gates are scripts, not paragraphs

The gates that need the server machine rather than a phone are scripts in
`installer/verify/`. That folder's `README.md` is the inventory: one row per script, what it
proves, how long it takes and whether it is safe on the live install. This file stays the index
of the device gates; the two lists are meant to be read together and are not two copies of the
same work.

| Gate  | Script                     | Safe on the live install?                                                                  |
| ----- | -------------------------- | ------------------------------------------------------------------------------------------ |
| G1d-1 | `Verify-RotationTask.ps1`  | yes, read-only                                                                             |
| G2    | `Verify-Caddy.ps1`         | yes, read-only probes                                                                      |
| G1b   | `Verify-RotationCycle.ps1` | no — scratch install only, refuses otherwise and restores the certificate on failure       |
| G11   | `Verify-Firewall.ps1`      | yes, read-only on live install (upgrade/uninstall/multi-NIC halves need a scratch install) |

## Before you start

- Node 20+, JDK 17, Android Studio with SDK 35 and platform-tools.
- A physical Android 10+ phone. The emulator is not enough: it has no hardware keystore.
- USB debugging on, `adb devices` shows the phone.
- The API running on the LAN with a gateway certificate already issued
  (`pharmaos-api pki init`, then `pharmaos-api pki issue-leaf --host <lan-ip>`), and the
  Caddyfile from `pharmaos-api pki caddyfile` in front of it on `:8443`.
- The phone on the same Wi-Fi as the server. R1 is LAN-only; if you are testing over the
  internet you are testing something that was not built.

Run everything below from `apps/mobile`.

## V1 — the module compiles

```bash
npx expo prebuild -p android --clean
cd android && ./gradlew assembleDebug
```

**Pass:** `BUILD SUCCESSFUL`, and `app/build/outputs/apk/debug/app-debug.apk` exists.
**If it fails:** the error is in the Gradle wiring of `modules/pharmaos-device` — send it
back, do not patch around it by deleting the module. Without the module the app cannot pair.

## V2 — key creation and the SPKI the server stores

Install the APK, pair against the desktop QR, and watch the API log for
`POST /api/v1/mobile/pair/complete`.

**Pass:** the request carries a `public_key` that is roughly 124 characters of base64 (a P-256
SPKI), and the desktop device row stores the same value.
**Also check:** `adb logcat | grep -i pharmaosdevice` shows one key creation, not one per call.
**If it fails:** `ensureKey()` or `publicKeySpki()` is wrong in `DeviceKey.kt`.

## V3 — the signature verifies server-side

Sign in on the phone.

**Pass:** `POST /api/v1/auth/mobile/login` returns 200 and issues tokens; the API verifies the
ECDSA(SHA256) signature over the nonce. A deliberately wrong signature must return
`E-MOB-002` — force that once by hand-editing the client to flip a byte, then revert it.

## V4 — the key survives what it should, and dies where it should

In order, recording the result of each:

1. Enrol a new fingerprint in Android settings, return to the app, sign in again — **must still work**
   (the key is deliberately not invalidated by biometric enrolment, plan §5.2).
2. Delete that fingerprint — **must still work**.
3. Reboot the phone — **must still work** without re-pairing.
4. Clear app data (Settings → Apps → PharmaOS → Storage → Clear data) — the key is **gone**:
   the app must land on pairing, and the old device row must still be revocable from the
   desktop devices page.

**If 1 fails:** something set `setInvalidatedByBiometricEnrollment(true)`. That is a
correctness bug, not a preference: a pharmacist who enrols a fingerprint must not lose the app.

## V5 — TLS pinning actually pins

Point the app at the server through the gateway on `:8443` (the QR carries the base URL).

**Pass:** every request succeeds, and a request to the same host with a certificate from a
different root fails with a network error (`E-NET-001`), not a silent success.
To force the negative case: issue a second root (`pki init` into another directory), serve a
throwaway HTTPS endpoint from it on the same LAN IP and port, and confirm the app refuses it.

**If `fetch` does not go through the pinned client on RN 0.88** (you will see the wrong-root
request succeed), take **D19 option B**: move the HTTP calls onto the native OkHttp client in
`PharmaOsOkHttpFactory.kt`. The trust design does not change; only the transport does.

## V6 — cleartext is blocked

With the app paired, call `http://<lan-ip>:8000/api/v1/mobile/dashboard` by hand from the app
(any temporary button or dev menu).

**Pass:** it fails. `network_security_config` must not allow cleartext to anything.

## V7 — the ten error states, forced one at a time

Each is reachable from the desktop or by construction; record which screen appeared.

| Code        | How to force it                                                        | Expected                                                                    |
| ----------- | ---------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `E-MOB-001` | wait for the access token to expire, keep the app open                 | silent refresh, list reloads; no sign-out                                   |
| `E-MOB-002` | corrupt the signature (see V3)                                         | back to sign-in                                                             |
| `E-MOB-003` | pair a second phone and do not approve it                              | "waiting for approval" screen                                               |
| `E-MOB-004` | revoke this device from the desktop devices page, then pull to refresh | cache wiped, re-pair screen, and **no** pharmacy rows left visible anywhere |
| `E-MOB-005` | sign in as a user without `mobile.access`                              | permission message, cache wiped                                             |
| `E-MOB-006` | use a user with two branches, no branch chosen                         | branch picker listing exactly those branches                                |
| `E-MOB-007` | raise `min_app_version` above the build                                | forced-update message                                                       |
| `E-MOB-008` | let the pair code expire, then pair                                    | back to the QR scanner                                                      |
| `E-MOB-009` | run a restore so devices go `pending_reapproval`, then sign in         | re-approval screen, **not** a re-pair                                       |
| `E-MOB-010` | request a re-approval code, type a wrong one five times                | code rejected, ask desktop for a new one                                    |

`E-MOB-004` is the one to be pedantic about: after the wipe, back out of the app and reopen it.
Nothing from the previous session may be on screen.

## V8 — offline and stale

1. Load the dashboard, then turn Wi-Fi off. Pull to refresh.
   **Pass:** the last rows stay on screen under an offline banner showing the last fetch time.
2. Wait more than 60 seconds with the screen open and refresh again.
   **Pass:** the stale marker appears next to the timestamp.
3. Kill and reopen the app with Wi-Fi still off.
   **Pass:** it opens on sign-in, and does not pretend to have data.

## V9 — sign-out, revocation and user switch all wipe

After each of the three, reopen the app and confirm no cached rows appear:

1. Settings → sign out.
2. Revoke from the desktop, then refresh on the phone.
3. Sign out, then sign in as a different user.

The pinned root certificate is expected to survive all three (it is public, and it is what
lets a re-pair skip the QR scan). A factory reset clears it.

## V10 — every screen, opened once

Static checks prove each screen is registered and reachable; only a device shows whether it
renders. Open each in order and tick it. Arabic text must read right-to-left with no clipped
rows, and every screen must show a last-fetch time once it has data.

| Screen          | How to get there                    | What must appear                                                                                                                                                        |
| --------------- | ----------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Dashboard       | open the app signed in              | cards from the server, the overview counts row, navigation links                                                                                                        |
| Alerts          | dashboard → التنبيهات               | severity chips with live counts, rows; tapping a chip filters and tapping again clears                                                                                  |
| Inventory       | dashboard → المخزون                 | status chips (تحت الحد / نافد / متوفر), rows; tapping a row opens the medication view                                                                                   |
| Medication      | inventory → any row                 | on-hand, reorder point, status, valuation only if the user may see financials                                                                                           |
| Expiry          | dashboard → الصلاحية                | bucket chips (منتهٍ / قرب الانتهاء / يقترب); tapping a row opens the batch view                                                                                         |
| Batch           | expiry → any row                    | expiry date, days left, quantity, bucket, and the not-sellable warning on expired batches                                                                               |
| Shortages       | dashboard → النواقص                 | rows with substitute counts; tapping opens the substitutes list                                                                                                         |
| Shortage detail | shortages → any row                 | the substitute items with stock and price                                                                                                                               |
| Notifications   | dashboard → الإشعارات               | unread count in the header, rows                                                                                                                                        |
| Barcode         | dashboard → الباركود                | camera; after a scan: name, sellable stock, nearest expiry, shelf, price, packaging, prescription and controlled warnings, and "عرض الرصيد" opening the medication view |
| Settings        | dashboard → الإعدادات               | server, device id, branch, sign-out                                                                                                                                     |
| Re-approval     | forced by `E-MOB-009` (V7)          | six-digit entry and a way back to sign-in                                                                                                                               |
| Pending         | forced by `E-MOB-003` (V7)          | waiting-for-approval text and the continue button                                                                                                                       |
| Branch          | forced by `E-MOB-006` (V7)          | exactly the branches that user may use, and no others                                                                                                                   |
| State           | forced by `E-MOB-005` or `007` (V7) | the right title and body for the code                                                                                                                                   |

## Sign-off

Fill this in and send it back with any failures:

- [ ] V1 builds
- [ ] V2 key + SPKI
- [ ] V3 signature
- [ ] V4 lifecycle (all four parts)
- [ ] V5 pinning (or D19 option B taken)
- [ ] V6 cleartext blocked
- [ ] V7 ten states
- [ ] V8 offline and stale
- [ ] V9 three wipes
- [ ] V10 every screen opens and renders

Until every box is ticked, G1c and G17 are open and the app is "written and reviewed", not
"verified".
