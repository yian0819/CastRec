# Testing

Run from the project root with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pytest
git diff --check
```

Tests use mock API responses, disposable directories and local synthetic media. Some integration tests require FFmpeg, FFprobe, Streamlink and Windows process facilities. Report skips and failures explicitly. Never inject faults into the user's database or perform real live recording without authorization.

For a built product, run `scripts/verify_product_windows.py` against its application directory using the project Python. This exercises frozen workers with local media. Desktop screenshots and installer validation require a Windows desktop and an isolated data directory. Source tests alone do not prove frozen behavior.

Real OAuth, real broadcasts, clean Windows installation and hardware-specific scaling require separate acceptance testing. Synthetic HLS and fMP4 results do not establish compatibility with all real streams.
