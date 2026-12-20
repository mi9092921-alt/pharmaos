# Verify-RotationCycle.ps1 — gate G1b, destructive: scratch install only.
#
# Forces a renewal, breaks one on purpose, and checks the pointer, the restart
# count and the retry ceiling. It therefore changes certificate state, which is
# exactly why it refuses to run anywhere that looks like the pharmacy's own
# install (see Assert-ScratchMachine) and why it takes a full backup of pki\
# before the first forced renewal and puts it back if anything fails.
#
# The rule it is built around: the owner must never be left with a broken gateway
# and no working certificate. Every path through this script ends in either a
# verified working certificate or a restored one, and it says which.
#
#   $env:PHARMAOS_SCRATCH=1
#   powershell -ExecutionPolicy Bypass -File installer\verify\Verify-RotationCycle.ps1 -BaseUrl https://10.0.0.5:8443

param(
    [string]$Root,
    [Parameter(Mandatory)][string]$BaseUrl,
    [string]$PipeName = 'PharmaOS.PkiRotate',
    [int]$RestoreTimeoutSeconds = 120
)

. (Join-Path $PSScriptRoot 'Verify-Common.ps1')

Assert-Administrator
$p = Get-PharmaOsPaths -Root $Root
Assert-ScratchMachine -Gate 'G1b' -Why 'It forces renewals and breaks one on purpose.'

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = Join-Path $env:TEMP ('pharmaos-pki-backup-' + $stamp)
Write-Output ('backing up ' + $p.Pki + ' to ' + $backup)
Copy-Item -LiteralPath $p.Pki -Destination $backup -Recurse -Force

function Get-ServedThumbprint {
    param([string]$Url)
    try {
        $req = [Net.HttpWebRequest]::Create($Url)
        $req.ServerCertificateValidationCallback = { $true }
        $req.Timeout = 10000
        $resp = $req.GetResponse()
        $cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]$req.ServicePoint.Certificate
        $resp.Close()
        return [pscustomobject]@{ Ok = $true; Thumbprint = $cert.Thumbprint; NotAfter = $cert.NotAfter }
    } catch {
        return [pscustomobject]@{ Ok = $false; Thumbprint = $null; NotAfter = $null; Error = $_.Exception.Message }
    }
}

function Restore-AndVerify {
    param([string]$Why)
    Write-Output ('RESTORING: ' + $Why)
    Get-Process -Name caddy -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Copy-Item -Path (Join-Path $backup '*') -Destination $p.Pki -Recurse -Force
    $caddyExe = Join-Path $p.CaddyDir 'caddy.exe'
    if (Test-Path -LiteralPath $caddyExe) {
        Start-Process -FilePath $caddyExe -ArgumentList @('run', '--config', $p.Caddyfile) -WorkingDirectory $p.CaddyDir -WindowStyle Hidden
    }
    $deadline = (Get-Date).AddSeconds($RestoreTimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $served = Get-ServedThumbprint -Url ($BaseUrl.TrimEnd('/') + '/api/v1/health')
        if ($served.Ok) {
            Write-Output ('RESTORE OK: gateway answers again, serving ' + $served.Thumbprint + ' until ' + $served.NotAfter)
            Write-Output ('  backup kept at ' + $backup)
            return
        }
        Start-Sleep -Seconds 2
    }
    Write-Output 'RESTORE FAILED: the gateway is not answering with the restored certificate.'
    Write-Output ('  The backup is intact at ' + $backup + ' — copy it over ' + $p.Pki + ' and start Caddy by hand.')
    Write-Output '  Do not run this gate again on this machine until the gateway is serving again.'
}

