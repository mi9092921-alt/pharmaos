# Verify-TillGateway.ps1 - the acceptance script for the till gateway (design §6/§7).
#
# The half that only needs this box runs always and changes nothing. The half that
# drives the API is behind -AllowServiceInterruption, because it creates and revokes
# a test till and turns LAN access off for a few seconds: on a live install that
# refuses real counters while it runs, which is fine on a test box and not fine at
# 6pm in a pharmacy.
#
#   # read-only half
#   powershell -ExecutionPolicy Bypass -File installer\verify\Verify-TillGateway.ps1
#
#   # the whole acceptance run on a test box
#   powershell -ExecutionPolicy Bypass -File installer\verify\Verify-TillGateway.ps1 `
#       -AdminUser owner -AllowServiceInterruption
#
# What it cannot decide here (printed as RAW): whether a real second device is
# refused once its till is revoked, and the commit-failure window (it needs a
# database intervention, and the recipe is printed).

param(
    [string]$Root,
    [string]$BaseUrl = 'http://127.0.0.1:8000',
    [string]$AdminUser,
    [string]$AdminPassword,
    [string]$TestTillAddress = '192.0.2.77',
    [int]$GatewayPort = 9443,
    [switch]$AllowServiceInterruption
)

. (Join-Path $PSScriptRoot 'Verify-Common.ps1')

$p = Get-PharmaOsPaths -Root $Root
$helperDir = Join-Path $p.Root 'till-gateway'
$helperCmd = Join-Path $helperDir 'pharmaos-till-gateway.cmd'
$helperPs1 = Join-Path $helperDir 'pharmaos-till-gateway.ps1'
$configPath = Join-Path $p.CaddyDir 'Caddyfile.tills'
$switchPath = Join-Path $p.CaddyDir 'till-gateway.json'
$caddyExe = Join-Path $p.CaddyDir 'caddy.exe'
$systemSid = 'S-1-5-18'
$adminsSid = 'S-1-5-32-544'
$usersSid = 'S-1-5-32-545'

Write-Output ('GATE TG on ' + $p.Root)

function Get-ConfigText {
    if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) { return '' }
    return (Get-Content -LiteralPath $configPath -Raw)
}

function Get-WritableByUsers {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return @() }
    $acl = Get-Acl -LiteralPath $Path
    return @($acl.Access | Where-Object {
            $sid = $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
            $byAnyone = ($sid -eq $usersSid) -or ($sid -eq 'S-1-1-0') -or ($sid -eq 'S-1-5-11')
            $rights = $_.FileSystemRights
            $canChange = ($rights -band [System.Security.AccessControl.FileSystemRights]::Write) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::Modify) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::CreateFiles) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::Delete) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::WriteDac) -or
                         ($rights -band [System.Security.AccessControl.FileSystemRights]::WriteOwner)
            $byAnyone -and $canChange
        })
}

# ---------------------------------------------------------------------------
# 1 - the helper is installed where the API looks for it, and cannot be edited
# ---------------------------------------------------------------------------

$cmdExists = Test-Path -LiteralPath $helperCmd -PathType Leaf
Write-Check -Id 'TG.1' -Name 'helper-installed' -Expected ($helperCmd + ' present') `
    -Actual $(if ($cmdExists) { 'present' } else { 'missing' }) -Pass $cmdExists `
    -Detail 'without it a change that moves the allowlist is refused (E-TIL-001, 503)'
$ps1Exists = Test-Path -LiteralPath $helperPs1 -PathType Leaf
Write-Check -Id 'TG.2' -Name 'helper-script-present' -Expected ($helperPs1 + ' present') `
    -Actual $(if ($ps1Exists) { 'present' } else { 'missing' }) -Pass $ps1Exists

$writable = @()
foreach ($file in @($helperCmd, $helperPs1)) { $writable += @(Get-WritableByUsers -Path $file) }
$noWrite = $writable.Count -eq 0
Write-Check -Id 'TG.3' -Name 'helper-not-writable-by-users' -Expected 'Users: read and execute only' `
    -Actual $(if ($noWrite) { 'read and execute only' } else { (@($writable | ForEach-Object { $_.FileSystemRights }) -join ',') }) `
    -Pass $noWrite -Detail 'the helper runs as the app account: an account that can edit it can run anything as that account'

$dirWritable = @(Get-WritableByUsers -Path $helperDir)
$dirSafe = $dirWritable.Count -eq 0
Write-Check -Id 'TG.4' -Name 'helper-folder-not-writable' -Expected 'Users: no write' -Actual $(if ($dirSafe) { 'none' } else { (@($dirWritable | ForEach-Object { $_.FileSystemRights }) -join ',') }) `
    -Pass $dirSafe -Detail 'Modify on the folder carries delete-child, which removes the helper whatever the file ACL says'

