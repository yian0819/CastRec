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
