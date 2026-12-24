# TwitCasting Recorder — Product and Technical Specification v2.0

## Status and scope

This is the authoritative product baseline. Versions 1.3 through 1.7 and milestone reports are superseded historical evidence. CastRec 1.0.0-rc.5 is the current candidate. It is not a certification of public distribution or universal stream compatibility.

## Product

Provide a standalone Windows desktop application for users who want to record broadcasts they are authorized to access. PySide6 is the normal interface. The CLI is for diagnostics and automation. Windows 11 x64 is the target; development uses Python 3.12 x64. Distribute an onedir application, installer and portable archive. Users should not need Python, a shell or an individual API application. Do not bypass access restrictions, offer a hosted service or promise to recover content missed while disconnected.

## Installation and first run

Install or extract the complete application directory. Store user data separately in the current Windows user's application data and recording folders. Preserve data on upgrade and uninstall. On first launch select a recording directory, connect a TwitCasting account, add a streamer by URL or ID, confirm the profile and enable monitoring. The GUI must expose these operations without editing JSON or SQLite. Missing tools, invalid paths and permission errors must be visible.

## Authentication and privacy

Use the registered public application ID and official OAuth authorization in the system browser. The current implementation uses an implicit grant and a loopback callback at `http://127.0.0.1:8765/callback`. Verify state and validate the token before accepting it. Do not collect passwords or embed a client secret. Store persisted tokens with current-user DPAPI on Windows. Show expiry only when provided and request reconnection when expired. Advanced application credentials and manual token import remain optional. Never put credentials in logs, configuration, SQLite, command arguments or diagnostic exports. API authentication does not grant access to restricted media. Registration, grant availability and distribution terms require external verification before public release.

## Profiles and monitoring

Accept validated TwitCasting URLs and account identifiers, including the `c:` prefix. Retrieve public profile identity, name and image via the official API. Cache validated, bounded image downloads without sending API credentials. Identify duplicates using stable account identity where available. Failed images must not prevent monitoring. Refresh profiles in the background.

Monitor all enabled streamers independently with a shared API request budget and rate-limit backoff. Only explicit `is_live=false` confirms OFFLINE. LIVE requires a confirmed current broadcast identity. Unknown, malformed, rate-limited, unauthorized and failed responses must never start a recording. Retain the time of the last successful observation separately from the latest failure.

## Sessions and recording

Each confirmed live broadcast may start one independent session per streamer. Automatic recording deduplicates broadcast identities. A user may manually start a new session for the same confirmed live broadcast after the previous session has released resources. A user stop suppresses automatic restart for that broadcast. A new broadcast may start automatically. Never run two sessions for the same streamer at once.

The session lifecycle includes STARTING, RECORDING, RECONNECTING, STOPPING, FINALIZING, COMPLETED, ERROR and NEEDS_REVIEW. The UI distinguishes connecting, waiting, active recording and media processing. No failed or unvalidated output may be presented as completed. A stopped worker must actually exit before its file is validated or published.

A session owns an independent OS worker. The worker uses Streamlink's Python API, opens its own reader and exclusively creates a temporary segment. The parent sends STOP over stdin; EOF also requests cleanup. The parent checks protocol messages, exit status, packet alignment and FFprobe. Windows Job Objects contain workers. Timeouts, unexpected exits and communication failures preserve partial files for review. Forced termination is never success.

## Input and quality

Support compatible MPEG-TS and fragmented MP4 HLS inputs using the existing media adapters. Inspect available Streamlink sources rather than assuming a particular resolution. Preserve the user's preferred quality independently from the selected source. For a requested resolution, choose the nearest available resolution at or below the target, or the lowest available when none is lower. Source names may be shown when resolution is unknown. Never invent a resolution or transcode to satisfy a preference. Non-compatible sources must fail explicitly. Streamlink plugin behavior and real source formats may change.

## Reconnection and segments

`max_reconnect_attempts` defaults to 0, which disables automatic retries. A positive integer n permits at most n additional attempts after the initial attempt. Unlimited retries are unsupported. Wait `reconnect_delay_seconds` between attempts, with cancellable waits. Retry only classified transient failures after the shared API budget confirms the same broadcast is still live and the previous worker has exited. Never retry user stops, disabled monitoring, disk or persistence failures, unknown broadcast identity or unsafe worker state. Exhaustion must suppress automatic restart of the same broadcast.

Each attempt creates a unique segment and records its order, time, reason, result and relationship to the logical session. Never append to or overwrite an earlier segment. A reconnect can leave missing content.

## Media processing and retention

Validate each closed source segment with FFprobe. Use FFmpeg stream copy for compatible segments where possible, in recorded order. Check stream compatibility, output size, container and duration within the configured tolerance. Publish a unique final MP4 or MKV only after successful validation and durable finalization. Preserve all source files on failure or uncertainty.

Original segment retention defaults to off. Cleanup is permitted only for source segments positively associated with a successfully published and verified final video after durable SQLite completion. Never remove an output TS, unknown file, active file or historical session in bulk. Record intentional cleanup separately from missing files. Cleanup failure is a warning and does not invalidate a verified final video.

## Persistence and recovery

SQLite is authoritative for streamer configuration after initial import. Persist public profiles, sessions, transitions, segments, retry outcomes, processing state and recovery events. Use transactions, bounded lock waits and compatible additive migrations. Never store credentials in the database. Allocate unique directories and files without overwriting existing data.