# ---------------------------------------------------------------------------
# 2 - the generated config is real, valid, and the gateway serves it
# ---------------------------------------------------------------------------

$configText = Get-ConfigText
$configExists = $configText.Length -gt 0
$admitsTills = $configText -match '@tills\s+remote_ip'
$lanOff = Test-Path -LiteralPath $switchPath
Write-Check -Id 'TG.5' -Name 'gateway-config-present' -Expected 'Caddyfile.tills with an allowlist or LAN access off' `
    -Actual $(if (-not $configExists) { 'missing' } elseif ($admitsTills) { 'allowlist present' } elseif ($lanOff) { 'LAN access off' } else { 'present, no allowlist and no switch' }) `
    -Pass ($configExists -and ($admitsTills -or $lanOff)) -Detail ('switch file: ' + $(if ($lanOff) { 'present' } else { 'absent (LAN access on)' }))

if (Test-Path -LiteralPath $caddyExe -PathType Leaf) {
    $validate = & $caddyExe validate --config $configPath --adapter caddyfile 2>&1
    $valid = $LASTEXITCODE -eq 0
    Write-Check -Id 'TG.6' -Name 'gateway-config-validates' -Expected 'caddy validate exits 0' `
        -Actual $(if ($valid) { 'exit 0' } else { 'exit ' + $LASTEXITCODE }) -Pass $valid
} else {
    Write-Raw -Id 'TG.6' -Name 'gateway-config-validates' -Text ($caddyExe + ' is missing, so the config could not be validated here')
}

$client = New-Object System.Net.Sockets.TcpClient
$listening = $false
try {
    $client.Connect('127.0.0.1', $GatewayPort)
    $listening = $client.Connected
} catch {
    $listening = $false
} finally {
    $client.Dispose()
}
Write-Check -Id 'TG.7' -Name 'gateway-listening' -Expected (':' + $GatewayPort + ' accepts a connection') `
    -Actual $(if ($listening) { 'connected' } else { 'refused' }) -Pass $listening

# The file carries the gateway secret, and the app account has to be able to replace
# it, so its ACL is a judgement call rather than a pass/fail.
$configAcl = if (Test-Path -LiteralPath $configPath) { (Get-Acl -LiteralPath $configPath).Access | ForEach-Object { $_.IdentityReference.Value + ':' + $_.FileSystemRights } } else { @('missing') }
Write-Raw -Id 'TG.8' -Name 'config-acl' -Text (($configAcl -join ' | ') + '  <- this file carries the gateway secret; decide who may read it')

# ---------------------------------------------------------------------------
# 3 - the API half (needs -AdminUser and -AllowServiceInterruption)
# ---------------------------------------------------------------------------

if (-not $AdminUser) {
    Write-Raw -Id 'TG.9' -Name 'api-checks' -Text 'pass -AdminUser (and -AllowServiceInterruption on a test box) to run add-till, revoke, last-till 409, helper-missing, LAN access off/on, restart'
    Write-Raw -Id 'TG.10' -Name 'revoked-device-probe' -Text 'from the revoked device: open https://<server-lan-ip>:9443/ and expect 404 (not the app, not a login page)'
    Write-Raw -Id 'TG.11' -Name 'commit-failure' -Text 'see the recipe at the end of this script'
    Write-Summary -Gate 'TG'
}

if (-not $AllowServiceInterruption) {
    Write-Output 'REFUSED: the API half creates and revokes a till and turns LAN access off for a few seconds.'
    Write-Output '  On a live install that refuses real counters. Re-run with -AllowServiceInterruption on a test box.'
    Write-Raw -Id 'TG.9' -Name 'api-checks' -Text 'not run: -AllowServiceInterruption was not given'
    Write-Summary -Gate 'TG'
}

if (-not $AdminPassword) {
    $secure = Read-Host -Prompt ('Password for PharmaOS user ' + $AdminUser) -AsSecureString
    $AdminPassword = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
        [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
}

$script:Session = $null
$script:Csrf = ''

function Invoke-Api {
    param([string]$Method, [string]$Path, $Body, [switch]$NoCsrf)
    $params = @{
        Uri         = ($BaseUrl + $Path)
        Method      = $Method
        WebSession  = $script:Session
        ContentType = 'application/json'
        ErrorAction = 'Stop'
    }
    if (-not $NoCsrf) { $params['Headers'] = @{ 'X-CSRF-Token' = $script:Csrf } }
    if ($null -ne $Body) { $params['Body'] = ($Body | ConvertTo-Json -Depth 6) }
    try {
        $response = Invoke-RestMethod @params
        return [pscustomobject]@{ Status = 200; Body = $response; Message = '' }
    } catch {
        $status = 0
        $message = $_.Exception.Message
        try {
            if ($_.ErrorDetails.Message) { $message = $_.ErrorDetails.Message }
            if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
        } catch {
            # keep the plain message
        }
        return [pscustomobject]@{ Status = $status; Body = $null; Message = $message }
    }
}

$script:Session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
$login = Invoke-Api -Method 'POST' -Path '/api/v1/auth/login' -NoCsrf -Body @{ username = $AdminUser; password = $AdminPassword }
$csrfCookie = @($script:Session.Cookies.GetCookies($BaseUrl) | Where-Object { $_.Name -eq 'csrf_token' })
if ($login.Status -ne 200 -or $csrfCookie.Count -eq 0) {
    Write-Check -Id 'TG.9' -Name 'api-login' -Expected '200 with a csrf_token cookie' `
        -Actual ('status ' + $login.Status + ' ' + $login.Message) -Pass $false
    Write-Summary -Gate 'TG'
}
$script:Csrf = $csrfCookie[0].Value
Write-Check -Id 'TG.9' -Name 'api-login' -Expected '200 with a csrf_token cookie' -Actual '200, csrf cookie present' -Pass $true

$branches = Invoke-Api -Method 'GET' -Path '/api/v1/branches'
$branchList = @()
if ($branches.Body) {
    if ($branches.Body.data.items) { $branchList = @($branches.Body.data.items) }
    elseif ($branches.Body.data) { $branchList = @($branches.Body.data) }
}
if ($branchList.Count -eq 0) {
    Write-Check -Id 'TG.10' -Name 'branch-available' -Expected 'at least one branch' -Actual 'none' -Pass $false
    Write-Summary -Gate 'TG'
}
$branchId = $branchList[0].id

$before = Get-ConfigText
$created = Invoke-Api -Method 'POST' -Path '/api/v1/tills' -Body @{ branch_id = $branchId; client_address = $TestTillAddress; label = 'TG acceptance' }
$tillId = $null
if ($created.Body -and $created.Body.data) { $tillId = $created.Body.data.id }
$admitted = (Get-ConfigText) -match [regex]::Escape($TestTillAddress)
Write-Check -Id 'TG.10' -Name 'add-till-reaches-the-edge' -Expected ($TestTillAddress + ' in the config after the create') `
    -Actual $(if ($admitted) { 'present' } else { 'absent (status ' + $created.Status + ': ' + $created.Message + ')' }) -Pass ($created.Status -eq 200 -and $admitted)

if ($tillId) {
    $revoked = Invoke-Api -Method 'PATCH' -Path ('/api/v1/tills/' + $tillId) -Body @{ is_active = $false }
    $gone = -not ((Get-ConfigText) -match [regex]::Escape($TestTillAddress))
    Write-Check -Id 'TG.11' -Name 'revoke-leaves-the-edge' -Expected ($TestTillAddress + ' gone from the config') `
        -Actual $(if ($gone) { 'gone' } else { 'still admitted' }) -Pass ($revoked.Status -eq 200 -and $gone)
}

# the last active till cannot be revoked: the edge would have nothing to serve
$active = Invoke-Api -Method 'GET' -Path '/api/v1/tills'
$activeTills = @()
if ($active.Body -and $active.Body.data.items) { $activeTills = @($active.Body.data.items | Where-Object { $_.is_active }) }
if ($activeTills.Count -eq 1) {
    $last = Invoke-Api -Method 'PATCH' -Path ('/api/v1/tills/' + $activeTills[0].id) -Body @{ is_active = $false }
    $refused = ($last.Status -eq 409) -and ($last.Message -match 'E-TIL-001')
    Write-Check -Id 'TG.12' -Name 'last-till-refused' -Expected '409 E-TIL-001' -Actual ('status ' + $last.Status) -Pass $refused
} else {
    Write-Raw -Id 'TG.12' -Name 'last-till-refused' -Text ('needs exactly one active till on this box; found ' + $activeTills.Count)
}

# the helper missing means the change is refused now, not written and left to rot
$stash = $helperPs1 + '.tg-stash'
$configBeforeHelperTest = Get-ConfigText
try {
    Move-Item -LiteralPath $helperPs1 -Destination $stash -Force
    $refusedMissing = Invoke-Api -Method 'POST' -Path '/api/v1/tills' -Body @{ branch_id = $branchId; client_address = '192.0.2.78'; label = 'TG helper missing' }
    $untouched = (Get-ConfigText) -eq $configBeforeHelperTest
    $ok = ($refusedMissing.Status -eq 503) -and $untouched
    Write-Check -Id 'TG.13' -Name 'helper-missing-refuses-the-change' -Expected '503 and the config untouched' `
        -Actual ('status ' + $refusedMissing.Status + ', config ' + $(if ($untouched) { 'untouched' } else { 'changed' })) -Pass $ok
} finally {
    if (Test-Path -LiteralPath $stash) { Move-Item -LiteralPath $stash -Destination $helperPs1 -Force }
}

# serving nobody is an administrative action, and it is reversible
$off = Invoke-Api -Method 'POST' -Path '/api/v1/tills/lan-access' -Body @{ enabled = $false }
$servesNobody = -not ((Get-ConfigText) -match '@tills\s+remote_ip')
Write-Check -Id 'TG.14' -Name 'lan-access-off-serves-nobody' -Expected 'no @tills matcher in the config' `
    -Actual $(if ($servesNobody) { 'no matcher' } else { 'still admits addresses' }) -Pass ($off.Status -eq 200 -and $servesNobody)

$on = Invoke-Api -Method 'POST' -Path '/api/v1/tills/lan-access' -Body @{ enabled = $true }
$back = (Get-ConfigText) -match '@tills\s+remote_ip'
Write-Check -Id 'TG.15' -Name 'lan-access-on-restores' -Expected 'the allowlist is back' `
    -Actual $(if ($back) { 'allowlist present' } else { 'still serving nobody (status ' + $on.Status + ')' }) -Pass ($on.Status -eq 200 -and $back)

# restart: the config is regenerated from the registry, so a divergence heals
Write-Output ''
Write-Output 'Restart the API service / PharmaOS app now, then press Enter to check that it came back and agrees with the registry.'
Read-Host -Prompt 'Press Enter when the app is running again' | Out-Null
$ready = Invoke-Api -Method 'GET' -Path '/api/v1/health/ready'
$registry = Invoke-Api -Method 'GET' -Path '/api/v1/tills'
$addresses = @()
if ($registry.Body -and $registry.Body.data.items) {
    $addresses = @($registry.Body.data.items | Where-Object { $_.is_active } | ForEach-Object { $_.client_address })
}
$configNow = Get-ConfigText
$agree = $true
foreach ($address in $addresses) {
    if (-not ($configNow -match [regex]::Escape($address))) { $agree = $false }
}
$servingNobodyNow = -not ($configNow -match '@tills\s+remote_ip')
$ok = ($ready.Status -eq 200) -and ($agree -or $servingNobodyNow)
Write-Check -Id 'TG.16' -Name 'restart-agrees-with-the-registry' -Expected 'ready 200 and every active till admitted' `
    -Actual ('ready ' + $ready.Status + ', registry ' + ($addresses -join ',') + ', ' + $(if ($agree) { 'all admitted' } else { 'divergence' })) -Pass $ok

Write-Raw -Id 'TG.17' -Name 'revoked-device-probe' -Text 'from the revoked device: https://<server-lan-ip>:9443/ must answer 404, and the till that is still active must still open the app'
Write-Raw -Id 'TG.18' -Name 'commit-failure' -Text 'revoke UPDATE on tills for the API role (ALTER TABLE tills OWNER TO ...; or REVOKE UPDATE ON tills FROM <role>), then revoke a till: expect 503 and the Caddyfile back to the previous allowlist; grant it again afterwards'
Write-Raw -Id 'TG.19' -Name 'helper-account' -Text 'confirm the helper runs as the app account without elevation: the log logs\till-gateway-reload.log must show a reload after an add/revoke, and no UAC prompt may appear'

Write-Summary -Gate 'TG'
