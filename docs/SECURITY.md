# Security and privacy

Use only broadcasts you are authorized to access and record. The application does not bypass access controls. OAuth opens the official authorization page and validates the callback state on the loopback interface. The public application ID is distributable; never embed a client secret.

On Windows, persisted tokens use DPAPI for the current user. Manual token import and application credentials remain advanced alternatives. Authentication information must not be written to JSON, SQLite, command lines or logs. An expired token requires reconnecting when renewal is unavailable.

Worker environments are restricted and do not receive API credentials. The Windows Job Object isolates worker processes. Publication requires confirmed process exit and media validation. Preserve incomplete files for review.

Diagnostic exports omit raw logs, private paths, account identities, tokens and video files. Review the preview before sharing. Local logs are rotated and credential-shaped values are redacted. Do not share databases or raw logs without reviewing them.
