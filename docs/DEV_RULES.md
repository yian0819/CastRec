# Development rules

## Authority and scope

[Spec v2.0](TwitCastingRecorder_Spec_v2.0.md) is the current product baseline. Earlier specifications and progress reports are historical evidence. Record confirmed deviations and unverified behavior explicitly.

## Safety

Use Windows 11 and 64-bit Python 3.12 for release validation. Keep application data, recordings, credentials and test artifacts separate. Never modify user recordings or databases during tests. Do not bypass access controls. Do not run real API requests or live recordings without explicit authorization.

## Architecture

Keep Qt presentation separate from application services, API clients, persistence and recording workers. GUI and CLI share RecorderService. Keep network, disk and media operations off the UI thread. Preserve worker isolation, bounded stopping, file validation, non-overwriting publication, and recovery.

## Verification

Add meaningful regression assertions for confirmed defects. Use disposable directories, mock API responses and local synthetic media. Run the full pytest suite and git diff --check. Report actual failures and platform limits. Review frozen executables separately from source tests.

## Repository hygiene

Write canonical documentation and new progress reports in English. Preserve historical documents. Avoid unnecessary dependencies. Do not commit, reset, clean, or remove files without authorization.
