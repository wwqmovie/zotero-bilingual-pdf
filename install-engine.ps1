# Install the pinned Windows x64 layout engine and English OCR data for this user.
$ErrorActionPreference = 'Stop'
$version = '2.10.2'
# Packaged Windows apps can receive private AppData directories. The user
# profile root is shared with Zotero when opened independently from the desktop.
$engineRoot = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.zotero-bilingual-pdf\engine'
$installDir = Join-Path $engineRoot $version
$runtime = Join-Path $installDir 'pdf2zh\runtime\python.exe'

function Get-VerifiedFile([string]$Url, [string]$Destination, [string]$Hash) {
    if ((Test-Path -LiteralPath $Destination) -and (Get-FileHash -LiteralPath $Destination).Hash -eq $Hash) { return }
    $partial = $Destination + '.' + [Guid]::NewGuid().ToString('N') + '.partial'
    try {
        & curl.exe --fail --silent --show-error --location --retry 2 --connect-timeout 15 --max-time 900 --output $partial $Url
        if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $partial).Hash -ne $Hash) { throw 'Download or SHA-256 verification failed.' }
        Move-Item -LiteralPath $partial -Destination $Destination -Force
    } finally {
        if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial }
    }
}

New-Item -ItemType Directory -Path $engineRoot -Force | Out-Null
if (!(Test-Path -LiteralPath $runtime)) {
    $name = 'pdf2zh-v2.10.2-BabelDOC-v0.7.1-with-assets-win64.zip'
    $archive = Join-Path $env:TEMP $name
    Get-VerifiedFile "https://github.com/PDFMathTranslate-next/PDFMathTranslate-next/releases/download/v2.10.2/$name" $archive '7ac1811b0f82078a86bcce88e185efff75fc55a3752c7f9c015186e5214b3c0b'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $stage = Join-Path $engineRoot ('extract-' + [Guid]::NewGuid().ToString('N'))
    [IO.Compression.ZipFile]::ExtractToDirectory($archive, $stage)
    if (!(Test-Path -LiteralPath (Join-Path $stage 'pdf2zh\runtime\python.exe'))) { throw 'Incomplete engine archive.' }
    if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($stage)) -ne $engineRoot -or [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($installDir)) -ne $engineRoot) { throw 'Unexpected engine directory.' }
    [IO.Directory]::Move($stage, $installDir)
}
$ocr = Join-Path $installDir 'tessdata'
New-Item -ItemType Directory -Path $ocr -Force | Out-Null
Get-VerifiedFile 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd/eng.traineddata' (Join-Path $ocr 'eng.traineddata') '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2'
@'
from pathlib import Path
import site, sys
root = Path(sys.executable).resolve().parent.parent
site.addsitedir(str(root / "site-packages"))
from babeldoc.assets.assets import restore_offline_assets_package
restore_offline_assets_package(root)
'@ | & $runtime -u -
if ($LASTEXITCODE -ne 0) { throw 'The local layout assets could not be initialized.' }
Write-Host "Bilingual PDF engine ready in $installDir"
