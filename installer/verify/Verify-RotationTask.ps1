# Verify-RotationTask.ps1 — gate G1d-1, read-only.
#
# Proves the PKI rotation task cannot be turned into an escalation path, and that
# the gateway is not exposing a live admin API or installing our root into a trust
# store behind our back. Nothing here changes the machine, so it is safe to run on
# the pharmacy's own install; the interactive checks that need a second identity
# (a foreign client on the pipe, a forged address) live in Verify-RotationCycle.ps1.
#
#   powershell -ExecutionPolicy Bypass -File installer\verify\Verify-RotationTask.ps1
#   ... -Root D:\PharmaOS     (when ProgramData was relocated)

param([string]$Root)

. (Join-Path $PSScriptRoot 'Verify-Common.ps1')

Assert-Administrator
$p = Get-PharmaOsPaths -Root $Root
$taskName = 'PharmaOS PKI Rotation'

Write-Output ('GATE G1d-1 on ' + $p.Root)

# 1 — the task exists at all
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
Write-Check -Id 'G1d-1.1' -Name 'task-exists' -Expected 'registered' `
    -Actual ($(if ($task) { 'registered' } else { 'missing' })) -Pass ([bool]$task)
if (-not $task) { Write-Summary -Gate 'G1d-1' }

# 2 — it runs as SYSTEM, not as the shop's daily account
$principalId = $task.Principal.UserId
Write-Check -Id 'G1d-1.2' -Name 'task-runs-as-system' -Expected 'S-1-5-18' `
    -Actual $principalId -Pass ($principalId -eq 'S-1-5-18')
Write-Check -Id 'G1d-1.3' -Name 'task-runlevel' -Expected 'Highest' `
    -Actual ([string]$task.Principal.RunLevel) -Pass ([string]$task.Principal.RunLevel -eq 'Highest')

# 3 — the action is one absolute path, resolved once, with no arguments and no
#     environment variables: the scheduler does not expand them.
$action = @($task.Actions)[0]
$exe = [string]$action.Execute
$args = [string]$action.Arguments
$absolute = [System.IO.Path]::IsPathRooted($exe)
$underRoot = $exe.StartsWith($p.Root, [StringComparison]::OrdinalIgnoreCase)
$noEnv = -not ($exe -match '%')
Write-Check -Id 'G1d-1.4' -Name 'action-absolute-under-root' -Expected ("starts with " + $p.Root) `
    -Actual $exe -Pass ($absolute -and $underRoot -and $noEnv) -Detail ("arguments='" + $args + "'")
Write-Check -Id 'G1d-1.5' -Name 'action-has-no-arguments' -Expected 'empty' `
    -Actual $(if ([string]::IsNullOrWhiteSpace($args)) { 'empty' } else { $args }) `
    -Pass ([string]::IsNullOrWhiteSpace($args))

# 4 — the daily account may run the task and may not edit it
$sddl = (Get-ScheduledTask -TaskName $taskName).SecurityDescriptor.Sddl
Write-Raw -Id 'G1d-1.6' -Name 'task-sddl' -Text $sddl
$userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$dangerous = @('GA', 'GW', 'WD', 'WO', 'DC', 'DT')
$aclText = $sddl
$writeBits = $false
foreach ($bit in $dangerous) {
    if ($aclText -match ('\(A;;' + $bit + ';;;')) { $writeBits = $true }
}
Write-Check -Id 'G1d-1.7' -Name 'task-not-writable-by-users' -Expected 'no write/delete/change-permissions ACE for Users' `
    -Actual $(if ($writeBits) { 'a write or change-permission ACE is present' } else { 'none present' }) `
    -Pass (-not $writeBits) -Detail 'a SYSTEM task whose script the shop account can edit is an escalation path'

# 5 — parent folders: the runtime account reads and executes, never writes
$sidFile = $p.RuntimeSid
if (-not (Test-Path -LiteralPath $sidFile)) {
    Write-Check -Id 'G1d-1.8' -Name 'runtime-sid-recorded' -Expected 'pki\runtime.sid present' `
        -Actual 'missing' -Pass $false
    Write-Summary -Gate 'G1d-1'
}
$runtimeSid = (Get-Content -LiteralPath $sidFile -Raw).Trim()
$currentSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
Write-Raw -Id 'G1d-1.9' -Name 'runtime-sid' -Text ("stored=" + $runtimeSid + " current-elevated=" + $currentSid)

foreach ($folder in @($p.Pki, $p.Generations)) {
    $acl = Get-Acl -LiteralPath $folder
    $rules = $acl.Access | Where-Object { $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -eq $runtimeSid }
    $bad = @($rules | Where-Object {
            ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::CreateFiles) -or
            ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::Delete) -or
            ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::DeleteSubdirectoriesAndFiles) -or
            ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::WriteDac) -or
            ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::WriteOwner)
        })
    $label = Split-Path -Leaf $folder
    Write-Check -Id ('G1d-1.10/' + $label) -Name 'parent-folder-not-writable' `
        -Expected 'runtime account: no CreateFiles/Delete/DeleteChild/WriteDac/WriteOwner' `
        -Actual $(if ($bad.Count -eq 0) { 'none of those rights' } else { ($bad | ForEach-Object { $_.FileSystemRights }) -join ',' }) `
        -Pass ($bad.Count -eq 0)
}

