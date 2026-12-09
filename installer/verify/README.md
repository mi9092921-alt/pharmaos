# Gate scripts — what each one proves, and where it is safe to run

Three rules hold for every script here:

- it prints one line per check, `PASS` / `FAIL` / `RAW`, with the expected value next to the
  actual one, and ends with a `SUMMARY` line;
- exit `0` means every check passed, `1` means something failed, `2` means something was left
  `RAW` for a human to read, `3`/`4` mean the script refused to run (not elevated / not a scratch
  machine) and changed nothing;
- nothing here needs Node, the repo, or a build. Copy the `verify` folder to the machine, or run
  it from a checkout. `Verify-Common.ps1` must sit beside the script.

## The jobs

| #   | Script                     | What it proves                                                                                                                                                                                                                                                                                                                                                                                                                                          | Time                                                          | Safe on the live install?                                                                                                                                                                                                                                                                                                                                                  |
| --- | -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | `Verify-RotationTask.ps1`  | G1d-1: the rotation task runs as SYSTEM with a fixed absolute action and no arguments; the shop account can run it but cannot edit it; `pki\`, `generations\` and `rotate.ps1` are not writable by the app account; only the approved account can modify the Caddy folder; nothing listens on the Caddy admin port `:2019`; the Caddyfile carries `skip_install_trust` and the adapted config installs no root into the Windows, Firefox or Java stores | ~1 min                                                        | Yes. Read-only: it inspects task and folder permissions and lists one listener.                                                                                                                                                                                                                                                                                            |
| 2   | `Verify-Caddy.ps1`         | G2: the Caddyfile adapts and validates; readiness is in the adapted config; an allowed path answers through the gateway and readiness leaks no `reason`; seven encoded-path and allowlist probes are refused by the gateway itself (a 401/403 from the API would mean the request got through)                                                                                                                                                          | ~2 min                                                        | Yes. Read-only probes against the local gateway.                                                                                                                                                                                                                                                                                                                           |
| 3   | `Verify-RotationCycle.ps1` | G1b: a forced renewal moves the active generation, keeps the previous one, and the gateway then serves the new leaf; an induced failure leaves the pointer and the served certificate alone; the pipe refuses a public address and a foreign SID; the retry ceiling ends in `degraded`                                                                                                                                                                  | 15–20 min                                                     | **No. Scratch install only.** It forces renewals and breaks one on purpose. It refuses unless `<ProgramData>\PharmaOS\scratch.marker` exists and `PHARMAOS_SCRATCH=1` is set, and it refuses if a `pgdata` directory sits next to the install. It copies `pki\` to `%TEMP%\pharmaos-pki-backup-<timestamp>` first and restores and re-verifies the gateway on any failure. |
| 4   | `Verify-Firewall.ps1`      | G11: the inbound rules exist, allow TCP on the gateway ports, scope to `LocalSubnet` and the Private profile, point at this install rather than an old path; the database port and the Caddy admin port are not exposed to the network; the listeners agree with the rules                                                                                                                                                                              | ~3 min                                                        | Yes for the rule and listener checks. The upgrade, uninstall and second-NIC halves come back as `RAW` and need a scratch install.                                                                                                                                                                                                                                          |
| 5   | `Test-PipeContract.ps1`    | G1d-1 (the input channel): twelve forged or malformed addresses are refused with the reason the script computes itself; a client-supplied generation name is never echoed; a foreign SID is refused with exit 5 and one line in `logs\pki.log`                                                                                                                                                                                                          | ~1 min, plus one password prompt when you pass `-ForeignUser` | Yes by default: it only sends requests that must be refused, so it cannot rotate. `-AllowRealRotation` does rotate and refuses unless the machine is marked scratch.                                                                                                                                                                                                       |

## How to run one

```powershell
# from an Administrator PowerShell, in the folder that holds the scripts
powershell -ExecutionPolicy Bypass -File .\Verify-RotationTask.ps1
powershell -ExecutionPolicy Bypass -File .\Verify-Caddy.ps1 -CaddyPath 'C:\ProgramData\PharmaOS\caddy\caddy.exe'
powershell -ExecutionPolicy Bypass -File .\Test-PipeContract.ps1 -ForeignUser 'PHARMAOS\second'
```

Paste the whole output back. The `SUMMARY` line plus the `FAIL` and `RAW` lines are enough to act
on: a `FAIL` is a defect, a `RAW` is something only a person can judge (certificate dates, a
second account, a real phone).

## What none of these can decide

A script cannot tell whether a phone still refreshes after a rotation, whether a second Windows
account is really refused at the pipe, or whether a foreign root is refused by the client. Those
come back as `RAW` with the exact thing to look at, and they need a device, a second account, or a
scratch install to answer.
