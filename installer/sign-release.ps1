#Requires -Version 5.1
# Run on the Windows signing machine after building the installer.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Fa-f0-9]{40}$')][string]$Thumbprint,
    [Parameter(Mandatory)][ValidatePattern('^https?://')][string]$TimestampUrl
)
$ErrorActionPreference = 'Stop'
$tool = (Get-Command signtool.exe -CommandType Application -ErrorAction Stop).Source
$cert = Get-Item -LiteralPath "Cert:\CurrentUser\My\$Thumbprint"
if (-not $cert.HasPrivateKey -or $cert.NotAfter -le (Get-Date) -or $cert.NotBefore -gt (Get-Date)) {
    throw 'A current code signing certificate with a private key is required.'
}
$source = Join-Path $PSScriptRoot 'SecAgent-Setup.exe'
if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw 'Run build.bat first.' }
$dir = Join-Path $PSScriptRoot ('signed\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $dir | Out-Null
$target = Join-Path $dir 'SecAgent-Setup.exe'
Copy-Item -LiteralPath $source -Destination $target

& $tool sign /s My /sha1 $Thumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $target
if ($LASTEXITCODE -ne 0) { throw 'Signing failed. No archive created.' }
& $tool verify /pa /all /v $target
if ($LASTEXITCODE -ne 0) { throw 'Verification failed. No archive created.' }
$check = Get-AuthenticodeSignature -LiteralPath $target
if ($check.Status -ne 'Valid' -or $check.SignerCertificate.Thumbprint -ne $Thumbprint -or
    $null -eq $check.TimeStamperCertificate) {
    throw 'Invalid signature, unexpected signer or missing timestamp. No archive created.'
}

$zip = Join-Path $dir 'SecAgent-Setup-windows-x64.zip'
$files = @($target, (Join-Path $PSScriptRoot 'README.md'), (Join-Path $PSScriptRoot 'THIRD_PARTY_NOTICES.txt'))
Compress-Archive -LiteralPath $files -DestinationPath $zip -CompressionLevel Optimal
$digest = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLowerInvariant()
Set-Content -LiteralPath (Join-Path $dir 'SHA256SUMS') -Value "$digest  SecAgent-Setup-windows-x64.zip" -Encoding Ascii
Write-Output "Verified and packaged: $zip"
Write-Output "SHA-256: $digest"
