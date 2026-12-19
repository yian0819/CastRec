# Database

The per-user database is `data/database/recorder.sqlite3` under the configured data directory. SQLite uses WAL and a bounded busy timeout. Each operation opens a connection, commits on success, rolls back on failure and closes the connection. Back up a live database with SQLite's backup API rather than copying only the main file.

## Tables

- `streamers` is the authoritative streamer configuration after the initial JSON import.
- `streamer_profiles` stores public account identity, name and image URL.
- `sessions` records logical sessions and their current state.
- `state_transitions` records state changes.
- `recording_pipeline` records finalization and validation information.
- `segments` records ordered source files, quality, validation, exit information and cleanup state.
- `reconnect_attempts` records retry reasons and outcomes.
- `recovery_events` records startup findings; `app_metadata` stores application metadata.

Initialization creates missing tables and adds compatible columns to older databases. An inaccessible or invalid initialized database must raise an error rather than silently falling back to JSON. Session IDs distinguish repeated recordings of the same broadcast. Credentials are never stored in these tables.

The `streamers_initialized` metadata marker prevents an intentionally empty
streamer list from being reseeded from legacy JSON. Additive migrations include
pipeline validation, segment exit and error fields, cleanup state, and profile
live status. Session relationships are maintained by application transactions
and identifiers; these tables do not declare foreign-key constraints.

Recovery validates files before completing interrupted sessions. Missing, damaged or inaccessible files are retained where possible and marked for review. A segment intentionally cleaned after successful publication is distinguished from an unexpectedly missing file.
