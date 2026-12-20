param(
    [Parameter(Mandatory=$true)][string]$ISCC,
    [Parameter(Mandatory=$true)][string]$SourceMaterials,
    [Parameter(Mandatory=$true)][string]$MediaDirectory,
    [Parameter(Mandatory=$true)][string]$FFmpegSource,
    [Parameter(Mandatory=$true)][string]$OutputRoot
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$out = [IO.Path]::GetFullPath($OutputRoot)
$compiler = (Resolve-Path $ISCC).Path
$sources = (Resolve-Path $SourceMaterials).Path
if (Test-Path -LiteralPath $out) { throw 'Choose a new output directory.' }
if ($env:TCR_LOCAL_TEST_BUILD) { throw 'Test builds cannot be packaged.' }
$media = (Resolve-Path $MediaDirectory).Path
$ffsource = (Resolve-Path $FFmpegSource).Path
$sourceHash = (Get-FileHash -LiteralPath $ffsource -Algorithm SHA256).Hash.ToLowerInvariant()
if ($sourceHash -ne 'b6863adde98898f42602017462871b5f6333e65aec803fdd7a6308639c52edf3') { throw 'Unexpected FFmpeg source archive' }
foreach ($name in 'ffmpeg.exe','ffprobe.exe','sha256.json') {
    if (!(Test-Path -LiteralPath (Join-Path $media $name))) { throw "Missing media resource $name" }
}
$manifest = Get-Content -Raw -LiteralPath (Join-Path $media 'sha256.json') | ConvertFrom-Json
foreach ($name in 'ffmpeg','ffprobe') {
    $hash = (Get-FileHash -LiteralPath (Join-Path $media "$name.exe") -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne $manifest.$name) { throw "Invalid media checksum: $name" }
}
New-Item -ItemType Directory -Path $out | Out-Null
$env:TCR_MEDIA_DIR = $media
& (Join-Path $PSScriptRoot 'build_windows.ps1') -OutputRoot $out
if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }
$app = Join-Path $out 'CastRec'
$python = if ($env:TCR_BUILD_PYTHON) { $env:TCR_BUILD_PYTHON } else { Join-Path $root '.venv/Scripts/python.exe' }
& $python (Join-Path $root 'packaging/collect_qt_notices.py') $sources (Join-Path $app 'licenses/qt-upstream')
if ($LASTEXITCODE -ne 0) { throw 'Source notice verification failed.' }
$sourceStage = Join-Path $out 'source-materials'
New-Item -ItemType Directory -Path $sourceStage | Out-Null
Copy-Item -Path (Join-Path $sources '*') -Destination $sourceStage -Recurse
Copy-Item -LiteralPath $ffsource -Destination $sourceStage
Copy-Item -LiteralPath (Join-Path $root 'packaging/build_ffmpeg_minimal.sh') -Destination $sourceStage
Copy-Item -LiteralPath (Join-Path $media 'sha256.json') -Destination (Join-Path $sourceStage 'ffmpeg-binaries.json')
Compress-Archive -Path (Join-Path $sourceStage '*') -DestinationPath (Join-Path $out 'CastRec-Corresponding-Sources.zip')
Copy-Item -LiteralPath (Join-Path $root 'packaging/END_USER_TERMS.txt') -Destination $app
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
