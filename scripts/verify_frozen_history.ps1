param([Parameter(Mandatory=$true)][string]$Config)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$exe = Join-Path $root 'dist\TwitCastingRecorder\CastRec.exe'
$start = [Diagnostics.ProcessStartInfo]::new($exe, ('--config "' + $Config + '"'))
$start.UseShellExecute = $false
$start.WorkingDirectory = [IO.Path]::GetDirectoryName($Config)
$start.EnvironmentVariables.Remove('PYTHONPATH')
$start.EnvironmentVariables.Remove('PYTHONHOME')
$start.EnvironmentVariables.Remove('VIRTUAL_ENV')
$process = [Diagnostics.Process]::Start($start)
function Find-Element($name, $windowOnly) {
    $deadline = [DateTime]::UtcNow.AddSeconds(40)
    do {
        if ($process.HasExited) { throw 'GUI exited unexpectedly.' }
        $condition = [Windows.Automation.PropertyCondition]::new(
            [Windows.Automation.AutomationElement]::ProcessIdProperty, $process.Id)
        $windows = [Windows.Automation.AutomationElement]::RootElement.FindAll(
            [Windows.Automation.TreeScope]::Children, $condition)
        foreach ($window in $windows) {
            if ($window.Current.Name -eq $name) { return $window }
            $named = [Windows.Automation.PropertyCondition]::new(
                [Windows.Automation.AutomationElement]::NameProperty, $name)
            $matches = $window.FindAll([Windows.Automation.TreeScope]::Descendants, $named)
            foreach ($item in $matches) {
                if (!$windowOnly -or $item.Current.ControlType -eq [Windows.Automation.ControlType]::Window) {
                    return $item
                }
            }
        }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "UI element not found: $name"
}
function Invoke-Element($element) {
    $element.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
}
try {
    $null = Find-Element 'CastRec' $true
    Start-Sleep -Seconds 2
    Invoke-Element (Find-Element 'Recording history' $false)
    $history = Find-Element 'Recording history' $true
    foreach ($streamer in @('local_0', 'local_1')) {
        $condition = [Windows.Automation.PropertyCondition]::new(
            [Windows.Automation.AutomationElement]::NameProperty, $streamer)
        if (!$history.FindFirst([Windows.Automation.TreeScope]::Descendants, $condition)) {
            throw "History row missing: $streamer"
        }
    }
    Invoke-Element (Find-Element 'Close' $false)
    Start-Sleep -Milliseconds 500
    if (!$process.CloseMainWindow() -or !$process.WaitForExit(30000) -or $process.ExitCode -ne 0) {
        throw 'Restarted GUI did not close safely.'
    }
    Write-Output 'Frozen GUI displayed both persisted recording histories after restart.'
} finally {
    if (!$process.HasExited) {
        $null = $process.CloseMainWindow()
        if (!$process.WaitForExit(5000)) { $process.Kill(); $process.WaitForExit() }
    }
    $process.Dispose()
}
