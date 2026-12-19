param([Parameter(Mandatory=$true)][string]$Setup, [string]$TestName = 'm5f1-install-test')
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($TestName -notmatch '^m5f1-install-test(?:-[a-z0-9]+)?$') { throw 'Invalid test name' }
$test = [IO.Path]::GetFullPath((Join-Path (Join-Path $root 'build') $TestName))
$prefix = (Join-Path $root 'build') + [IO.Path]::DirectorySeparatorChar
if (!$test.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -or (Test-Path -LiteralPath $test)) {
    throw 'Test directory must be new and inside the project build directory.'
}
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{C73D82D8-BB29-45DD-AD5D-3F06E3F59F58}_is1'
if (Test-Path -LiteralPath $key) { throw 'An existing installation was detected; test refused.' }
$setupPath = (Resolve-Path -LiteralPath $Setup).Path
New-Item -ItemType Directory $test | Out-Null
$install = Join-Path $test 'program'
$data = Join-Path $test 'user-data'
New-Item -ItemType Directory $data | Out-Null
$sentinel = Join-Path $data 'history-sentinel.txt'
Set-Content -LiteralPath $sentinel -Value 'preserve' -Encoding utf8
foreach ($pass in @('install','upgrade')) {
    $argsList = @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/CURRENTUSER','/NOICONS', "/DIR=`"$install`"")
    $p = Start-Process -FilePath $setupPath -ArgumentList $argsList -Wait -PassThru -WindowStyle Hidden
    if ($p.ExitCode -ne 0 -or !(Test-Path -LiteralPath (Join-Path $install 'CastRec.exe'))) {
        throw "$pass failed, exit $($p.ExitCode)"
    }
    if ((Get-Content -LiteralPath $sentinel -Raw).Trim() -ne 'preserve') { throw 'User data changed' }
    Write-Output "$pass passed"
}
$uninstall = Join-Path $install 'unins000.exe'
if (!(Test-Path -LiteralPath $uninstall)) { throw 'Test uninstaller missing' }
$p = Start-Process -FilePath $uninstall -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART') -Wait -PassThru -WindowStyle Hidden
if ($p.ExitCode -ne 0 -or (Test-Path -LiteralPath (Join-Path $install 'CastRec.exe'))) {
    throw "Uninstall failed, exit $($p.ExitCode)"
}
if ((Get-Content -LiteralPath $sentinel -Raw).Trim() -ne 'preserve') { throw 'User data changed' }
Write-Output 'uninstall passed; separate user data retained'
