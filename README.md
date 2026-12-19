# CastRec

CastRec is an unofficial, independently developed Windows desktop recorder for authorized TwitCasting broadcasts. It is not affiliated with TwitCasting. This free personal project is maintained on a best-effort basis.

## Screenshot

![CastRec overview with synthetic profiles](docs/castrec-release-overview.png)

## Features

- Monitor multiple streamers with independent recording workers.
- Configure quality, bounded reconnects and separate recording segments.
- Validate and remux recordings with FFmpeg/FFprobe.
- Browse history and diagnostics in a multilingual desktop interface.
- Connect an account through the official browser OAuth flow.

## Download and installation

See [Releases](https://github.com/yian0819/CastRec/releases) for available pre-releases. Run the x64 installer or extract the entire portable ZIP and launch CastRec.exe. Windows 11 x64 is the target. FFmpeg and FFprobe must be installed separately and available on PATH or configured in Settings. Verify the release checksums before running downloads.

## Quick start

1. Connect your account in Authentication using the system browser.
2. Add a streamer URL or ID and enable automatic recording.
3. Choose an output directory in Settings and start monitoring.
4. Open History to find recordings and Diagnostics to inspect failures.

Record only content you have permission to record. Reconnects may leave gaps even when remux succeeds. Settings, history and protected credentials remain in the existing per-user data location for compatibility with earlier versions.

## Development

Use Python 3.12 x64 on Windows.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[dev]'
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\castrec-gui.exe
~~~

Install the pinned [build requirements](packaging/build-requirements.txt) in the virtual environment and provide the Inno Setup compiler. Build with a new output directory.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r packaging/build-requirements.txt
.\scripts\build_product_windows.ps1 -ISCC 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' -SourceMaterials '.\dist\castrec-sources' -OutputRoot '.\dist\castrec-rc1'
~~~

First collect pinned corresponding sources with `python scripts/collect_corresponding_sources.py dist/castrec-sources`. The build uses PyInstaller onedir. See [build notes](docs/BUILD_AND_RELEASE.md), [architecture](docs/ARCHITECTURE.md) and [testing](docs/TESTING.md).

## Limitations and support

Extended real-world recording and clean-machine acceptance remain limited. Stream formats and platform behavior can change. Authentication does not bypass access restrictions. Review diagnostics before sharing and never share tokens, secrets or signed media URLs. Report sanitized issues on [GitHub Issues](https://github.com/yian0819/CastRec/issues).

Original code is [MIT licensed](LICENSE). Dependencies retain their own terms; see [third-party notices](THIRD_PARTY_NOTICES.md) and [distribution review](docs/DISTRIBUTION_REVIEW.md).
