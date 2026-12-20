# Install-TillGatewayHelper.ps1 - put the till gateway's reload helper on the box.
#
# Run once, from an elevated PowerShell, after the PharmaOS data root exists:
#
#   powershell -ExecutionPolicy Bypass -File installer\till-gateway\Install-TillGatewayHelper.ps1
#
# What it leaves behind:
#
#   <ProgramData>\PharmaOS\till-gateway\pharmaos-till-gateway.ps1   the helper itself
#   <ProgramData>\PharmaOS\till-gateway\pharmaos-till-gateway.cmd   the wrapper the API runs
#
# Why its own folder: the API writes the generated config and the LAN switch into
# caddy\, and the account the app runs as needs write access there to replace those
# files. A folder it cannot write is the only way to keep a file it executes out of
# reach of a cashier who logs into the main device. Modify on caddy\ would otherwise
# carry delete-child, which deletes a child whatever the child's own ACL says.
#
# The helper runs as whoever calls it (the app's account): it stops and starts the
# till gateway process that account already owns. It never needs elevation, and it
# cannot be pointed at another config (it refuses anything outside the data root or
# not named *.tills).
#
# Exit codes: 0 installed and verified | 1 a check failed | 3 not elevated

param(
    [string]$Root,
    [string]$SourceDir = $PSScriptRoot
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Output 'REFUSED: installing the helper writes under ProgramData and sets ACLs, so it needs an elevated shell.'
    Write-Output 'Run it again from an Administrator PowerShell. Nothing was changed.'
    exit 3
}

$systemSid = 'S-1-5-18'
$adminsSid = 'S-1-5-32-544'
$usersSid = 'S-1-5-32-545'

if ($Root) {
    $base = (Resolve-Path -LiteralPath $Root).Path
} elseif ($env:ProgramData) {
    $base = Join-Path $env:ProgramData 'PharmaOS'
} else {
    Write-Output 'REFUSED: ProgramData is not set, so there is no install to attach to.'
    exit 1
}
$helperDir = Join-Path $base 'till-gateway'
$source = Join-Path $SourceDir 'Reload-TillGateway.ps1'
if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
    Write-Output ('REFUSED: {0} is missing, so there is nothing to install.' -f $source)
    exit 1
}

Write-Output ('installing the till gateway helper into ' + $helperDir)
New-Item -ItemType Directory -Force -Path $helperDir | Out-Null
# The folder is admin-owned and read-only for everyone else: the app account reads
# and executes the helper, and cannot add, replace or delete anything in here.
icacls $helperDir /inheritance:r /grant "*${systemSid}:F" "*${adminsSid}:F" "*${usersSid}:RX" | Out-Null

$ps1Target = Join-Path $helperDir 'pharmaos-till-gateway.ps1'
Copy-Item -LiteralPath $source -Destination $ps1Target -Force
icacls $ps1Target /inheritance:r /grant "*${systemSid}:F" "*${adminsSid}:F" "*${usersSid}:RX" | Out-Null

# The wrapper is what the API runs: one fixed file, one fixed argv, no shell of the
# caller's choosing. `%*` only forwards `reload <caddyfile>`, and the helper checks
# both before it does anything.
$cmdTarget = Join-Path $helperDir 'pharmaos-till-gateway.cmd'
$cmd = @(
    '@echo off',
    'rem Fixed wrapper for the PharmaOS till gateway reload helper.',
    'rem The API runs: pharmaos-till-gateway.cmd reload <caddyfile>',
    'setlocal',
    'powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0pharmaos-till-gateway.ps1" %*',
    'exit /b %ERRORLEVEL%'
) -join "`r`n"
Set-Content -LiteralPath $cmdTarget -Value $cmd -Encoding Ascii
icacls $cmdTarget /inheritance:r /grant "*${systemSid}:F" "*${adminsSid}:F" "*${usersSid}:RX" | Out-Null

# Now check what was written, rather than trusting the commands above.
$failed = $false
foreach ($file in @($ps1Target, $cmdTarget)) {
    $exists = Test-Path -LiteralPath $file -PathType Leaf
    Write-Output ('{0}  helper-file  {1}' -f $(if ($exists) { 'PASS' } else { 'FAIL' }), $file)
    if (-not $exists) { $failed = $true; continue }

    $acl = Get-Acl -LiteralPath $file
    $writable = @($acl.Access | Where-Object {
            $sid = $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
            $byAnyone = ($sid -eq $usersSid) -or ($sid -eq 'S-1-1-0') -or ($sid -eq 'S-1-5-11')
            $rights = $_.FileSystemRights
            $canChange = ($rights -band [System.Security.AccessControl.FileSystemRights]::Write) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::Modify) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::CreateFiles) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::Delete) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::WriteDac) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::WriteOwner) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::TakeOwnership)
            $byAnyone -and $canChange
        })
    $safe = $writable.Count -eq 0
    Write-Output ('{0}  helper-not-writable-by-users  {1}  ({2})' -f $(if ($safe) { 'PASS' } else { 'FAIL' }), $file, $(if ($safe) { 'read and execute only' } else { (@($writable | ForEach-Object { $_.FileSystemRights }) -join ',') }))
    if (-not $safe) { $failed = $true }
}

$dirAcl = Get-Acl -LiteralPath $helperDir
$dirWritable = @($dirAcl.Access | Where-Object {
        $sid = $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
        ($sid -eq $usersSid) -and ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::Write)
    })
$dirSafe = $dirWritable.Count -eq 0
Write-Output ('{0}  helper-folder-not-writable  {1}' -f $(if ($dirSafe) { 'PASS' } else { 'FAIL' }), $helperDir)
if (-not $dirSafe) { $failed = $true }

if ($failed) {
    Write-Output ''
    Write-Output 'NOT INSTALLED CLEANLY: fix the checks above before turning the till gateway on.'
    Write-Output 'Until they pass, a change that moves the allowlist is refused (E-TIL-001, 503),'
    Write-Output 'which is the intended fail-closed behaviour rather than a config nobody serves.'
    exit 1
}

Write-Output ''
Write-Output 'The helper is installed and the app account can run it but not change it.'
Write-Output ('  API setting: TILL_CADDY_HELPER=' + $cmdTarget + '  (the default; only set it if the data root moved)')
Write-Output 'Next: turn the till gateway on, then run installer\verify\Verify-TillGateway.ps1 -BaseUrl http://127.0.0.1:8000'
exit 0
