# installer/verify-signature.ps1 - Wave 1 §4: a release installer must be signed.
#
# Usage: powershell -ExecutionPolicy Bypass -File installer\verify-signature.ps1 -Path <exe>
#
# Exit codes: 0 = valid Authenticode signature, 2 = unsigned/invalid/untrusted.
# build-installer.ps1 calls this and FAILS a release build when it is not 0, so
# an unsigned installer can never reach a pharmacy by accident.
param(
    [Parameter(Mandatory = $true)][string]$Path,
    [switch]$Quiet
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $Path)) {
    Write-Error "file not found: $Path"
    exit 2
}

$signature = Get-AuthenticodeSignature -LiteralPath $Path
$status = $signature.Status

if (-not $Quiet) {
    Write-Host "file:       $Path"
    Write-Host "status:     $status"
    if ($signature.SignerCertificate) {
        Write-Host "subject:    $($signature.SignerCertificate.Subject)"
        Write-Host "thumbprint: $($signature.SignerCertificate.Thumbprint)"
        Write-Host "issuer:     $($signature.SignerCertificate.Issuer)"
        Write-Host "valid to:   $($signature.SignerCertificate.NotAfter)"
    } else {
        Write-Host "subject:    (no signer certificate - the file is UNSIGNED)"
    }
    if ($signature.StatusMessage) {
        Write-Host "message:    $($signature.StatusMessage)"
    }
}

if ($status -eq 'Valid') { exit 0 }
exit 2
