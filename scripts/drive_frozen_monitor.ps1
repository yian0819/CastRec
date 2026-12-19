param([Parameter(Mandatory=$true)][int]$ProcessId,
      [Parameter(Mandatory=$true)][string]$CloseMarker)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class TestGuiClose {
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
}
'@
$deadline = [DateTime]::UtcNow.AddSeconds(60)
$window = $null
$button = $null
do {
    $condition = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::ProcessIdProperty, $ProcessId)
    $windows = [Windows.Automation.AutomationElement]::RootElement.FindAll(
        [Windows.Automation.TreeScope]::Children, $condition)
    $named = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::NameProperty, 'Start monitoring')
    foreach ($candidate in $windows) {
        $button = $candidate.FindFirst([Windows.Automation.TreeScope]::Descendants, $named)
        if ($button -and $button.Current.IsEnabled) { $window = $candidate; break }
    }
    if (!$window) { Start-Sleep -Milliseconds 250 }
} while (!$window -and [DateTime]::UtcNow -lt $deadline)
if (!$window) { throw 'Monitoring button unavailable.' }
$button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
$deadline = [DateTime]::UtcNow.AddSeconds(90)
while (!(Test-Path -LiteralPath $CloseMarker) -and [DateTime]::UtcNow -lt $deadline) {
    Start-Sleep -Milliseconds 250
}
if (!(Test-Path -LiteralPath $CloseMarker)) { throw 'Close marker timed out.' }
$handle = [IntPtr]::new($window.Current.NativeWindowHandle)
if ($handle -eq [IntPtr]::Zero -or ![TestGuiClose]::PostMessage(
    $handle, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)) { throw 'Close request failed.' }