On startup reconcile interrupted sessions and temporary files. A final file found during FINALIZING must be validated before completion. Missing, corrupt, inaccessible or possibly active files require review. Preserve files after interrupted processing. Record recovery failures and do not infer success from file existence. Maintain a per-data-directory instance lock.

## Resources and failures

Check available disk space and follow STOP_SAFELY or WARN_ONLY. A safety stop must finish worker cleanup before publication. Bound log rotation, caches, diagnostic output and worker protocol messages. Keep blocking work off the GUI thread. Stop polling before stopping sessions, and wait for workers and media tools before closing. CLI stop requests must be scoped to the current instance identity and be idempotent.

Errors use stable categories and localized summaries with sanitized technical detail and recommended actions. Preserve exception context in protected local logs. Retry only explicitly classified transient failures. Diagnostics show version, operating environment, authentication status, monitoring, API budget when known, worker/session summaries, tools and disk availability. Exports are bounded, reviewable and exclude credentials, private paths, raw databases and media.

## Desktop experience

Use a compact monochrome design with light, dark and system themes, visible focus and scalable layouts. Preserve avatar colors. Navigation includes overview, streamers, history, diagnostics and settings. Show live and recording states separately, current versus previous duration, preferred versus actual quality, and actionable errors. Keep advanced settings available without cluttering common workflows. Support Simplified Chinese, Japanese and English, defaulting to Simplified Chinese. Language and theme changes must not stop recording.

## Configuration

Defaults include system theme, zh-CN language, best quality, a 30-second poll interval, zero reconnect attempts, 15-second reconnect delay, MP4 output, a two-second duration tolerance, a 10 GiB free-space threshold and STOP_SAFELY. Preserve compatibility with older configuration files. Credentials are managed separately from configuration. See the configuration parser for accepted ranges.

The parser accepts polling intervals of 5–3600 seconds and reconnect delays
of 1–3600 seconds. Retry counts are non-negative integers. Duration tolerance
must be finite and non-negative, and the free-space threshold must be finite
and positive. Output containers are MP4 and MKV. Optional settings include
the recording root, media tools directory, per-streamer quality preference,
original segment retention and light, dark or system theme.

## Verification and release

Test with isolated databases, mock APIs and local HLS/fMP4 media. Exercise repeated recording, concurrent workers, stopping, failure isolation, recovery, remux, database errors, credential redaction and UI state transitions. Validate frozen workers, installer upgrade and uninstall on Windows. Retain matching third-party notices and corresponding source where required. Check the clean-machine experience and licensing before public distribution.

## Evidence and limitations

The implementation and tests provide local evidence for the service, worker, media, persistence and GUI paths. Synthetic tests do not prove compatibility with every real TwitCasting stream. Real OAuth, live source compatibility, clean Windows installation, display scaling and legal distribution review require independent acceptance. A candidate may be built while these remain open. See [the local validation summary](RELEASE_EVIDENCE.md) for actual results and limitations.

### Capability boundaries

The service, desktop, CLI, isolated workers, SQLite migrations, finite reconnects, segment validation and remux are implemented. Local tests exercise media and injected failures; Windows frozen and installer evidence is summarized in RELEASE_EVIDENCE.md. The safety and privacy rules above remain product requirements where a particular real-world scenario is unverified.

Future release work includes clean-machine acceptance, broader hardware scaling checks and review of redistribution obligations. Universal real-stream compatibility and recovery from arbitrary operating-system failures are not established. Further migration of legacy errors to structured records is incremental work.

The Windows release uses version 1.0.0-rc.5 and diagnostic build identifier `rc.5`. Diagnostic exports contain recognized log codes
and metadata, not free-form technical traces. Local logs retain redacted
exception context. Category codes can represent multiple causes.

The application also redacts quoted credential fields, releases the
service lock before waiting for a manual stop, omits local diagnostic commands
from the frozen CLI, and excludes test helpers and installation provenance
from the frozen bundle. The local review includes source, frozen-worker,
installer and bounded endurance evidence. Repository preparation does not
authorize public distribution or change production behavior.

## Self-contained Windows distribution

The Windows installer and portable directory include separate FFmpeg and
FFprobe executables. Frozen builds resolve and verify the bundled tools without
falling back to PATH. Development builds may use explicit tool overrides.
Distribute applicable licenses and matching corresponding sources. Missing
or damaged bundled tools must produce actionable diagnostics.

## Recording lifecycle and desktop activation in rc.5

After validated natural EOF, request up to two fresh checks within 15 seconds through the shared coordinator. OFFLINE permits normal finalization. The same live broadcast can reconnect only under the configured limit. A replacement, failed check or unknown identity cannot prove successful completion. Preserve uncertain media for review. Repeated recording stops must not cancel finalization. Media cancellation is explicit. Do not release the data lock on shutdown timeout.

Rank named HLS variants high, medium, low when heights are unavailable. Exclude incompatible WebSocket streams. Persist sanitized source choices and report verified segment dimensions, average frame rate, codec and container bitrate when available.

Present the window only after successful initialization. Scope activation to the Windows user and data directory. Keep the lock authoritative. Support tray restoration, repeated launch, safe exit and a visible fallback on loss of tray availability.
