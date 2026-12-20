# CastRec publication report

The v1.0.0-rc.2 Windows release bundles FFmpeg and FFprobe 8.1.1 built from
unmodified source with LGPL-only options. The tools are verified locally and
never resolved from PATH in frozen builds. Source archives, build instructions,
notices and checksums accompany the release.

Six English screenshots use synthetic profiles and history in the actual
CastRec Qt interface. Chinese and Japanese remain available.

Local source tests passed 303 cases. Nine frozen-worker tests passed using
synthetic HLS/fMP4, bundled media tools and a restricted PATH. Direct bundled-tool checks also
converted three local HLS segments through fragmented MP4 and aligned TS to
MP4 (3.041814 s) and MKV (3.042000 s), with H.264/AAC verified by FFprobe. The actual
rc.1-to-rc.2 installer upgrade and uninstall passed with a separate data
sentinel. A portable GUI smoke test passed from a Unicode path with a
restricted PATH. The final installer also passed an isolated install/uninstall. These checks
ran on an existing Windows installation, not a
clean machine. No real API authorization or live stream was tested.

See [distribution review](DISTRIBUTION_REVIEW.md) and
[third-party notices](../THIRD_PARTY_NOTICES.md). Extended real-world recording
and clean-machine validation remain limited.
