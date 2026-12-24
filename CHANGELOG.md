# Changelog

## 1.0.0-rc.5

- Keep FFmpeg running across repeated stops, offline events and broadcast changes. Confirm natural stream endings through shared polling before allowing normal cleanup.
- Align transport reads to TS packet boundaries, including the initial read and reads following a short buffer.
- Rank compatible HLS sources using available height metadata and a named fallback. Show measured segment properties, requested quality and cleanup status in history.
- Restore a running window on subsequent launches. Guard tray hiding and delay window presentation until startup succeeds.
- Distinguish media failure stages, timeout, explicit cancellation and deferred shutdown. Handle diagnostics without a loaded configuration.

## 1.0.0-rc.4

- Allow user-selected recording folders on local and cloud-synchronized drives.
- Validate runtime and system folders, overlapping application data, write access and available space.
- Show localized, non-blocking cloud sync warnings.

## 1.0.0-rc.3

- Fix first-launch configuration fields being shifted into incorrect types.
- Keep the current sidebar page selected when opening Settings.
- Add first-launch settings and navigation regression tests.

## 1.0.0-rc.2

- Bundle a minimal LGPL FFmpeg/FFprobe build with matching source materials.
- Refresh public screenshots in English and resolve packaged tools locally.

## 1.0.0-rc.1 — early local candidate

- Desktop and CLI interfaces share a service for independent monitoring and recording.
- Added bounded reconnects, separate segments, validated remux, SQLite history and recovery.
- Added Windows worker containment, safe stopping, per-user settings and protected token storage.
- Added three interface languages, themes and bounded diagnostic exports.
- Hardened credential redaction and stop coordination, and removed test controls from frozen builds.

This candidate remains subject to the [release checklist](docs/RELEASE_CHECKLIST.md). See the [local validation summary](docs/RELEASE_EVIDENCE.md) for evidence boundaries.
