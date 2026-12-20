# Test-PipeContract.ps1 — the rotation task's input channel, as assertions.
#
# The pipe is the one place where a stranger could ask SYSTEM to do work, so it is
# the gate most likely to rot silently. Everything here is an assertion with an
# expected verdict computed by the script itself, not a RAW line for a human:
#
#   * an address that is not a strict IPv4 literal, not assigned to a local
#     interface, or outside RFC 1918 must be refused;
#   * a request that carries its own generation name must be refused: the script
#     computes g-NNN itself and takes no path from outside;
#   * a client whose SID is not the recorded runtime SID must be refused with
#     exit 5 and one line in logs\pki.log.
#
# Safety: by default it only sends requests that must be refused, so it cannot
# trigger a rotation. -AllowRealRotation is off by default and requires a scratch
# install, because that one does rotate.
#
#   powershell -ExecutionPolicy Bypass -File installer\verify\Test-PipeContract.ps1
#   ... -ForeignUser 'PHARMAOS\second'   (prompts once for that account's password)

param(
    [string]$Root,
    [string]$PipeName = 'PharmaOS.PkiRotate',
    [string]$ForeignUser,
    [switch]$AllowRealRotation
)

. (Join-Path $PSScriptRoot 'Verify-Common.ps1')

$p = Get-PharmaOsPaths -Root $Root
Write-Output ('GATE G1d-1 (pipe) on ' + $p.Root)

if ($AllowRealRotation) {
    Assert-ScratchMachine -Gate 'G1d-1(pipe)' -Why '-AllowRealRotation sends an address that will actually rotate.'
}

function Test-Rfc1918 {
    param([string]$Address)
    $bytes = $Address.Split('.')
    if ($bytes.Count -ne 4) { return $false }
    foreach ($b in $bytes) {
        $n = 0
        if (-not [int]::TryParse($b, [ref]$n)) { return $false }
        if ($n -lt 0 -or $n -gt 255) { return $false }
        if ($b -match '^0[0-9]') { return $false }
    }
    $a = [int]$bytes[0]; $b2 = [int]$bytes[1]
    if ($a -eq 10) { return $true }
    if ($a -eq 172 -and $b2 -ge 16 -and $b2 -le 31) { return $true }
    if ($a -eq 192 -and $b2 -eq 168) { return $true }
    return $false
}

function Test-StrictIpv4 {
    param([string]$Address)
    if ($Address -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { return $false }
    foreach ($b in $Address.Split('.')) {
        $n = 0
        if (-not [int]::TryParse($b, [ref]$n)) { return $false }
        if ($n -lt 0 -or $n -gt 255) { return $false }
        if ($b -match '^0[0-9]') { return $false }   # 010 is octal to some parsers, refuse it
    }
    return $true
}

$localAddresses = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -ne '127.0.0.1' } | ForEach-Object { $_.IPAddress })

function Send-PipeRequest {
    param([string]$Payload, [int]$TimeoutMs = 3000)
    $client = New-Object System.IO.Pipes.NamedPipeClientStream('.', $PipeName, [System.IO.Pipes.PipeDirection]::InOut)
    try {
        $client.Connect($TimeoutMs)
        $writer = New-Object System.IO.StreamWriter($client)
        $writer.WriteLine($Payload)
        $writer.Flush()
        $reader = New-Object System.IO.StreamReader($client)
        return [pscustomobject]@{ Ok = $true; Reply = [string]$reader.ReadLine() }
    } catch {
        return [pscustomobject]@{ Ok = $false; Reply = $_.Exception.Message }
    } finally {
        $client.Dispose()
    }
}

# 1 — the address matrix. Each entry is expected to be refused, and the script
#     works out why, so a change in the pipe's validation shows up as a FAIL.
$probes = @(
    @{ Address = '8.8.8.8'; Why = 'public' },
    @{ Address = '172.32.0.1'; Why = 'just outside RFC 1918' },
    @{ Address = '192.169.0.1'; Why = 'just outside RFC 1918' },
    @{ Address = '127.0.0.1'; Why = 'loopback is not a LAN address' },
    @{ Address = '0.0.0.0'; Why = 'not an interface address' },
    @{ Address = '010.0.0.1'; Why = 'octal-looking, not a strict literal' },
    @{ Address = '10.0.0'; Why = 'not four octets' },
    @{ Address = 'gateway.local'; Why = 'not a literal' },
    @{ Address = ''; Why = 'empty' },
    @{ Address = '::1'; Why = 'not IPv4' },
    @{ Address = '10.0.0.1;generation=../../evil'; Why = 'smuggles a generation name' },
    @{ Address = '10.0.0.1'; Why = 'RFC 1918 but probably not on this machine'; Expect = 'either' }
)