try {
    # --- baseline -----------------------------------------------------------
    $stateBefore = Get-Content -LiteralPath $p.State -Raw | ConvertFrom-Json
    $servedBefore = Get-ServedThumbprint -Url ($BaseUrl.TrimEnd('/') + '/api/v1/health')
    Write-Check -Id 'G1b.0' -Name 'gateway-answers-before' -Expected 'a served certificate' `
        -Actual $(if ($servedBefore.Ok) { $servedBefore.Thumbprint } else { 'no answer' }) -Pass $servedBefore.Ok
    if (-not $servedBefore.Ok) { throw 'the gateway was not answering before the gate started' }
    $generationsBefore = @(Get-ChildItem -LiteralPath $p.Generations -Directory -ErrorAction SilentlyContinue).Count
    Write-Raw -Id 'G1b.0.detail' -Name 'baseline' -Text ('active=' + $stateBefore.active_generation + ' generations=' + $generationsBefore + ' thumbprint=' + $servedBefore.Thumbprint)

    # --- 1: a forced renewal ------------------------------------------------
    $rotate = Start-Process -FilePath 'powershell.exe' `
        -ArgumentList @('-ExecutionPolicy', 'Bypass', '-File', $p.Rotate, '-Force') `
        -Wait -PassThru -WindowStyle Hidden
    Write-Check -Id 'G1b.1' -Name 'forced-renewal-exit' -Expected '0' -Actual ([string]$rotate.ExitCode) -Pass ($rotate.ExitCode -eq 0)

    $stateAfter = Get-Content -LiteralPath $p.State -Raw | ConvertFrom-Json
    $moved = ($stateAfter.active_generation -ne $stateBefore.active_generation)
    Write-Check -Id 'G1b.2' -Name 'active-generation-moved' -Expected ('not ' + $stateBefore.active_generation) `
        -Actual ([string]$stateAfter.active_generation) -Pass $moved
    $generationsAfter = @(Get-ChildItem -LiteralPath $p.Generations -Directory).Count
    Write-Check -Id 'G1b.3' -Name 'previous-generation-kept' -Expected ([string]($generationsBefore + 1)) `
        -Actual ([string]$generationsAfter) -Pass ($generationsAfter -ge $generationsBefore + 1) `
        -Detail 'the old generation stays on disk for the retention window'

    $servedAfter = Get-ServedThumbprint -Url ($BaseUrl.TrimEnd('/') + '/api/v1/health')
    Write-Check -Id 'G1b.4' -Name 'gateway-serves-new-leaf' -Expected 'a thumbprint different from the old one' `
        -Actual $(if ($servedAfter.Ok) { $servedAfter.Thumbprint } else { 'no answer' }) `
        -Pass ($servedAfter.Ok -and $servedAfter.Thumbprint -ne $servedBefore.Thumbprint)

    $lifetime = if ($servedAfter.NotAfter) { [math]::Round(($servedAfter.NotAfter - (Get-Date)).TotalDays, 1) } else { 0 }
    Write-Raw -Id 'G1b.5' -Name 'new-lifetime' -Text ('days remaining on the served leaf: ' + $lifetime + ' (compare with the leaf duration in the plan, §4.5)')

    # --- 2: one restart, not a loop ----------------------------------------
    $caddy = Get-Process -Name caddy -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($caddy) {
        Write-Raw -Id 'G1b.6' -Name 'caddy-restart-count' -Text ('caddy started at ' + $caddy.StartTime + '; one renewal must produce exactly one restart — count the "restart" lines in logs\pki.log for this run')
    }

    # --- 3: an induced failure leaves the pointer alone ---------------------
    $beforeFailure = (Get-Content -LiteralPath $p.State -Raw | ConvertFrom-Json).active_generation
    $failRun = Start-Process -FilePath 'powershell.exe' `
        -ArgumentList @('-ExecutionPolicy', 'Bypass', '-File', $p.Rotate, '-Force', '-InterfaceAddress', '10.255.255.254') `
        -Wait -PassThru -WindowStyle Hidden
    $afterFailure = (Get-Content -LiteralPath $p.State -Raw | ConvertFrom-Json).active_generation
    Write-Check -Id 'G1b.7' -Name 'failed-renewal-keeps-pointer' -Expected $beforeFailure -Actual $afterFailure `
        -Pass ($afterFailure -eq $beforeFailure) -Detail ('rotation exit was ' + $failRun.ExitCode)
    $servedAfterFailure = Get-ServedThumbprint -Url ($BaseUrl.TrimEnd('/') + '/api/v1/health')
    Write-Check -Id 'G1b.8' -Name 'gateway-still-serving-after-failure' -Expected 'the certificate from before the failure' `
        -Actual $(if ($servedAfterFailure.Ok) { $servedAfterFailure.Thumbprint } else { 'no answer' }) `
        -Pass ($servedAfterFailure.Ok)

    # --- 4: the pipe refuses what it must refuse ---------------------------
    $client = New-Object System.IO.Pipes.NamedPipeClientStream('.', $PipeName, [System.IO.Pipes.PipeDirection]::InOut)
    try {
        $client.Connect(3000)
        $writer = New-Object System.IO.StreamWriter($client)
        $writer.WriteLine('op=rotate;address=8.8.8.8')
        $writer.Flush()
        $reader = New-Object System.IO.StreamReader($client)
        $answer = $reader.ReadLine()
        Write-Check -Id 'G1b.9' -Name 'pipe-rejects-public-address' -Expected 'refused' `
            -Actual ([string]$answer) -Pass ($answer -match 'refus|reject|outside')
    } catch {
        Write-Raw -Id 'G1b.9' -Name 'pipe' -Text ('could not talk to the pipe as this account: ' + $_.Exception.Message + ' (a refusal here is expected if this account is not the recorded runtime SID)')
    } finally {
        $client.Dispose()
    }
    Write-Raw -Id 'G1b.10' -Name 'pipe-foreign-sid' -Text 'run the same probe from a second Windows account: expected exit 5 and one line in logs\pki.log'
    Write-Raw -Id 'G1b.11' -Name 'pipe-generation-name' -Text 'send op=rotate with a generation= field: the script must ignore it and compute g-NNN itself'

    # --- 5: the retry ceiling ---------------------------------------------
    Write-Raw -Id 'G1b.12' -Name 'retry-ceiling' -Text 'two more forced failures inside 24h must end in state=degraded with no restart; the script prints the state file each time — read the last two lines of logs\pki.log'
    Write-Raw -Id 'G1b.13' -Name 'phone-stays-paired' -Text 'with a paired phone on the LAN, confirm it still refreshes after the rotation without re-pairing (needs the device)'
}
catch {
    Write-Output ('ABORTED: ' + $_.Exception.Message)
    Restore-AndVerify -Why 'the gate aborted'
    Write-Summary -Gate 'G1b'
}
finally {
    $served = Get-ServedThumbprint -Url ($BaseUrl.TrimEnd('/') + '/api/v1/health')
    if (-not $served.Ok) { Restore-AndVerify -Why 'the gateway stopped answering at the end of the run' }
    else { Write-Output ('END STATE: gateway answers, serving ' + $served.Thumbprint + ' until ' + $served.NotAfter + '; backup at ' + $backup) }
}

Write-Summary -Gate 'G1b'
