# till-gateway: the reload helper for the LAN till gateway

The gateway's allowlist is the till registry (`apps/api/src/pharmaos_api/services/till_gateway_service.py`).
A change to that allowlist has to reach Caddy before the registry row commits, and
Caddy's admin API is off (gate `G1d-1.13`), so `caddy reload` is not available. What is
left is restarting the gateway process, and that is what this helper does, nothing else.

The API runs it as `<helper> reload <caddyfile>`: one fixed path, one fixed argv, no
shell, a 30-second timeout, and the outcome in `logs\till-gateway-reload.log`. No helper
installed means a change that moves the allowlist is refused (`E-TIL-001`, 503) rather
than written and left for somebody to notice.

| File                            | What it is                                                                                                                                                                           |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `Reload-TillGateway.ps1`        | The helper. Validates the config, stops only the gateway that serves that file, starts it again with a fixed argv, waits for the port to accept a connection, and exits 0 only then. |
| `Install-TillGatewayHelper.ps1` | Copies it to `<ProgramData>\PharmaOS\till-gateway\` with the `.cmd` wrapper the API runs, and sets ACLs so the app account can read and execute it but not change it.                |

## Install

```powershell
# elevated, once, after the PharmaOS data root exists
powershell -ExecutionPolicy Bypass -File installer\till-gateway\Install-TillGatewayHelper.ps1
```

It leaves two files and nothing else:

```
<ProgramData>\PharmaOS\till-gateway\pharmaos-till-gateway.ps1
<ProgramData>\PharmaOS\till-gateway\pharmaos-till-gateway.cmd
```

Its own folder, not `caddy\`: the app account writes in `caddy\` (it replaces the
generated config there), and a file it executes must not live in a folder it can write
to: Modify on a folder carries delete-child, which removes a child whatever the child's
own ACL says.

## Exit codes

`0` serving again · `2` unknown action · `3` bad config path · `4` the config does not
validate · `5` the gateway did not come back · `6` it could not be started · `7` this
machine cannot run the helper.

## What was exercised, and against what

The helper was run against the real Caddy binary (v2.10.2, linux/amd64) on Linux,
with a generated config, a real leaf and a real upstream:

- `caddy validate` accepted the generated file and refused a file with an unknown
  directive (`unrecognized directive: frobnicate`) and a file whose certificate is
  missing (`loading certificates: ... no such file or directory`);
- the helper started it, `:9443` accepted connections, a request from an address
  that is not on the allowlist got the `Not found` 404 while `/api/v1/health`
  answered 200;
- a real config change restarted it (new PID, old one stopped, the new allowlist
  serving), and the same bytes again did not restart it;
- `caddy reload` against a config with `admin off` failed exactly as expected:
  `Post "http://localhost:2019/load": dial tcp 127.0.0.1:2019: connect: connection
refused`, which is why the helper owns the process;
- a state file whose recorded creation time did not match the process made it
  refuse with exit 8, and the gateway kept serving;
- a config that validates but does not serve `:9443` (its port was already taken)
  ended in `bind: address already in use`, then the helper restored the last config
  that worked, started it, and reported `rolled_back` with exit 5 while the restored
  gateway answered 200.

The Windows-only parts have not been run, because this environment has no Windows:
the `Get-CimInstance` process lookup, the `icacls` ACLs in the installer, and
`-WindowStyle Hidden`. `installer\verify\Verify-TillGateway.ps1` is the script that
proves them on a real box.

## The process lifecycle (decided 2026-12-11)

`admin off` stays mandatory in every generated Caddyfile, so a running Caddy
cannot be told to reload. The helper owns the process instead:

- it starts Caddy with `caddy run` and keeps the process object it got back
  (never `caddy start`, whose child stays tied to the launching terminal);
- it records the PID **and** the process creation time in
  `caddy/till-gateway-state.json`. A PID alone is not an identity after a helper
  restart, because PIDs are reused; before stopping anything it re-reads the
  process and compares the creation time, and refuses (exit 8) rather than
  guessing;
- it runs `caddy validate` on the new file **before** stopping the running
  process, so a config Caddy would reject never takes the counter offline;
- it restarts only when the effective config content changed. A rename rewrites
  the same bytes, so nothing restarts;
- after a restart it checks the process it started is alive and the port answers
  (a bound socket is not a serving gateway);
- if the new process does not come up it puts the last config that worked back
  and starts that, so the counter is not left with nothing;
- it never runs `taskkill /IM`, never kills by name, and never touches a process
  whose ownership it has not proven.

The helper writes facts (phase, PID, creation time, config hash, last validation,
last apply, timestamp); the API reads that file and derives the state the screen
shows: RUNNING, DEGRADED, STOPPED or UNKNOWN, with the reason. Displaying the
helper's own verdict would lose the case that matters most: a process that is
gone while the config still admits two tills.

## The gateway secret is not in the config (decided 2026-12-11)

The generated Caddyfile used to carry the gateway secret in a `header_up` line,
which made the file a secret and left its permissions as the only thing standing
between the secret and every account on the box. It now carries the variable name
instead:

    header_up X-PharmaOS-Gateway-Token {env.PHARMAOS_GATEWAY_TOKEN}

The API hands the value to the helper in its environment, the helper starts
`caddy run` from that environment, and Caddy substitutes it per request. Checked
against the real binary (v2.10.2): with the variable set, the value reaches the
upstream and a client that sends its own `X-PharmaOS-Gateway-Token` cannot
override it; with the variable missing, the header arrives empty and the API
ignores the address, which is the safe failure.

Every status request checks where the secret lives and reports it as its own
line, because a wrong installer has to show up as DEGRADED in front of the
operator rather than as a silent hole: `ok` (nothing on disk carries it, or a
literal in a file only its owner can read), `too_open` (a literal another account
can read), or `unknown` (no config yet, a config that does not say which secret
it stamps, a keystore with no secret to give the helper, or a platform whose
permissions cannot be checked from here). On Windows that last case is the honest
answer for a literal secret: `Verify-TillGateway.ps1` is what reads the ACL.
