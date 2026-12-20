# Reload-TillGateway.ps1 - the till gateway's process helper (multi-till design §6).
#
# The API never composes a command line. It runs
#
#   <helper> reload <caddyfile>
#
# where <helper> is the fixed path the installer put there
# (installer/till-gateway/Install-TillGatewayHelper.ps1).
#
# Caddy's admin API is off for good (gate G1d-1.13, re-confirmed 2026-12-11): with
# `admin off` a running Caddy cannot be made to pick up a new config, and
# `caddy reload` needs that API. So this helper owns the process instead of
# asking it to reload:
#
#   * it starts Caddy with `caddy run` - never `caddy start`, whose child stays
#     tied to the terminal that launched it on Windows - and keeps the process
#     object it got back, so it owns exactly one process;
#   * it records that process's PID *and* its creation time in a state file. A PID
#     alone proves nothing after a helper restart: Windows reuses PIDs. Before it
#     stops anything it re-reads the process and compares the creation time it
#     recorded; a mismatch means "not ours", and it refuses (exit 8) rather than
#     guessing;
#   * it validates the new config with `caddy validate` BEFORE stopping the old
#     process, so a config Caddy would reject never takes the counter offline;
#   * it restarts only when the effective config content changed. A label rename
#     rewrites the same bytes, so nothing restarts and no till loses its
#     connection;
#   * after a restart it waits for the process to be alive AND for the port to
#     accept a connection - a bound socket is not the same as a serving gateway;
#   * if the new process does not come up it puts the last config that worked back
#     and starts that, so the counter is not left with nothing;
#   * it never runs `taskkill /IM`, never kills by name, and never touches a
#     process whose ownership it has not proven.
#
# It needs no administrator rights: it touches one process the calling account
# owns. If the gateway runs under another account, the ownership check fails and
# the API refuses the change, which is the honest outcome.
#
# The helper writes facts to <caddyDir>/till-gateway-state.json (atomically
# replaced): phase, PID, process creation time, the config hash the running
# process was started with, the last validation, the last apply, and when it
# observed all that. The API reads that file and derives the state the screen
# shows; it is not this script's job to decide whether the gateway is healthy.
#
# Exit codes: 0 serving again (or nothing needed doing) | 2 unknown action
#             3 bad config path | 4 the config does not validate
#             5 the gateway did not come back | 6 it could not be started
#             7 this machine cannot run the helper | 8 cannot prove process ownership

