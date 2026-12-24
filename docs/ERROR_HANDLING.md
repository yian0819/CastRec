# Error handling

Errors have stable `TCR_` codes, a category, timestamp, operation, sanitized technical detail, recoverability and suggested action. `errors.py` defines the categories for authentication, API, network, recording, media, workers, persistence, filesystem, disk, tools, validation, configuration, GUI and internal failures.

The GUI controller reports failed operations with a localized summary and a copyable detail. Desktop exception hooks record unexpected callback and thread failures. Log handlers redact credential-shaped values, including exception traces. Specific exception context is retained where safe.

Only an explicit API offline response is OFFLINE. Unknown, authentication errors and ambiguous responses cannot start recording. Retry is bounded and restricted to recoverable failures after the same broadcast is confirmed live. A worker stop timeout or unconfirmed exit cannot produce a successful recording.

Diagnostics exports contain bounded environment and settings summaries and recognized log codes. Raw messages, paths, account identifiers, credentials and videos are excluded. Review the preview before sharing.

## Codes and limitations

The structured boundary uses the `TCR_` prefix followed by one of
`AUTH`, `API`, `NETWORK`, `RECORD_START`, `RECORD_RUNTIME`, `MEDIA_INPUT`,
`WORKER`, `RECORD_STOP`, `DATABASE`, `FILESYSTEM`, `DISK`, `MEDIA_TOOL`,
`MEDIA_VALIDATION`, `MEDIA_CANCELLED`, `MEDIA_TIMEOUT`, `SHUTDOWN`, `CONFIG`, `GUI` or `INTERNAL`. The record includes an
operation, UTC timestamp, recoverability and a suggested action. Codes identify
categories, so several causes can share a code.

Some legacy paths still return a plain message or a worker reason instead of a
structured record. A diagnostic export does not include raw exception text or
stack traces. Review the local rotating log separately when a code is insufficient.
Redaction recognizes known credential patterns and cannot identify arbitrary
unlabelled secrets.

## Media and startup failures

MEDIA_INPUT covers rejected sources or incompatible segments. MEDIA_TOOL includes FFmpeg failures. MEDIA_VALIDATION indicates rejected output. MEDIA_CANCELLED identifies explicit cancellation and MEDIA_TIMEOUT indicates a processing deadline. SHUTDOWN reports work still pending at exit. INTERNAL covers unexpected exceptions. OFFLINE is never a cancellation command for FFmpeg. Exports summarize codes without raw media URLs. Without configuration the report indicates initialization failure and omits recording paths.
