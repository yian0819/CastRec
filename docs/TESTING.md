# Testing

Run from the project root with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pytest
git diff --check
```

Tests use mock API responses, disposable directories and local synthetic media. Some integration tests require FFmpeg, FFprobe, Streamlink and Windows process facilities. Report skips and failures explicitly. Never inject faults into the user's database or perform real live recording without authorization.

For a built product, run `scripts/verify_product_windows.py` against its application directory using the project Python. This exercises frozen workers with local media. Desktop screenshots and installer validation require a Windows desktop and an isolated data directory. Source tests alone do not prove frozen behavior.

Real OAuth, real broadcasts, clean Windows installation and hardware-specific scaling require separate acceptance testing. Synthetic HLS and fMP4 results do not establish compatibility with all real streams.

## rc.5 acceptance

Run tests/test_rc5.py for delayed status responses, simultaneous MP4 and MKV remux with repeated stops, retention, quality ranking, startup and shutdown IPC, missing configuration, average frame rate and tray hiding during local worker capture. The offscreen tray test simulates availability.

On Windows separately verify Shell icon registration, minimize and close, same-directory relaunch, double-click handling and safe exit in isolated installed and extracted portable copies. Use an empty streamer list. For endurance, run a local synthetic HLS worker for over two minutes and check the published duration, size and terminal state. Keep the installed personal application and data separate.