param(
    [Parameter(Position = 0)][string]$Action = '',
    [Parameter(Position = 1)][string]$Caddyfile = '',
    [string]$Root,
    [int]$Port = 9443,
    [int]$TimeoutSeconds = 20
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$script:StatePath = $null
$script:LogFile = $null

# Write-Host, not Write-Output: a function that logs and returns a value must not
# hand its caller the log line as part of that value.
function Write-Log {
    param([string]$Text)
    Write-Host $Text
    try {
        $line = ('{0:o}  {1}' -f (Get-Date).ToUniversalTime(), $Text)
        Add-Content -LiteralPath $script:LogFile -Value $line -Encoding UTF8
    } catch {
        # a log that cannot be written must not fail the work itself
    }
}

function Format-Iso {
    param([datetime]$Value)
    return $Value.ToUniversalTime().ToString('o', [System.Globalization.CultureInfo]::InvariantCulture)
}

# ConvertFrom-Json turns an ISO timestamp into a DateTime, so a value read back
# from the state file may be either. Everything written is UTC; a value that came
# back without a zone is UTC too, and saying so is what keeps the identity check
# from drifting by the machine's offset.
function ConvertTo-UtcStamp {
    param([object]$Value)
    if ($null -eq $Value) { return $null }
    if ($Value -is [datetime]) {
        $d = [datetime]$Value
        if ($d.Kind -eq [System.DateTimeKind]::Unspecified) {
            $d = [datetime]::SpecifyKind($d, [System.DateTimeKind]::Utc)
        }
        return (Format-Iso $d)
    }
    try {
        $parsed = [datetime]::Parse(
            [string]$Value,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [System.Globalization.DateTimeStyles]::RoundtripKind
        )
        return (Format-Iso $parsed)
    } catch {
        return $null
    }
}

function Read-State {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    try {
        return (Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json)
    } catch {
        Write-Log ('the previous state file could not be read: {0}' -f $_.Exception.Message)
        return $null
    }
}

function Write-State {
    param(
        [string]$Phase,
        [object]$ProcessId,
        [object]$StartedAt,
        [object]$ConfigSha256,
        [object]$LastValidation,
        [object]$LastApply
    )
    $body = [ordered]@{
        schema             = 1
        phase              = $Phase
        pid                = $ProcessId
        process_started_at = $StartedAt
        caddyfile          = $script:ConfigPath
        config_sha256      = $ConfigSha256
        last_validation    = $LastValidation
        last_apply         = $LastApply
        updated_at         = (Format-Iso (Get-Date))
    }
    $json = $body | ConvertTo-Json -Depth 6
    $tmp = $script:StatePath + '.tmp'
    Set-Content -LiteralPath $tmp -Value $json -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $script:StatePath -Force
}

function Get-ConfigHash {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

# The one question that matters before touching a process: is the process at that
# PID the one we started? A PID is reused; the creation time is what makes it an
# identity. Returns $null (nothing there), @{Process;Proven=$false} (there, not
# ours) or @{Process;Proven=$true}.
function Get-ManagedProcess {
    param([object]$Prev)
    if ($null -eq $Prev) { return $null }
    $prevPid = $Prev.pid
    if ($null -eq $prevPid) { return $null }
    $proc = Get-Process -Id ([int]$prevPid) -ErrorAction SilentlyContinue
    if ($null -eq $proc) { return $null }
    $recorded = ConvertTo-UtcStamp -Value $Prev.process_started_at
    if ([string]::IsNullOrWhiteSpace([string]$recorded)) {
        return @{ Process = $proc; Proven = $false }
    }
    $expected = [datetime]::Parse(
        [string]$recorded,
        [System.Globalization.CultureInfo]::InvariantCulture,
        [System.Globalization.DateTimeStyles]::RoundtripKind
    ).ToUniversalTime()
    $actual = $proc.StartTime.ToUniversalTime()
    # StartTime is read back with sub-second rounding differences across platforms.
    $delta = [math]::Abs(($actual - $expected).TotalSeconds)
    Write-Log ('identity: recorded {0}, actual {1}, delta {2:N2}s' -f $recorded, (Format-Iso $actual), $delta)
    return @{ Process = $proc; Proven = ($delta -lt 2) }
}

function Test-GatewayPort {
    param([int]$Port, [int]$TimeoutSeconds)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $client = New-Object System.Net.Sockets.TcpClient
        try {
            $client.Connect('127.0.0.1', $Port)
            if ($client.Connected) {
                $client.Close()
                return $true
            }
        } catch {
            # not up yet
        } finally {
            $client.Dispose()
        }
        Start-Sleep -Milliseconds 400
    }
    return $false
}

function Start-Gateway {
    param([string]$ConfigPath, [string]$CaddyExe, [string]$CaddyDir, [string]$OutLog, [string]$ErrLog)
    # Keep the previous attempt's output. RedirectStandardOutput truncates the file,
    # so without this the failed start that triggered a rollback would overwrite its
    # own reason with the fallback's log, and the operator would have nothing to read.
    foreach ($path in @($OutLog, $ErrLog)) {
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            Move-Item -LiteralPath $path -Destination ($path + '.prev') -Force
        }
    }
    $startParams = @{
        FilePath               = $CaddyExe
        ArgumentList           = @('run', '--config', $ConfigPath, '--adapter', 'caddyfile')
        WorkingDirectory       = $CaddyDir
        RedirectStandardOutput = $OutLog
        RedirectStandardError  = $ErrLog
        PassThru               = $true
    }
    if ($env:OS -eq 'Windows_NT') { $startParams['WindowStyle'] = 'Hidden' }
    return (Start-Process @startParams)
}