# 6 — the script itself is not writable by the runtime account
if (Test-Path -LiteralPath $p.Rotate) {
    $acl = Get-Acl -LiteralPath $p.Rotate
    $rules = $acl.Access | Where-Object { $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -eq $runtimeSid }
    $writable = @($rules | Where-Object {
            ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::Modify) -or
            ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::Write) -or
            ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::FullControl)
        })
    Write-Check -Id 'G1d-1.11' -Name 'rotate-script-read-only-for-runtime' -Expected 'no Modify/Write/FullControl' `
        -Actual $(if ($writable.Count -eq 0) { 'read/execute only' } else { 'writable' }) -Pass ($writable.Count -eq 0)
} else {
    Write-Check -Id 'G1d-1.11' -Name 'rotate-script-present' -Expected 'pki\rotate.ps1' -Actual 'missing' -Pass $false
}

# 7 — Caddy folder: the approved account and nobody else
if (Test-Path -LiteralPath $p.CaddyDir) {
    $acl = Get-Acl -LiteralPath $p.CaddyDir
    $modify = @($acl.Access | Where-Object {
            ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::Modify) -and
            ($_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -ne 'S-1-5-18') -and
            ($_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -ne 'S-1-5-32-544')
        })
    $sids = ($modify | ForEach-Object { $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value } | Sort-Object -Unique) -join ','
    Write-Check -Id 'G1d-1.12' -Name 'caddy-folder-modify-is-one-account' -Expected ("only " + $runtimeSid) `
        -Actual $(if ($sids) { $sids } else { 'none' }) -Pass ($sids -eq $runtimeSid)
}

# 8 — the gateway's admin API is off: nothing may answer on :2019
$listening = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -eq 2019 })
Write-Check -Id 'G1d-1.13' -Name 'admin-off' -Expected 'no listener on :2019' `
    -Actual $(if ($listening.Count -eq 0) { 'no listener' } else { 'TCP 2019 LISTENING' }) -Pass ($listening.Count -eq 0) `
    -Detail 'with the admin API on, a config change reloads Caddy without the Orchestrator'

# 9 — the Caddyfile does not install our root into Windows, Firefox or Java trust
if (Test-Path -LiteralPath $p.Caddyfile) {
    $text = Get-Content -LiteralPath $p.Caddyfile -Raw
    $hasSkip = $text -match 'skip_install_trust'
    Write-Check -Id 'G1d-1.14' -Name 'skip-install-trust' -Expected 'skip_install_trust present' `
        -Actual $(if ($hasSkip) { 'present' } else { 'absent' }) -Pass $hasSkip

    $caddy = (Get-Command caddy -ErrorAction SilentlyContinue)
    if ($caddy) {
        $adapted = & caddy adapt --config $p.Caddyfile --adapter caddyfile 2>&1 | Out-String
        $installs = $adapted -match '"install_trust"\s*:\s*true'
        Write-Check -Id 'G1d-1.15' -Name 'adapt-shows-no-install-trust' -Expected 'no install_trust:true in the adapted config' `
            -Actual $(if ($installs) { 'install_trust:true present' } else { 'absent' }) -Pass (-not $installs)
    } else {
        Write-Raw -Id 'G1d-1.15' -Name 'adapt' -Text 'caddy not on PATH: run installer\verify\Verify-Caddy.ps1 -CaddyPath <path>'
    }
} else {
    Write-Check -Id 'G1d-1.14' -Name 'caddyfile-present' -Expected 'caddy\Caddyfile' -Actual 'missing' -Pass $false
}

# 10 — the account the app runs as is the account recorded at first run (D16)
Write-Raw -Id 'G1d-1.16' -Name 'sid-capture' -Text 'compare the stored SID with the SID the desktop app reports on a normal (non-elevated) run; install with A and first run with B must store B'

Write-Summary -Gate 'G1d-1'
