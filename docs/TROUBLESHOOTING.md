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