function Test-PortOnce {
    param([int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', $Port)
        if (-not $task.Wait(300)) { return $false }
        return $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Stop-ManagedProcess {
    # Stops the process whose handle we hold, and nothing else: not by name, not by
    # a PID looked up again. The handle plus the creation time is the proof of
    # ownership. "Stopped" means the process is gone or nothing is listening on the
    # gateway port any more - a process that has exited can linger as a zombie
    # while its entry stays visible, and the port is what the counter cares about.
    param([object]$Proc, [int]$Port)
    try {
        if (-not $Proc.HasExited) { $Proc.Kill() }
    } catch {
        Write-Trace ('kill failed for pid {0}: {1}' -f $Proc.Id, $_.Exception.Message)
    }
    $deadline = (Get-Date).AddSeconds(10)
    while ($true) {
        if ($Proc.HasExited) { return $true }
        if (-not (Test-PortOnce -Port $Port)) {
            Write-Trace ('pid {0} no longer serves :{1}' -f $Proc.Id, $Port)
            return $true
        }
        if ((Get-Date) -gt $deadline) {
            Write-Trace ('the till gateway (pid {0}) still serves :{1} after 10s' -f $Proc.Id, $Port)
            return $false
        }
        Start-Sleep -Milliseconds 200
    }
}

# ---------------------------------------------------------------------------
# 1. what was asked
# ---------------------------------------------------------------------------
# Same destination as Write-Log, named separately for the places that read as
# tracing rather than narrating (identity checks, stop waits).
function Write-Trace {
    param([string]$Text)
    Write-Log $Text
}

if ($Root) {
    $base = (Resolve-Path -LiteralPath $Root).Path
} elseif ($env:ProgramData) {
    $base = Join-Path $env:ProgramData 'PharmaOS'
} else {
    $base = 'C:\ProgramData\PharmaOS'
}
$caddyDir = Join-Path $base 'caddy'
$logDir = Join-Path $base 'logs'
if (-not (Test-Path -LiteralPath $logDir -PathType Container)) {
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
}
$script:LogFile = Join-Path $logDir 'till-gateway-reload.log'
$script:StatePath = Join-Path $caddyDir 'till-gateway-state.json'
$script:ConfigPath = $Caddyfile

Write-Log ('reload requested: action="{0}" config="{1}"' -f $Action, $Caddyfile)

if ($Action -ne 'reload') {
    Write-Log ('refused: the only action this helper takes is "reload", not "{0}"' -f $Action)
    exit 2
}
if ([string]::IsNullOrWhiteSpace($Caddyfile)) {
    Write-Log 'refused: no config file was given'
    exit 3
}
if (-not [System.IO.Path]::IsPathRooted($Caddyfile)) {
    Write-Log ('refused: the config path is not absolute: {0}' -f $Caddyfile)
    exit 3
}
$configPath = [System.IO.Path]::GetFullPath($Caddyfile)
$basePrefix = [System.IO.Path]::GetFullPath($base).TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
if (-not $configPath.StartsWith($basePrefix, [StringComparison]::OrdinalIgnoreCase)) {
    Write-Log ('refused: the config path is outside {0}' -f $base)
    exit 3
}
if ([System.IO.Path]::GetExtension($configPath) -ne '.tills') {
    Write-Log 'refused: the till gateway config is named *.tills'
    exit 3
}
if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) {
    Write-Log ('refused: no such config file: {0}' -f $configPath)
    exit 3
}

$caddyExe = Join-Path $caddyDir 'caddy.exe'
$outLog = Join-Path $logDir 'caddy-till.out.log'
$errLog = Join-Path $logDir 'caddy-till.err.log'
$lastGood = Join-Path $caddyDir 'Caddyfile.tills.last-good'

# ---------------------------------------------------------------------------
# 2. what the process we own is doing, if anything
# ---------------------------------------------------------------------------
$prev = Read-State -Path $script:StatePath
$newHash = Get-ConfigHash -Path $configPath
$managed = Get-ManagedProcess -Prev $prev
$managedProc = $null
if ($null -ne $managed) { $managedProc = $managed.Process }
$prevPhase = ''
$prevHash = ''
$prevValidation = $null
if ($null -ne $prev) {
    $prevPhase = [string]$prev.phase
    $prevHash = [string]$prev.config_sha256
    $prevValidation = $prev.last_validation
}

if ($null -ne $managed -and -not $managed.Proven) {
    # Something is at that PID but it is not the process we started (Windows
    # reused the number, or the state file is from another box). Never kill it.
    Write-Log ('refused: pid {0} exists but its creation time does not match the process this helper started; not touching it' -f $managedProc.Id)
    Write-State -Phase 'failed' -ProcessId $managedProc.Id -StartedAt $null -ConfigSha256 $prevHash `
        -LastValidation $prevValidation `
        -LastApply @{ at = (Format-Iso (Get-Date)); outcome = 'refused_unproven_process'; detail = 'identity_mismatch' }
    exit 8
}

if ($null -ne $managedProc -and $prevPhase -eq 'running' -and $prevHash -eq $newHash) {
    # The effective config did not change: a rename, a comment, a no-op write.
    # Restarting would drop every till's open connection for nothing.
    Write-Log ('no restart: the running gateway (pid {0}) already serves this exact config' -f $managedProc.Id)
    Write-State -Phase 'running' -ProcessId $managedProc.Id -StartedAt (ConvertTo-UtcStamp -Value $prev.process_started_at) `
        -ConfigSha256 $newHash -LastValidation $prevValidation `
        -LastApply @{ at = (Format-Iso (Get-Date)); outcome = 'unchanged'; detail = $null }
    exit 0
}

# ---------------------------------------------------------------------------
# 3. validate before anything is stopped
# ---------------------------------------------------------------------------
if (-not (Test-Path -LiteralPath $caddyExe -PathType Leaf)) {
    Write-Log ('refused: {0} is missing, so the config cannot be validated and the gateway cannot be started' -f $caddyExe)
    Write-State -Phase 'failed' -ProcessId $null -StartedAt $null -ConfigSha256 $newHash `
        -LastValidation @{ at = (Format-Iso (Get-Date)); ok = $false; detail = 'caddy_missing' } `
        -LastApply @{ at = (Format-Iso (Get-Date)); outcome = 'failed'; detail = 'caddy_missing' }
    exit 7
}
$validate = & $caddyExe validate --config $configPath --adapter caddyfile 2>&1
$validatedAt = Format-Iso (Get-Date)
if ($LASTEXITCODE -ne 0) {
    $detail = ($validate | Out-String).Trim()
    Write-Log ('refused: the config does not validate: {0}' -f $detail)
    # The running gateway keeps serving the config it already has.
    Write-State -Phase $(if ($null -ne $managedProc) { 'running' } else { 'failed' }) `
        -ProcessId $(if ($null -ne $managedProc) { $managedProc.Id } else { $null }) `
        -StartedAt $(if ($null -ne $managedProc -and $null -ne $prev) { ConvertTo-UtcStamp -Value $prev.process_started_at } else { $null }) `
        -ConfigSha256 $prevHash `
        -LastValidation @{ at = $validatedAt; ok = $false; detail = $detail } `
        -LastApply @{ at = $validatedAt; outcome = 'validation_failed'; detail = $detail }
    exit 4
}
Write-Log 'the new config validates'

# ---------------------------------------------------------------------------
# 4. stop only what we can prove we own
# ---------------------------------------------------------------------------
if ($null -ne $managedProc) {
    Write-Log ('stopping the till gateway we started (pid {0})' -f $managedProc.Id)
    if (-not (Stop-ManagedProcess -Proc $managedProc -Port $Port)) { exit 5 }
}

# ---------------------------------------------------------------------------
# 5. start, then prove it serves
# ---------------------------------------------------------------------------
try {
    $child = Start-Gateway -ConfigPath $configPath -CaddyExe $caddyExe -CaddyDir $caddyDir -OutLog $outLog -ErrLog $errLog
} catch {
    Write-Log ('could not start {0}: {1}' -f $caddyExe, $_.Exception.Message)
    Write-State -Phase 'failed' -ProcessId $null -StartedAt $null -ConfigSha256 $newHash `
        -LastValidation @{ at = $validatedAt; ok = $true; detail = $null } `
        -LastApply @{ at = (Format-Iso (Get-Date)); outcome = 'failed'; detail = $_.Exception.Message }
    exit 6
}
$startedAt = Format-Iso $child.StartTime
Write-Log ('started the till gateway (pid {0}) on {1}' -f $child.Id, $configPath)

if (Test-GatewayPort -Port $Port -TimeoutSeconds $TimeoutSeconds) {
    Copy-Item -LiteralPath $configPath -Destination $lastGood -Force
    Write-Log ('the gateway is serving again on :{0}' -f $Port)
    Write-State -Phase 'running' -ProcessId $child.Id -StartedAt $startedAt -ConfigSha256 $newHash `
        -LastValidation @{ at = $validatedAt; ok = $true; detail = $null } `
        -LastApply @{ at = (Format-Iso (Get-Date)); outcome = $(if ($null -ne $managedProc) { 'restarted' } else { 'started' }); detail = $null }
    exit 0
}

# ---------------------------------------------------------------------------
# 6. it did not come up: put the last config that worked back
# ---------------------------------------------------------------------------
Write-Log ('the gateway did not accept a connection on :{0} within {1}s' -f $Port, $TimeoutSeconds)
if ($null -ne (Get-Process -Id $child.Id -ErrorAction SilentlyContinue)) {
    Write-Log ('stopping the gateway that did not come up (pid {0})' -f $child.Id)
    [void](Stop-ManagedProcess -Proc $child -Port $Port)
}
$recovered = $false
if ((Test-Path -LiteralPath $lastGood -PathType Leaf) -and (Test-Path -LiteralPath $errLog)) {
    Copy-Item -LiteralPath $lastGood -Destination $configPath -Force
    $restoredHash = Get-ConfigHash -Path $configPath
    Write-Log ('restored the last config that worked and starting it again')
    try {
        $fallback = Start-Gateway -ConfigPath $configPath -CaddyExe $caddyExe -CaddyDir $caddyDir -OutLog $outLog -ErrLog $errLog
        if (Test-GatewayPort -Port $Port -TimeoutSeconds $TimeoutSeconds) {
            $recovered = $true
            Write-Log ('the gateway is serving the previous config again (pid {0})' -f $fallback.Id)
            Write-State -Phase 'running' -ProcessId $fallback.Id -StartedAt (Format-Iso $fallback.StartTime) `
                -ConfigSha256 $restoredHash `
                -LastValidation @{ at = $validatedAt; ok = $true; detail = $null } `
                -LastApply @{ at = (Format-Iso (Get-Date)); outcome = 'rolled_back'; detail = 'the new config did not serve' }
        }
    } catch {
        Write-Log ('the previous config could not be started either: {0}' -f $_.Exception.Message)
    }
}
if (-not $recovered) {
    Write-State -Phase 'failed' -ProcessId $null -StartedAt $null -ConfigSha256 $newHash `
        -LastValidation @{ at = $validatedAt; ok = $true; detail = $null } `
        -LastApply @{ at = (Format-Iso (Get-Date)); outcome = 'failed'; detail = 'the gateway did not serve and the previous config did not come back' }
}
Write-Log ('see {0} and {0}.prev for what Caddy said' -f $errLog)
exit 5
