"""Sample Windows resources for an isolated local frozen stress run."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time


class ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                ("exe", wintypes.WCHAR * 260)]


class MemoryCounters(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in ("peak_working_set", "working_set", "peak_paged",
        "paged", "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")]


def sample(root_pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for name in ("Process32FirstW", "Process32NextW"):
        getattr(kernel, name).argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        raise OSError("Process snapshot failed")
    rows = []
    try:
        entry = ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            rows.append((entry.pid, entry.parent, entry.exe, entry.threads))
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    descendants = {root_pid}
    while True:
        expanded = descendants | {pid for pid, parent, _, _ in rows if parent in descendants}
        if expanded == descendants:
            break
        descendants = expanded
    result = []
    for pid, _, name, threads in rows:
        if pid not in descendants:
            continue
        handle = kernel.OpenProcess(0x0410, False, pid)
        if not handle:
            continue
        try:
            count = wintypes.DWORD()
            memory = MemoryCounters()
            memory.size = ctypes.sizeof(memory)
            handles = count.value if kernel.GetProcessHandleCount(handle, ctypes.byref(count)) else None
            working = memory.working_set if psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(memory), memory.size) else None
            result.append({"name": name, "pid": pid, "threads": threads,
                           "handles": handles, "working_set": working})
        finally:
            kernel.CloseHandle(handle)
    return result


def main():
    if os.name != "nt" or len(sys.argv) != 3:
        raise SystemExit("Usage: measure_m5_i_resources.py TEST_EXE NEW_OUTPUT_PREFIX")
    exe, prefix = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    if not exe.is_file() or prefix.with_suffix(".json").exists():
        raise SystemExit("A test executable and unused output prefix are required")
    with prefix.with_suffix(".log").open("x", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).with_name(
            "verify_m5_h3_frozen_gui.py")), str(exe), "--h4"], stdout=log, stderr=subprocess.STDOUT)
        samples = []
        while process.poll() is None:
            samples.append({"time": time.time(), "processes": sample(process.pid)})
            time.sleep(2)
        code = process.wait()
    prefix.with_suffix(".json").write_text(json.dumps({"exit": code, "samples": samples}, indent=2),
                                           encoding="utf-8")
    print(f"exit={code} samples={len(samples)}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
