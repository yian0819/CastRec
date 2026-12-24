# Troubleshooting

## Authentication

Reconnect through Authentication if the token expired or was revoked. Check that the system browser can reach TwitCasting and that the loopback callback is available. Do not send tokens or client secrets in support reports.

## Detection or recording

UNKNOWN means the current state could not be confirmed. Check Diagnostics for API, network or rate-limit errors. Only confirmed LIVE can start recording. A source may be unavailable or incompatible even when the API reports LIVE. Restricted broadcasts are not bypassed.

## Files and disk space

Check the recording directory permissions, free space and media tool availability. A failed validation or interrupted worker leaves source files for review. Do not treat a temporary file as a completed recording. The application preserves media if remux or database finalization fails.

## Support

Preview the diagnostic export and include the relevant error code. Preserve original files when investigating recovery problems. Avoid sharing raw databases, credentials, signed media URLs or private paths.

## Restricted streams

Connecting an OAuth account does not authorize the recording worker to access
members-only or other restricted media. CastRec rejects restricted broadcasts
when the API identifies them. It does not offer password or ticket access.
If a public broadcast is detected but cannot be recorded, check Diagnostics for
source availability or format errors. Do not share signed media URLs or tokens.

## Hidden window or unfinished video

Launch CastRec again using the same account and data directory. Check the tray overflow area and choose Open. If startup or shutdown is busy, wait and retry. Never remove the lock while work may be running. Copy the startup error if activation or configuration fails.

Allow video processing to finish even if monitoring says offline. Keep TS and temporary files when History indicates review. Check the processing code and disk space before sharing a redacted report. A low source label can reflect limited available variants. Check the measured height in History before drawing conclusions.
