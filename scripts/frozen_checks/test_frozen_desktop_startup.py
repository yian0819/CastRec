"""Start the actual GUI entry with no arguments in an isolated Windows profile."""
import os
import subprocess
from pathlib import Path


def test_frozen_first_start_without_python_or_config(tmp_path):
    delivery = Path(os.environ["TCR_TEST_DELIVERY_DIR"])
    local = tmp_path / "中文 user space"
    local.mkdir()
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    env["LOCALAPPDATA"] = str(local)
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    process = subprocess.Popen([str(delivery / "CastRec.exe")], cwd=tmp_path, env=env)
    script = r"""
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class CloseDesktop {
 [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h,uint m,IntPtr w,IntPtr l);
}
'@
$condition = [Windows.Automation.PropertyCondition]::new(
    [Windows.Automation.AutomationElement]::ProcessIdProperty, [int]$env:TCR_TEST_PID)
$deadline = [DateTime]::UtcNow.AddSeconds(40)
do {
    $window = [Windows.Automation.AutomationElement]::RootElement.FindFirst(
        [Windows.Automation.TreeScope]::Children, $condition)
    if ($window -and $window.Current.NativeWindowHandle -ne 0) {
        $h = [IntPtr]::new($window.Current.NativeWindowHandle)
        if (![CloseDesktop]::PostMessage($h,0x0010,[IntPtr]::Zero,[IntPtr]::Zero)) { exit 2 }
        exit 0
    }
    Start-Sleep -Milliseconds 250
} while ([DateTime]::UtcNow -lt $deadline)
exit 1
"""
    try:
        driver = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script],
                                env=dict(os.environ, TCR_TEST_PID=str(process.pid)),
                                capture_output=True, text=True, timeout=50)
        assert driver.returncode == 0, (driver.stdout, driver.stderr)
        assert process.wait(timeout=45) == 0
        assert (local / "TwitCastingRecorder" / "data" / "database" / "recorder.sqlite3").is_file()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
