# Repository guidance

Read [Spec v2.0](docs/TwitCastingRecorder_Spec_v2.0.md) and [Development rules](docs/DEV_RULES.md) before changes. Historical specifications and progress reports are evidence and must not be rewritten.

- Preserve user data, credentials, recordings, and existing release candidates.
- Keep the desktop GUI and CLI on the same RecorderService. Keep blocking work off the Qt main thread.
- Never mark unverified media complete. Stop workers through the control protocol and confirm exit before publishing.
- Never issue real TwitCasting requests or live recordings without explicit user authorization.
- Test with isolated databases, local synthetic media, and mock APIs. Do not use production credentials in tests.
- Write canonical documentation and code comments in English. Localized UI strings remain in the translation resource.
- Do not commit, reset, clean, or remove user files unless explicitly authorized.
