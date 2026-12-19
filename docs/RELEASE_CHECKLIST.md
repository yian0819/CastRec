# Release and Manual Acceptance Checklist

## Release gates

- [ ] Review the [local validation summary](RELEASE_EVIDENCE.md) and resolve all release blockers.
- [ ] Obtain independent review of TwitCasting application registration, API terms and redistribution rights.
- [ ] Review Qt, FFmpeg and every transitive component's notices, corresponding source and other distribution obligations.
- [ ] Verify the SHA-256 checksums against the candidate checksum manifest; distribute a trusted manifest if a release is approved.
- [ ] Review repository history, historical documents and screenshots for personal paths and private information before making the repository public.
- [ ] Test on a clean Windows 11 x64 machine without Python, FFmpeg or development tools installed.
- [ ] Confirm install, upgrade, uninstall and reinstall preserve the current user's data and recordings.
- [ ] Check Windows security warnings, signing and distribution policy requirements.
- [ ] Obtain explicit authorization before any real OAuth or broadcast test.

## Manual acceptance

Use a disposable Windows account and recording folder. Record results and evidence without credentials.

1. Launch the installed GUI and portable GUI from a path containing spaces and non-ASCII characters. Check first-run guidance and data isolation.
2. Connect the registered application in the system browser. Confirm the callback, account status and protected token survive a restart. Check denial and expiration without exposing tokens.
3. Add a public streamer URL and ID, check duplicate handling, profile and avatar fallback. Enable monitoring and observe several polling cycles.
4. With authorized access, wait for a normal broadcast. Confirm automatic recording, actual quality, duration and file growth. Stop manually and verify a playable final file.
5. Restart manually during the same broadcast with a different quality. Confirm independent paths and no automatic restart after stopping. Verify the next broadcast can start automatically.
6. Observe two authorized broadcasts concurrently. Stop one and confirm the other continues. Exercise safe global stop and window close.
7. Check bounded reconnection and separate segments during a permitted interruption. Confirm that gaps are disclosed and failed or incomplete files are not marked complete.
8. Play MP4 and MKV outputs, check history and folder links, and verify source retention settings. Do not delete existing recordings for testing.
9. Switch languages and light, dark and system themes while recording. Resize at actual Windows display scales and inspect errors, keyboard focus and scrolling.
10. Review a diagnostic export before sharing. Check that it contains no tokens, cookies, signed URLs, private paths or media.
11. Test upgrade and uninstall with a disposable data sentinel and recording. Confirm neither is removed. Verify the installer refuses to replace a running application.

If any safety check fails, stop acceptance and retain evidence. Do not publish until release gates are resolved.
