# Frequently asked questions

## Can I record members-only streams with an active membership?

No. Members-only streams are not currently supported, even if the connected
account has an active membership. OAuth is used for API requests; the recording
worker does not receive the account token or membership authorization.

## Can I record password-protected or paid broadcasts?

No. CastRec does not provide password or ticket access, or support other private
or restricted streams. It rejects broadcasts flagged as restricted by the API.

## Can I download archived broadcasts?

No. CastRec targets live streams, not archived broadcasts.

## Why can a public live stream fail to record?

The API can confirm a broadcast is live even when no compatible media source is
available. Check Diagnostics and the [troubleshooting guide](TROUBLESHOOTING.md).
