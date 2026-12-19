# CastRec publication report

CastRec is an unofficial personal open-source project. The public repository is
https://github.com/yian0819/CastRec and the release page is
https://github.com/yian0819/CastRec/releases/tag/v1.0.0-rc.1.

The independent source tree excludes the private development history and local
user data. The public client ID is used by the documented browser OAuth flow;
client secrets and user tokens are not distributed.

The Windows onedir build uses separately installed FFmpeg and FFprobe. Bundled
components retain their licenses. Matching source materials are supplied as a
release asset, together with notices and checksums. See
[third-party notices](../THIRD_PARTY_NOTICES.md) and
[distribution review](DISTRIBUTION_REVIEW.md).

The source test suite passed 301 tests. An isolated installer identity was
installed and uninstalled successfully. The frozen GUI was opened with
synthetic profiles. The frozen integration suite passed 13 tests, including
synthetic disconnect/reconnect and remux (FFmpeg exit 0). Extended real-world recording and clean-machine acceptance remain limited.
