#Requires -Version 5.1
<#
.SYNOPSIS
    Prepares the CA certificates needed to reach iss.moex.com from this machine.

.DESCRIPTION
    1. Downloads the Russian Trusted Root CA (Ministry of Digital Development,
       issuer of the current *.moex.com certificate) if it is missing.
    2. Builds the combined CA bundle (certifi + this root) and verifies a real
       request to MOEX ISS using the same interpreter the application uses.

    The script is idempotent: it can be run as many times as needed.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\setup_moex_certs.ps1

.EXAMPLE
    # Check a specific interpreter (for example the global one used by the app)
    powershell -ExecutionPolicy Bypass -File scripts\setup_moex_certs.ps1 `
        -PythonPath "C:\Program Files\Python312\python.exe"
#>
param(
    [string]$PythonPath = ''
)

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$repoRoot = Split-Path -Parent $PSScriptRoot
$certDir = Join-Path $repoRoot 'infrastructure\certs'
$certPath = Join-Path $certDir 'russian_trusted_root_ca.pem'
$sources = @(
    'https://gu-st.ru/content/Other/doc/russiantrustedca.pem',
    'https://gu-st.ru/content/lending/russiantrustedca.pem'
)

if (-not (Test-Path $certDir)) {
    New-Item -ItemType Directory -Path $certDir -Force | Out-Null
}

$needDownload = $true
if (Test-Path $certPath) {
    $blocks = (Select-String -Path $certPath -Pattern 'BEGIN CERTIFICATE' -SimpleMatch).Count
    if ($blocks -ge 2) {
        Write-Host "[1/3] Root CA already present: $certPath"
        $needDownload = $false
    } else {
        Write-Host "[1/3] Existing file looks incomplete ($blocks certificate(s)), re-downloading"
    }
}

if ($needDownload) {
    Write-Host '[1/3] Downloading Russian Trusted Root CA...'
    $downloaded = $false
    foreach ($url in $sources) {
        try {
            Invoke-WebRequest -Uri $url -OutFile $certPath -UseBasicParsing -TimeoutSec 30
            $downloaded = $true
            break
        } catch {
            Write-Host "      failed: $url"
            Write-Host "      reason: $($_.Exception.Message)"
        }
    }
    if (-not $downloaded) {
        throw 'Could not download the root CA. Copy infrastructure\certs\russian_trusted_root_ca.pem manually and run the script again.'
    }
    Write-Host "      saved: $certPath"
}

if (-not $PythonPath) {
    $venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'
    if (Test-Path $venvPython) {
        $PythonPath = $venvPython
    } else {
        $PythonPath = 'python'
    }
}
Write-Host "[2/3] Python interpreter: $PythonPath"

& $PythonPath (Join-Path $PSScriptRoot 'check_moex_tls.py')
if ($LASTEXITCODE -ne 0) {
    throw "TLS check failed (exit code $LASTEXITCODE). See the output above."
}

Write-Host '[3/3] Done.'
Write-Host ''
Write-Host 'If the application runs under a different interpreter, verify it explicitly:'
Write-Host '  powershell -ExecutionPolicy Bypass -File scripts\setup_moex_certs.ps1 -PythonPath "<path>\python.exe"'
