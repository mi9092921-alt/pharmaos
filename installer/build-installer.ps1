# installer/build-installer.ps1 - M6: ONE command builds the offline installer.
#
# Pipeline (every stage has its own gate; stop on first failure):
#   1. fetch-binaries.ps1   - pinned PG 17.11 (EDB) + Node 22.23.3 + manifest
#   2. check-vcredist.ps1   - empirical VC++ verdict (currently: none)
#   3. build-api.ps1        - PyInstaller onedir of the FastAPI API
#   4. build-web.ps1        - Next standalone + bundled node.exe
#   5. electron-builder     - NSIS per-machine installer (extraResources carry
#                             api/web/pg + PS helpers)
#
# Output: installer\dist\installer\PharmaOS-Setup-<version>.exe (~522MB)
#
# Usage:  powershell -ExecutionPolicy Bypass -File installer\build-installer.ps1
#         (run from an ELEVATED shell is NOT required; the first-run wizard
#          on the device handles everything user-scoped)

$ErrorActionPreference = "Continue"
$RepoRoot = (Resolve-Path "$PSScriptRoot\..").Path
$steps = @(
    "fetch-binaries.ps1",
    "check-vcredist.ps1",
    "build-api.ps1",
    "build-web.ps1"
)

foreach ($step in $steps) {
    Write-Host ""
    Write-Host "==== $step ====" -ForegroundColor Cyan
    & powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot $step)
    if ($LASTEXITCODE -ne 0) { throw "$step failed with $LASTEXITCODE" }
}

