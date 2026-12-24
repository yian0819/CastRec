# Architecture

The PySide6 desktop is the primary interface. The CLI is a diagnostic and automation interface. Both call `RecorderService` in `application.py`.

## Boundaries

- `desktop.py`, `product_ui.py`, `theme.py` and `i18n.py` present state and collect user actions.
- `gui_controller.py` runs blocking operations in a bounded executor and delivers Qt signals.
- `application.py` coordinates polling, request budgets, broadcast deduplication and independent sessions.
- `api_client.py` retrieves official user and live information. Unknown and failed responses never start recording.
- `segmented_session.py` coordinates attempts, segments and media processing. `worker_process.py` owns each OS worker; `streamlink_worker.py` owns its reader and temporary file.
- `worker_job.py` provides Windows process containment. STOP is sent through the worker control pipe; process exit and file validation precede publication.
- `remux.py` and `media.py` run and validate media operations. `persistence.py` stores non-secret state and performs recovery.

## Lifecycle

An enabled streamer is inspected under the shared API budget. A confirmed live broadcast may start an independent session. The parent records state, observes worker messages and stops workers before validating their files. Bounded retries require confirmation of the same live broadcast. Validated segments may be remuxed into a unique final file. Failure preserves source media and records a review or error state.

Shutdown stops polling and requests all workers to stop. Closing remains pending until resources are released. Startup recovery examines interrupted state and files; it does not assume that an existing file is valid.

## End confirmation and window ownership

A validated NATURAL_EOF enters CONFIRMING_END. The session requests observations from the existing polling coordinator, with a two-second pause before a second request and a 15-second overall limit. An explicit OFFLINE permits FINALIZING. A matching LIVE permits bounded reconnect after the usual fresh identity check. A replacement or unresolved end keeps the outcome conservative. A playable partial output may still require review.

Recording stop signals the reader once. During FINALIZING it only waits. Explicit media cancellation has a separate event. Normal service close allows 90 seconds for shutdown and retains ownership on timeout. The segment probe JSON stores requested, offered and selected-source context alongside the existing segment quality field.

The data lock elects the owner. Only that controller binds a user-restricted Qt local server in activation.py. A secondary launcher retries the SHOW request during startup. The listener queues activation until configuration is ready and answers BUSY during shutdown. The desktop and tray become available after initialization. Windows controls foreground focus.
