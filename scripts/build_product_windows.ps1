param(
    [Parameter(Mandatory=$true)][string]$ISCC,
    [Parameter(Mandatory=$true)][string]$SourceMaterials,
    [Parameter(Mandatory=$true)][string]$OutputRoot
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$out = [IO.Path]::GetFullPath($OutputRoot)
$compiler = (Resolve-Path $ISCC).Path
$sources = (Resolve-Path $SourceMaterials).Path
if (Test-Path -LiteralPath $out) { throw 'Choose a new output directory.' }
if ($env:TCR_LOCAL_TEST_BUILD) { throw 'Test builds cannot be packaged.' }
New-Item -ItemType Directory -Path $out | Out-Null
& (Join-Path $PSScriptRoot 'build_windows.ps1') -OutputRoot $out
if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }
$app = Join-Path $out 'CastRec'
$python = if ($env:TCR_BUILD_PYTHON) { $env:TCR_BUILD_PYTHON } else { Join-Path $root '.venv/Scripts/python.exe' }
& $python (Join-Path $root 'packaging/collect_qt_notices.py') $sources (Join-Path $app 'licenses/qt-upstream')
if ($LASTEXITCODE -ne 0) { throw 'Source notice verification failed.' }
Compress-Archive -Path (Join-Path $sources '*') -DestinationPath (Join-Path $out 'CastRec-Corresponding-Sources.zip')
Copy-Item -LiteralPath (Join-Path $root 'packaging/PRIVACY.md') -Destination $app
Copy-Item -LiteralPath (Join-Path $root 'THIRD_PARTY_NOTICES.md') -Destination $app
Copy-Item -LiteralPath (Join-Path $root 'packaging/SOURCE-MATERIALS.md') -Destination $app
foreach ($name in @('packaging-26.4','setuptools-84.2.1','pyinstaller-6.22.3')) {
    Copy-Item -LiteralPath (Join-Path $root "third_party/notices/$name") -Destination (Join-Path $app 'licenses') -Recurse -Force
}
& $compiler "/DProductRoot=$app" "/DOutputRoot=$out" (Join-Path $root 'packaging/TwitCastingRecorder.iss')
if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed.' }
Compress-Archive -LiteralPath $app -DestinationPath (Join-Path $out 'CastRec-Portable-x64.zip') -CompressionLevel Optimal
Get-ChildItem -LiteralPath $out -File | Where-Object { $_.Extension -in '.exe','.zip' } | Sort-Object Name | ForEach-Object {
    $hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $($_.Name)"
} | Set-Content -LiteralPath (Join-Path $out 'SHA256SUMS.txt') -Encoding ascii
Write-Output "Artifacts: $out"