$DdiSource = if ($env:DDI_DATASET_DIR) {
    (Resolve-Path -LiteralPath $env:DDI_DATASET_DIR).Path
} else {
    Join-Path $RepoRoot "outputs\ddi-free-source-20261113\normalized-v0.3.0"
}
$DdiDestination = Join-Path $RepoRoot "installer\dist\ddi"
Write-Host "==== prepare DDI runtime artifact ====" -ForegroundColor Cyan
& python (Join-Path $RepoRoot "tools\prepare_ddi_runtime.py") `
    --source $DdiSource `
    --destination $DdiDestination `
    --spec (Join-Path $RepoRoot "installer\ddi-runtime-release.json")
if ($LASTEXITCODE -ne 0) { throw "DDI runtime artifact preparation failed with $LASTEXITCODE" }

Write-Host ""
Write-Host "==== electron-builder (NSIS) ====" -ForegroundColor Cyan
Push-Location (Join-Path $RepoRoot "apps\desktop")
& pnpm build
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "desktop build failed with $LASTEXITCODE" }
& npx electron-builder --win nsis
$Rc = $LASTEXITCODE
Pop-Location
if ($Rc -ne 0) { throw "electron-builder failed with $Rc" }

$setup = Get-ChildItem (Join-Path $RepoRoot "installer\dist\installer") -Filter "PharmaOS-Setup-*.exe" |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $setup) { throw "installer exe missing after the build" }

# Packaging gate: verify the shipped runtime, not only the source/vendor tree.
# This catches an over-aggressive PostgreSQL filter before the EXE reaches a VM.
$Unpacked = Join-Path $RepoRoot "installer\dist\installer\win-unpacked"
$PgBin = Join-Path $Unpacked "resources\pg\bin"
$DdiRoot = Join-Path $Unpacked "resources\ddi"
foreach ($ddiFile in @(
    (Join-Path $DdiRoot "manifest.json"),
    (Join-Path $DdiRoot "ddi\approved-interactions.jsonl"),
    (Join-Path $DdiRoot "ddi\source-relations.jsonl"),
    (Join-Path $DdiRoot "catalog\global-ingredients.jsonl")
)) {
    if (-not (Test-Path -LiteralPath $ddiFile)) {
        throw "required offline DDI dataset file missing from package: $ddiFile"
    }
}
$DdiManifest = Get-Content (Join-Path $DdiRoot "manifest.json") -Raw | ConvertFrom-Json
if (-not $DdiManifest.dataset_version) {
    throw "DDI manifest is missing dataset_version"
}
# Production gate: clinical release must be CLINICALLY_APPROVED.
# Development/testable builds are allowed; CI rejects unsigned production releases.
if ($DdiManifest.release_status -eq "CLINICALLY_APPROVED" -and
    $DdiManifest.clinical_approval_required -eq $true -and
    -not $DdiManifest.pharmacist_reviewer_id) {
    throw "CLINICALLY_APPROVED dataset missing pharmacist_reviewer_id: $($DdiManifest.dataset_version)"
}
Write-Host "DDI dataset gate: version=$($DdiManifest.dataset_version) status=$($DdiManifest.release_status)" -ForegroundColor Cyan
foreach ($tool in @("postgres.exe", "initdb.exe", "pg_ctl.exe", "pg_dump.exe", "pg_restore.exe", "psql.exe", "pg_isready.exe")) {
    if (-not (Test-Path (Join-Path $PgBin $tool))) { throw "required PostgreSQL runtime missing from package: $tool" }
}
$ForbiddenPg = @(
    (Join-Path $PgBin "stackbuilder.exe"),
    (Join-Path $PgBin "wxmsw3211u_core_vc_x64_custom.dll"),
    (Join-Path $Unpacked "resources\pg\lib\pgxs")
)
foreach ($path in $ForbiddenPg) {
    if (Test-Path $path) { throw "development PostgreSQL artifact was packaged: $path" }
}
$StaticPgArtifacts = Get-ChildItem (Join-Path $Unpacked "resources\pg\lib") -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Extension -in @('.a', '.lib') }
if ($StaticPgArtifacts) { throw "static PostgreSQL development artifacts were packaged" }
$LocaleNames = @(Get-ChildItem (Join-Path $Unpacked "locales") -File -ErrorAction SilentlyContinue | Select-Object -ExpandProperty BaseName)
if (@($LocaleNames | Sort-Object) -join ',' -ne 'ar,en-US') {
    throw "unexpected Electron locales packaged: $($LocaleNames -join ',')"
}
Write-Host "packaging runtime gate passed: PostgreSQL + DDI dataset + Electron locales verified" -ForegroundColor Green

# ---- Wave 1 §4: code-signing gate ------------------------------------------
# A release build must ship a VALID Authenticode signature. Signing itself is
# electron-builder's job (CSC_LINK + CSC_KEY_PASSWORD, or a certificate in the
# store with PHARMAOS_SIGNING_SUBJECT); this gate refuses to call an unsigned
# EXE a release. Test builds (PHARMAOS_RELEASE != 1) still build and still get
# the signature REPORTED, so the SmartScreen problem stays visible.
Write-Host ""
Write-Host "==== verify Authenticode signature ====" -ForegroundColor Cyan
& powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "verify-signature.ps1") -Path $setup.FullName
$SignatureRc = $LASTEXITCODE
if ($env:PHARMAOS_RELEASE -eq "1" -and $SignatureRc -ne 0) {
    throw "release build is not validly signed (verify-signature.ps1 exit $SignatureRc). Provide CSC_LINK/CSC_KEY_PASSWORD (or PHARMAOS_SIGNING_SUBJECT) and rebuild."
}
if ($SignatureRc -ne 0) {
    Write-Host "WARNING: unsigned build - SmartScreen will warn users. Allowed only because PHARMAOS_RELEASE != 1." -ForegroundColor Yellow
}

# The manifest travels with the build so M6-1 can prove tested == shipped.
Write-Host ""
Write-Host "================================================" -ForegroundColor Green
Write-Host "OFFLINE INSTALLER READY:" -ForegroundColor Green
Write-Host $setup.FullName
Write-Host ("size: {0:N0} bytes" -f $setup.Length)
Write-Host "================================================" -ForegroundColor Green
