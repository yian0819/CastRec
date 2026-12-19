# Windows desktop smoke test. Creates a new isolated data directory under TEMP.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class TestWindowMessages {
    [DllImport("user32.dll", SetLastError=true)]
    public static extern bool PostMessage(IntPtr hWnd, uint message, IntPtr wParam, IntPtr lParam);
}
'@
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$exe = Join-Path $root 'dist\TwitCastingRecorder\CastRec.exe'
$unicode = ([string][char]0x4e2d) + ([string][char]0x6587)
$testRoot = Join-Path ([IO.Path]::GetTempPath()) ('TCR ' + $unicode + ' space ' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot | Out-Null
Write-Output "Isolated GUI test directory: $testRoot"
function Start-TestGui {
    $info = [Diagnostics.ProcessStartInfo]::new($exe)
    $info.UseShellExecute = $false
    $info.WorkingDirectory = $testRoot
    $info.EnvironmentVariables['LOCALAPPDATA'] = $testRoot
    $info.EnvironmentVariables.Remove('PYTHONPATH')
    $info.EnvironmentVariables.Remove('PYTHONHOME')
    $info.EnvironmentVariables.Remove('VIRTUAL_ENV')
    $info.EnvironmentVariables['PATH'] = "$env:SystemRoot\System32;$env:SystemRoot"
    return [Diagnostics.Process]::Start($info)
}
function Find-Window($process, $title) {
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    do {
        if ($process.HasExited) { throw "GUI exited: $($process.ExitCode)" }
        $condition = [Windows.Automation.PropertyCondition]::new(
            [Windows.Automation.AutomationElement]::ProcessIdProperty, $process.Id)
        $windows = [Windows.Automation.AutomationElement]::RootElement.FindAll(
            [Windows.Automation.TreeScope]::Children, $condition)
        foreach ($window in $windows) {
            if ($window.Current.Name -eq $title) { return $window }
            $named = [Windows.Automation.PropertyCondition]::new(
                [Windows.Automation.AutomationElement]::NameProperty, $title)
            $windowType = [Windows.Automation.PropertyCondition]::new(
                [Windows.Automation.AutomationElement]::ControlTypeProperty,
                [Windows.Automation.ControlType]::Window)
            $match = [Windows.Automation.AndCondition]::new($named, $windowType)
            $child = $window.FindFirst([Windows.Automation.TreeScope]::Descendants, $match)
            if ($child) { return $child }
        }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Window not found: $title"
}
function Invoke-Button($window, $name) {
    $condition = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::NameProperty, $name)
    $button = $window.FindFirst([Windows.Automation.TreeScope]::Descendants, $condition)
    if (!$button) { throw "Button not found: $name" }
    $pattern = $button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern)
    $pattern.Invoke()
}
$process = $null
$second = $null
try {
    $process = Start-TestGui
    $main = Find-Window $process 'CastRec'
    Start-Sleep -Seconds 2
    Invoke-Button $main 'Settings'
    $settings = Find-Window $process 'Settings'
    Invoke-Button $settings 'Save'
    $config = Join-Path $testRoot 'TwitCastingRecorder\config.json'
    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    while (!(Test-Path -LiteralPath $config) -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 250
    }
    if (!(Test-Path -LiteralPath $config)) { throw 'Settings were not saved.' }
    $second = Start-TestGui
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    $rejected = $false
    do {
        $condition = [Windows.Automation.PropertyCondition]::new(
            [Windows.Automation.AutomationElement]::ProcessIdProperty, $second.Id)
        $windows = [Windows.Automation.AutomationElement]::RootElement.FindAll(
            [Windows.Automation.TreeScope]::Children, $condition)
        foreach ($window in $windows) {
            $elements = $window.FindAll([Windows.Automation.TreeScope]::Descendants,
                                       [Windows.Automation.Condition]::TrueCondition)
            foreach ($element in $elements) {
                if ($element.Current.Name -like '*Another CastRec instance*') { $rejected = $true }
            }
            if ($rejected) { Invoke-Button $window 'OK'; break }
        }
        if (!$rejected) { Start-Sleep -Milliseconds 250 }
    } while (!$rejected -and [DateTime]::UtcNow -lt $deadline)
    if (!$rejected) { throw 'Second instance was not explicitly rejected.' }
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 500
        $second.Refresh()
        if (!$second.HasExited) {
            $window = Find-Window $second 'CastRec'
            $handle = [IntPtr]::new($window.Current.NativeWindowHandle)
            if ($handle -ne [IntPtr]::Zero) {
                $null = [TestWindowMessages]::PostMessage($handle, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
            }
        }
    } while (!$second.WaitForExit(500) -and [DateTime]::UtcNow -lt $deadline)
    if (!$second.HasExited) { throw 'Second GUI did not close.' }
    if (!$process.CloseMainWindow()) { throw 'Could not request window close.' }
    if (!$process.WaitForExit(30000)) { throw 'GUI did not close safely.' }
    if ($process.ExitCode -ne 0) { throw "GUI exit code $($process.ExitCode)" }
    $process.Dispose()
    $process = Start-TestGui
    $main = Find-Window $process 'CastRec'
    Start-Sleep -Seconds 2
    Invoke-Button $main 'Recording history'
    $history = Find-Window $process 'Recording history'
    Invoke-Button $history 'Close'
    $main = Find-Window $process 'CastRec'
    Invoke-Button $main 'Logs'
    $logs = Find-Window $process 'Application logs'
    Invoke-Button $logs 'Close'
    Start-Sleep -Milliseconds 500
    if (!$process.CloseMainWindow()) { throw 'Could not close restarted GUI.' }
    if (!$process.WaitForExit(30000) -or $process.ExitCode -ne 0) { throw 'Restarted GUI did not close.' }
    Write-Output "GUI startup, save, instance rejection, restart, history, logs, and close passed. Isolated data: $testRoot"
} finally {
    if ($second -and !$second.HasExited) {
        $null = $second.CloseMainWindow()
        if (!$second.WaitForExit(5000)) { $second.Kill(); $second.WaitForExit() }
    }
    if ($second) { $second.Dispose() }
    if ($process -and !$process.HasExited) {
        $null = $process.CloseMainWindow()
        if (!$process.WaitForExit(5000)) { $process.Kill(); $process.WaitForExit() }
    }
    if ($process) { $process.Dispose() }
}
