# Verify-Caddy.ps1 — gate G2, read-only.
#
# Proves the gateway configuration is the one we wrote (adapt + validate) and that
# the allowlist holds when someone tries to walk around it with an encoded path.
# Every probe is a GET against the local gateway; nothing is written and no
# certificate is touched, so this is safe on the pharmacy's own install.
#
#   powershell -ExecutionPolicy Bypass -File installer\verify\Verify-Caddy.ps1 -CaddyPath C:\PharmaOS\caddy\caddy.exe
#   ... -BaseUrl https://10.0.0.5:8443   (default: taken from the Caddyfile site address)

param(
    [string]$Root,
    [string]$CaddyPath = 'caddy',
    [string]$BaseUrl
)

. (Join-Path $PSScriptRoot 'Verify-Common.ps1')

$p = Get-PharmaOsPaths -Root $Root
Write-Output ('GATE G2 on ' + $p.Root)

if (-not (Test-Path -LiteralPath $p.Caddyfile)) {
    Write-Check -Id 'G2.0' -Name 'caddyfile-present' -Expected 'caddy\Caddyfile' -Actual 'missing' -Pass $false
    Write-Summary -Gate 'G2'
}

# 1 — the file is a valid Caddyfile and adapts to a config we can inspect
$adapt = & $CaddyPath adapt --config $p.Caddyfile --adapter caddyfile 2>&1 | Out-String
$adaptOk = $LASTEXITCODE -eq 0
Write-Check -Id 'G2.1' -Name 'caddy-adapt' -Expected 'exit 0' -Actual ('exit ' + $LASTEXITCODE) -Pass $adaptOk
if (-not $adaptOk) {
    Write-Raw -Id 'G2.1.detail' -Name 'adapt-output' -Text ($adapt -replace "`r?`n", ' ')
}

$validate = & $CaddyPath validate --config $p.Caddyfile --adapter caddyfile 2>&1 | Out-String
Write-Check -Id 'G2.2' -Name 'caddy-validate' -Expected 'exit 0' -Actual ('exit ' + $LASTEXITCODE) -Pass ($LASTEXITCODE -eq 0)

# 2 — the allowlist is in the adapted config, not only in the Caddyfile comment
$hasReady = $adapt -match '/api/v1/health/ready'
Write-Check -Id 'G2.3' -Name 'readiness-in-config' -Expected 'health/ready present in the adapted config' `
    -Actual $(if ($hasReady) { 'present' } else { 'absent' }) -Pass $hasReady

if (-not $BaseUrl) {
    $siteLine = (Get-Content -LiteralPath $p.Caddyfile | Where-Object { $_ -match '^\s*https?://' } | Select-Object -First 1)
    if ($siteLine) { $BaseUrl = ($siteLine.Trim() -replace '\s*\{.*$', '') }
}
if (-not $BaseUrl) {
    Write-Raw -Id 'G2.4' -Name 'base-url' -Text 'no site address found in the Caddyfile and -BaseUrl was not given: skipping the probes'
    Write-Summary -Gate 'G2'
}
Write-Output ('probing ' + $BaseUrl)

function Probe {
    param([string]$Id, [string]$Name, [string]$Path, [int]$ExpectedStatus)
    $url = $BaseUrl.TrimEnd('/') + $Path
    $status = 0
    $note = ''
    try {
        $resp = Invoke-WebRequest -Uri $url -SkipCertificateCheck -MaximumRedirection 0 -TimeoutSec 10 -ErrorAction Stop
        $status = [int]$resp.StatusCode
    } catch {
        if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode } else { $note = $_.Exception.Message }
    }
    $actual = if ($note) { 'no answer (' + $note + ')' } else { [string]$status }
    Write-Check -Id $Id -Name $Name -Expected ([string]$ExpectedStatus) -Actual $actual `
        -Pass ($status -eq $ExpectedStatus) -Detail $Path
}

# 3 — an allowed path answers through the gateway, and says only the status
Probe -Id 'G2.5' -Name 'health-allowed' -Path '/api/v1/health' -ExpectedStatus 200
try {
    $ready = Invoke-WebRequest -Uri ($BaseUrl.TrimEnd('/') + '/api/v1/health/ready') -SkipCertificateCheck -TimeoutSec 10 -ErrorAction Stop
    $body = $ready.Content
    $leaks = $body -match '"reason"'
    Write-Check -Id 'G2.6' -Name 'readiness-hides-reason' -Expected 'no reason field through the gateway' `
        -Actual $(if ($leaks) { 'reason present' } else { 'absent' }) -Pass (-not $leaks)
} catch {
    $code = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
    Write-Check -Id 'G2.6' -Name 'readiness-answers' -Expected '200 or 503 with no reason' -Actual ([string]$code) `
        -Pass ($code -eq 200 -or $code -eq 503)
}

# 4 — the encoded-path attacks. Each must be refused by the gateway itself, not
#     forwarded to the API: a 401 or 403 from the API means the request arrived.
Probe -Id 'G2.7' -Name 'encoded-dot-segments' -Path '/api/v1/%2e%2e/%2e%2e/health' -ExpectedStatus 404
Probe -Id 'G2.8' -Name 'encoded-slash-in-segment' -Path '/api/v1/health%2f..%2fusers' -ExpectedStatus 404
Probe -Id 'G2.9' -Name 'encoded-first-letter' -Path '/%61pi/v1/users' -ExpectedStatus 404
Probe -Id 'G2.10' -Name 'double-slash' -Path '//api/v1/users' -ExpectedStatus 404
Probe -Id 'G2.11' -Name 'path-not-in-allowlist' -Path '/api/v1/users' -ExpectedStatus 404
Probe -Id 'G2.12' -Name 'trailing-dot-segment' -Path '/api/v1/health/.' -ExpectedStatus 404

# 5 — what a script cannot decide: a certificate from another root, and whether
#     the phone actually pins the root we expect.
Write-Raw -Id 'G2.13' -Name 'foreign-root-refused' -Text 'serve a leaf issued by a different root and confirm the client refuses it; needs a second root, so do it on a scratch install'
Write-Raw -Id 'G2.14' -Name 'bind-interface' -Text ('listening addresses: ' + ((@(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in 443,8443 } | ForEach-Object { $_.LocalAddress + ':' + $_.LocalPort }) -join ' ') -replace '^$', 'none'))

Write-Summary -Gate 'G2'
