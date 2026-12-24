# CastRec

CastRec is an unofficial, independently developed Windows desktop recorder for authorized TwitCasting broadcasts. It is not affiliated with TwitCasting. This free personal project is maintained on a best-effort basis.

## Screenshot

![CastRec overview](docs/screenshots-en/overview.png)

| Streamer details | Recording history |
| --- | --- |
| ![Recording detail](docs/screenshots-en/recording-detail.png) | ![History](docs/screenshots-en/history.png) |

| Streamer management | Settings | Dark theme |
| --- | --- | --- |
| ![Management](docs/screenshots-en/streamer-management.png) | ![Settings](docs/screenshots-en/settings.png) | ![Dark theme](docs/screenshots-en/dark-overview.png) |

## Features

- Monitor multiple streamers with independent recording workers.
- Configure quality, bounded reconnects and separate recording segments.
- Validate and remux recordings with FFmpeg/FFprobe.
- Browse history and diagnostics in a multilingual desktop interface.
- Connect an account through the official browser OAuth flow.

## Recording behavior in rc.5

A resolution setting is a preference. CastRec uses compatible source heights when available and ranks named HLS variants otherwise. History shows the selected source and measured segment properties when available. A 1080p preference cannot create a 1080p stream.

After the stream ends, CastRec checks broadcast status before treating natural EOF as a normal end. Going offline during video processing leaves FFmpeg running. With retention disabled, eligible TS segments are removed only after verified publication and database completion.

When using the Windows tray, launch CastRec again to restore the window or choose **Exit safely** from the tray menu to finish pending work. See the [user guide](docs/USER_GUIDE.md).

## Supported Stream Types

| Stream type | CastRec support |
| --- | --- |
| Public live streams | Supported, when an accessible compatible live source is available |
| Members-only streams | Not supported |
| Password-protected streams | Not supported |
| Paid or ticketed streams | Not supported |
| Other private or restricted streams | Not supported |
| Archived broadcasts (VODs) | Not supported |

## Authentication and Restricted Streams

OAuth connects the account to the TwitCasting API for account and live-status
requests. The recording worker does not receive the account token or membership
entitlements. CastRec rejects broadcasts flagged as protected, membership or
premiere by the API; flags and source availability can vary. A connected account
does not grant the recorder access to restricted media.

Members-only streams are not currently supported, even if the connected account has an active membership.

Streamlink's plugin exposes a password option upstream, but CastRec does not
integrate it. CastRec does not bypass access controls or download archived videos.
See the [user guide](docs/USER_GUIDE.md), [FAQ](docs/FAQ.md) and
[troubleshooting guide](docs/TROUBLESHOOTING.md).

## Download and installation

See [Releases](https://github.com/yian0819/CastRec/releases) for available pre-releases. Run the x64 installer, launch CastRec, connect your account and add streamers. For portable use, extract the entire ZIP before launching CastRec.exe. Windows 11 x64 is the target. The installer and portable archive include FFmpeg and FFprobe. Verify the release checksums before running downloads.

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

Install the pinned [build requirements](packaging/build-requirements.txt) in the
virtual environment and provide Inno Setup. See [build instructions](docs/BUILD_AND_RELEASE.md)
for the reproducible FFmpeg and application build. See [architecture](docs/ARCHITECTURE.md)
and [testing](docs/TESTING.md).

## Limitations and support

Extended real-world recording and clean-machine acceptance remain limited. Stream formats and platform behavior can change. Authentication does not bypass access restrictions. Review diagnostics before sharing and never share tokens, secrets or signed media URLs. Report sanitized issues on [GitHub Issues](https://github.com/yian0819/CastRec/issues).

Original code is [MIT licensed](LICENSE). Dependencies retain their own terms; see [third-party notices](THIRD_PARTY_NOTICES.md) and [distribution review](docs/DISTRIBUTION_REVIEW.md).
