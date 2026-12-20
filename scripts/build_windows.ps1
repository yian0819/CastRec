param([string]$OutputRoot = '')
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = if ($env:TCR_BUILD_PYTHON) { $env:TCR_BUILD_PYTHON } else { Join-Path $root '.venv\Scripts\python.exe' }
if (!$OutputRoot) { $OutputRoot = Join-Path $root 'dist\m5-f' }
$OutputRoot = [System.IO.Path]::GetFullPath($OutputRoot)
$destination = Join-Path $OutputRoot 'CastRec'
if (!(Test-Path -LiteralPath $python)) { throw 'Project .venv Python is required.' }
if (Test-Path -LiteralPath $destination) { throw "Delivery directory already exists: $destination. Move it yourself before rebuilding." }
& $python -c "import sys, struct, PyInstaller; assert sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8"
if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 x64 and PyInstaller are required.' }
$work = Join-Path $root ('build\m5f-' + [guid]::NewGuid().ToString('N'))
Push-Location $root
try {
    & $python -m PyInstaller --distpath $OutputRoot --workpath $work (Join-Path $root 'packaging\TwitCastingRecorder.spec')
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
    & $python (Join-Path $root 'packaging\stamp_version.py') $destination
    if ($LASTEXITCODE -ne 0) { throw 'Version stamping failed.' }
    & $python (Join-Path $root 'packaging\collect_licenses.py') $destination
    if ($LASTEXITCODE -ne 0) { throw 'License collection failed.' }
    Copy-Item -LiteralPath (Join-Path $root 'packaging\USER_GUIDE.md') -Destination $destination
    Copy-Item -LiteralPath (Join-Path $root 'packaging\THIRD_PARTY.md') -Destination $destination
} finally { Pop-Location }
Write-Output "Delivery: $destination"