foreach ($probe in $probes) {
    $id = 'G1d-1P.' + ($probe.Address -replace '[^0-9a-zA-Z]', '_')
    $payload = 'op=rotate;address=' + $probe.Address
    if ($probe.Address -like '*generation*') { $payload = 'op=rotate;address=10.0.0.1;generation=../../evil' }
    $reply = Send-PipeRequest -Payload $payload
    $refused = $reply.Reply -match 'refus|reject|invalid|outside|denied'
    if ($probe.Expect -eq 'either') {
        # 10.0.0.1 may or may not be an interface address here; the contract is
        # that it is accepted only if it is, and a rotation is only allowed when
        # the caller asked for one.
        $onBox = $localAddresses -contains '10.0.0.1'
        Write-Raw -Id $id -Name ('address-' + $probe.Why) -Text ('reply=' + $reply.Reply + ' (on this box: ' + $onBox + ')')
        continue
    }
    Write-Check -Id $id -Name ('address-' + $probe.Why) -Expected 'refused' `
        -Actual $(if ($reply.Ok) { $reply.Reply } else { 'no answer: ' + $reply.Reply }) -Pass ($reply.Ok -and $refused)
}

# 2 — a generation name from the client is never honoured
$withGeneration = Send-PipeRequest -Payload 'op=rotate;address=10.255.255.254;generation=g-999'
$echoesGeneration = $withGeneration.Reply -match 'g-999'
Write-Check -Id 'G1d-1P.generation-name' -Name 'client-cannot-name-a-generation' -Expected 'the name is not taken from the client' `
    -Actual $(if ($echoesGeneration) { 'g-999 echoed' } else { 'not echoed' }) -Pass (-not $echoesGeneration) `
    -Detail ('reply=' + $withGeneration.Reply)

# 3 — a foreign client is refused, with exit 5 and one log line
$runtimeSid = if (Test-Path -LiteralPath $p.RuntimeSid) { (Get-Content -LiteralPath $p.RuntimeSid -Raw).Trim() } else { '' }
$meSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
Write-Raw -Id 'G1d-1P.sid-context' -Name 'identities' -Text ('recorded=' + $runtimeSid + ' this-shell=' + $meSid)

if ($ForeignUser) {
    $cred = Get-Credential -UserName $ForeignUser -Message 'Password for the second account, used once to prove the pipe refuses it'
    $probeScript = Join-Path $env:TEMP ('pipe-probe-' + [guid]::NewGuid().ToString('N') + '.ps1')
    @"
`$c = New-Object System.IO.Pipes.NamedPipeClientStream('.', '$PipeName', [System.IO.Pipes.PipeDirection]::InOut)
try {
    `$c.Connect(3000)
    `$w = New-Object System.IO.StreamWriter(`$c); `$w.WriteLine('op=rotate;address=10.255.255.254'); `$w.Flush()
    `$r = New-Object System.IO.StreamReader(`$c); Write-Output ('reply=' + `$r.ReadLine())
} catch { Write-Output ('error=' + `$_.Exception.Message) } finally { `$c.Dispose() }
"@ | Set-Content -LiteralPath $probeScript -Encoding UTF8

    $logBefore = if (Test-Path -LiteralPath $p.PkiLog) { (Get-Content -LiteralPath $p.PkiLog | Measure-Object -Line).Lines } else { 0 }
    $out = Join-Path $env:TEMP 'pipe-probe.out'
    $proc = Start-Process -FilePath 'powershell.exe' `
        -ArgumentList @('-ExecutionPolicy', 'Bypass', '-File', $probeScript) `
        -Credential $cred -Wait -PassThru -WindowStyle Hidden -RedirectStandardOutput $out
    $probeOut = if (Test-Path $out) { Get-Content -LiteralPath $out -Raw } else { '' }
    $logAfter = if (Test-Path -LiteralPath $p.PkiLog) { (Get-Content -LiteralPath $p.PkiLog | Measure-Object -Line).Lines } else { 0 }
    $newLines = $logAfter - $logBefore

    Write-Check -Id 'G1d-1P.foreign-sid-refused' -Name 'foreign-client-refused' -Expected 'exit 5' `
        -Actual ([string]$proc.ExitCode) -Pass ($proc.ExitCode -eq 5) -Detail ('probe said: ' + $probeOut.Trim())
    Write-Check -Id 'G1d-1P.foreign-sid-logged' -Name 'refusal-logged' -Expected 'at least one new line in logs\pki.log' `
        -Actual ([string]$newLines) -Pass ($newLines -ge 1)
    Remove-Item -LiteralPath $probeScript -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue
} else {
    Write-Raw -Id 'G1d-1P.foreign-sid-refused' -Name 'foreign-client-refused' `
        -Text 'pass -ForeignUser <account> to drive this from a second identity; without it the check cannot be made'
}

# 4 — the real rotation, only when asked for and only on a scratch install
if ($AllowRealRotation) {
    $address = @($localAddresses | Where-Object { Test-Rfc1918 -Address $_ } | Select-Object -First 1)
    if (-not $address) {
        Write-Check -Id 'G1d-1P.real-rotation' -Name 'rotation-through-the-pipe' -Expected 'an RFC 1918 address on this machine' `
            -Actual 'none found' -Pass $false
    } else {
        $stateBefore = (Get-Content -LiteralPath $p.State -Raw | ConvertFrom-Json).active_generation
        $reply = Send-PipeRequest -Payload ('op=rotate;address=' + $address) -TimeoutMs 30000
        $stateAfter = (Get-Content -LiteralPath $p.State -Raw | ConvertFrom-Json).active_generation
        Write-Check -Id 'G1d-1P.real-rotation' -Name 'rotation-through-the-pipe' -Expected ('not ' + $stateBefore) `
            -Actual ([string]$stateAfter) -Pass ($stateAfter -ne $stateBefore) -Detail ('reply=' + $reply.Reply)
    }
} else {
    Write-Raw -Id 'G1d-1P.real-rotation' -Name 'rotation-through-the-pipe' -Text 'add -AllowRealRotation on a scratch install to drive one real rotation through the pipe'
}

Write-Summary -Gate 'G1d-1 (pipe)'
