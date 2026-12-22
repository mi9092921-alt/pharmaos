# PharmaOS mobile: build and install on an Android phone

Status: **nothing here has been run on a device, and no APK has been built.** Checked so far,
with no Android SDK: `pnpm install`, `pnpm typecheck`, and `npx expo prebuild -p android
--no-install` (it generates `android/`, patches MainApplication and blocks cleartext), and the
local native module is picked up by Expo autolinking. The Gradle build, install and everything
after it are unrun. The first run on your machine is the proof. Record each result in
`modules/pharmaos-device/UNVERIFIED.md` (V1 to V10).

## You need

- Node 20+, pnpm, JDK 17, Android Studio with Android SDK 35 and platform-tools.
- A physical Android 10+ phone (the emulator has no hardware keystore). USB debugging on.
- Server on the LAN with the PKI set up (see UNVERIFIED.md "Before you start").

## 1. Build the debug APK

`apps/mobile` is its own pnpm project, not a member of the root workspace. It has its own
`pnpm-workspace.yaml` (empty package list) so `pnpm install` run inside it installs only the
mobile app. Running it from the repo root installs the web and desktop packages instead, and
that is not what you want here. A lockfile (`pnpm-lock.yaml`) pins the resolved mobile dependency
versions for reproducible local and CI installs (`pnpm install --frozen-lockfile`).

```bash
cd apps/mobile
pnpm install
pnpm typecheck
npx expo prebuild -p android --clean
cd android
./gradlew assembleDebug
```

Output: `apps/mobile/android/app/build/outputs/apk/debug/app-debug.apk`
(`android/` is generated and git-ignored; do not commit it.)
The native module `modules/pharmaos-device` is a local package (`pharmaos-device`, declared as
`file:./modules/pharmaos-device`), so `pnpm install` must run before `prebuild`. The trust
config (pinned OkHttp client, no cleartext) is applied by `plugins/withPharmaOsTrust.js`.
Android Studio alternative: open `apps/mobile/android`, wait for Gradle sync, Run on the phone.

## 2. Install on the phone

```bash
adb devices                      # the phone must be listed as "device"
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Package id: `com.pharmaos.mobile`. `-r` keeps app data on update.

## 3. Pair

Open the desktop web app, Devices, create a pairing code (QR). In the phone app scan it.
The phone must be on the same Wi-Fi as the server (R1 is LAN-only).

## 4. Update and roll back (debug builds)

- Update: rebuild, then `adb install -r <apk>`.
- Roll back: install the older APK with `adb install -r -d <old.apk>`. The keystore key and
  pairing survive only if the signing key is the same. Debug builds use the local debug key,
  so build every APK on the same machine.
- Clean slate: `adb uninstall com.pharmaos.mobile`, then pair again (the old device row
  must be revoked on the desktop).

## Unverified assumptions (not tested anywhere yet)

- Android SDK 35 / compileSdk against React Native 0.88 and Expo 58: not checked. If Gradle asks
  for another platform or build-tools version, install the one it names and send the message back.
- `pnpm peers check` reports two peer warnings (react 19.3.0 installed, ^19.3.1 wanted by one
  package; `@react-native/metro-config` 0.88.2 vs 0.88.1). Not known whether they matter for the build.
- "The emulator has no hardware keystore" is an assumption from the plan, not something we
  tested. The gates are written for a physical phone because they need a real StrongBox or TEE key.
- The Kotlin module (`DeviceKey.kt`, `PinnedTrust.kt`, `PharmaOsOkHttpFactory.kt`) has never been
  compiled.

## 5. Release signing (not done)

A signed release APK needs a keystore that only the owner creates and keeps. Not generated
here. Debug APKs are for the verification gates only.

## 6. Run the gates

Follow `modules/pharmaos-device/UNVERIFIED.md` V1 to V10 in order. Send back the first
failure with its exact output.
