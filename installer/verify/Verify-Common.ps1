# Verify-Common.ps1 — shared helpers for the PharmaOS gate scripts.
#
# Every gate script prints one line per check in the same shape, so the owner can
# paste the output back without interpreting anything:
#
#   PASS  G1d-1.3  task-run-only   expected=run-only actual=run-only
#   FAIL  G1d-1.4  admin-off       expected=no listener on :2019 actual=TCP 2019 LISTENING
#   RAW   G1d-1.9  cert-dates      (what the script cannot decide on its own)
#
# Exit code is 0 only when every check passed and nothing was left RAW.
# Nothing in this file changes the machine: it reads, it does not write.

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$script:Results = New-Object System.Collections.Generic.List[object]

function Get-PharmaOsRoot {
    param([string]$Root)
    if ($Root) { return (Resolve-Path -LiteralPath $Root).Path }
    $base = if ($env:ProgramData) { $env:ProgramData } else { 'C:\ProgramData' }
    return (Join-Path $base 'PharmaOS')
}

function Write-Check {
    param(
        [Parameter(Mandatory)][string]$Id,
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Expected,
        [Parameter(Mandatory)][string]$Actual,
        [Parameter(Mandatory)][bool]$Pass,
        [string]$Detail
    )
    $verdict = if ($Pass) { 'PASS' } else { 'FAIL' }
    $line = '{0}  {1}  {2}  expected={3} actual={4}' -f $verdict, $Id, $Name, $Expected, $Actual
    if ($Detail) { $line = $line + '  (' + $Detail + ')' }
    Write-Output $line
    $script:Results.Add([pscustomobject]@{ Id = $Id; Verdict = $verdict; Name = $Name })
}

function Write-Raw {
    param(
        [Parameter(Mandatory)][string]$Id,
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Text
    )
    Write-Output ('RAW   {0}  {1}  {2}' -f $Id, $Name, $Text)
    $script:Results.Add([pscustomobject]@{ Id = $Id; Verdict = 'RAW'; Name = $Name })
}

function Write-Summary {
    param([Parameter(Mandatory)][string]$Gate)
    $pass = @($script:Results | Where-Object { $_.Verdict -eq 'PASS' }).Count
    $fail = @($script:Results | Where-Object { $_.Verdict -eq 'FAIL' }).Count
    $raw  = @($script:Results | Where-Object { $_.Verdict -eq 'RAW' }).Count
    Write-Output ''
    Write-Output ('SUMMARY {0}: {1} passed, {2} failed, {3} raw' -f $Gate, $pass, $fail, $raw)
    if ($fail -gt 0) {
        Write-Output ('FAILED CHECKS: ' + (@($script:Results | Where-Object { $_.Verdict -eq 'FAIL' } | ForEach-Object { $_.Id }) -join ', '))
    }
    if ($raw -gt 0) {
        Write-Output ('NEEDS A HUMAN: ' + (@($script:Results | Where-Object { $_.Verdict -eq 'RAW' } | ForEach-Object { $_.Id }) -join ', '))
    }
    if ($fail -gt 0) { exit 1 }
    if ($raw -gt 0) { exit 2 }
    exit 0
}

function Assert-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Write-Output 'REFUSED: this gate reads task and folder permissions and needs an elevated shell.'
        Write-Output 'Run it again from an Administrator PowerShell. Nothing was changed.'
        exit 3
    }
}

# Read-only gates run happily on a production install. Destructive ones call this
# and stop unless the caller has said, in words, that this is a scratch machine.
function Assert-ScratchMachine {
    param(
        [Parameter(Mandatory)][string]$Gate,
        [Parameter(Mandatory)][string]$Why
    )
    $marker = Join-Path (Get-PharmaOsRoot) 'scratch.marker'
    $hasMarker = Test-Path -LiteralPath $marker
    $hasFlag = $env:PHARMAOS_SCRATCH -eq '1'
    $hasData = Test-Path -LiteralPath (Join-Path (Get-PharmaOsRoot) 'pgdata\postgresql.conf')

    Write-Output ('GATE {0}: this gate changes certificate state. {1}' -f $Gate, $Why)
    Write-Output ('  scratch marker: {0}   PHARMAOS_SCRATCH=1: {1}   pgdata present: {2}' -f $hasMarker, $hasFlag, $hasData)

    if (-not ($hasMarker -and $hasFlag)) {
        Write-Output 'REFUSED: this does not look like a scratch install, so nothing was touched.'
        Write-Output '  To run it: create <ProgramData>\PharmaOS\scratch.marker and set PHARMAOS_SCRATCH=1,'
        Write-Output '  on a machine whose pharmacy data you can afford to lose. A production install is not that machine.'
        exit 4
    }
    if ($hasData) {
        Write-Output 'REFUSED: a pgdata directory is present next to this install, so this looks like real data.'
        Write-Output '  Point the gate at a scratch copy (install a second instance, or restore a backup into a VM).'
        exit 4
    }
    Write-Output 'PROCEEDING on a scratch install. A certificate backup is taken before anything is forced.'
}

function Get-PharmaOsPaths {
    param([string]$Root)
    $base = Get-PharmaOsRoot -Root $Root
    [pscustomobject]@{
        Root        = $base
        Pki         = Join-Path $base 'pki'
        Generations = Join-Path $base 'pki\generations'
        State       = Join-Path $base 'pki\state.json'
        RuntimeSid  = Join-Path $base 'pki\runtime.sid'
        CaddyDir    = Join-Path $base 'caddy'
        Caddyfile   = Join-Path $base 'caddy\Caddyfile'
        Logs        = Join-Path $base 'logs'
        PkiLog      = Join-Path $base 'logs\pki.log'
        Rotate      = Join-Path $base 'pki\rotate.ps1'
    }
}
