param(
    [Parameter(Mandatory=$true)][string]$CandidateSetup
)
$ErrorActionPreference = 'Stop'
$key = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{C73D82D8-BB29-45DD-AD5D-3F06E3F59F58}_is1'
foreach ($hive in @('HKCU:', 'HKLM:', 'HKLM:\Software\WOW6432Node')) {
    $registryPath = if ($hive -like '*WOW6432Node') {
        $hive + '\Microsoft\Windows\CurrentVersion\Uninstall\{C73D82D8-BB29-45DD-AD5D-3F06E3F59F58}_is1'
    } else { $hive + '\' + $key }
    if (Test-Path -LiteralPath $registryPath) { throw 'Existing installation detected; test skipped' }
}
if (Get-Process -Name 'TwitCastingRecorder*' -ErrorAction SilentlyContinue) {
    throw 'Recorder is running; test skipped'
}
$root = Join-Path (Resolve-Path 'build').Path ('m5i-install-check-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $root | Out-Null
$install = Join-Path $root 'program'
$data = Join-Path $root 'user-data'
New-Item -ItemType Directory -Path $data | Out-Null
$sentinel = Join-Path $data 'recording-sentinel.txt'
[IO.File]::WriteAllText($sentinel, 'isolated user data')
$old = (Resolve-Path 'dist/m5-h4-delivery/TwitCastingRecorder-Setup-x64.exe').Path
$new = (Resolve-Path $CandidateSetup).Path
$iteration = 0
foreach ($setup in @($old, $new)) {
    $iteration++
    $log = Join-Path $root ("setup-" + $iteration + ".log")
    $argsList = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
                  '/NOICONS', '/CURRENTUSER', ('/DIR="' + $install + '"'), ('/LOG="' + $log + '"'))
    $process = Start-Process -FilePath $setup -ArgumentList $argsList -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw "Setup failed with exit $($process.ExitCode)" }
    if (!(Test-Path -LiteralPath (Join-Path $install 'TwitCastingRecorder.exe'))) { throw 'Missing installed GUI' }
    if ([IO.File]::ReadAllText($sentinel) -ne 'isolated user data') { throw 'Sentinel changed during setup' }
    Write-Output "Setup succeeded: $setup"
}
$uninstaller = Join-Path $install 'unins000.exe'
if (!(Test-Path -LiteralPath $uninstaller)) { throw 'Uninstaller missing' }
$process = Start-Process -FilePath $uninstaller -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART') -WindowStyle Hidden -Wait -PassThru
if ($process.ExitCode -ne 0) { throw "Uninstall failed with exit $($process.ExitCode)" }
if ([IO.File]::ReadAllText($sentinel) -ne 'isolated user data') { throw 'Sentinel changed during uninstall' }
if (Test-Path -LiteralPath (Join-Path $install 'TwitCastingRecorder.exe')) { throw 'GUI remains after uninstall' }
Write-Output "Upgrade and uninstall passed; isolated evidence: $root"
