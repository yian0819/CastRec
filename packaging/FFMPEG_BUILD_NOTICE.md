# Local release candidate media build

Provider: BtbN FFmpeg-Builds, Windows x64 LGPL static, n8.1 latest,
downloaded 2026-12-18 from the official project release asset
`ffmpeg-n8.1-latest-win64-lgpl-8.1.zip`.

- Asset SHA-256: `8ce4a12189d8594359a821ef83d9b405bb6e49e0d84df2eaabe777b0b88697c7`
- FFmpeg version: `n8.1.4-42-g989534991c-20261217`
- FFmpeg source commit: `989534991c8d2367cceb9754ac572b8dfb6723a6`
- ffmpeg.exe SHA-256: `34411ac1ab9e9450e9a40c79ca6529c70705eaca1110296627a611ec18a92c1f`
- ffprobe.exe SHA-256: `7d41d4684ddb326835a01ff6b9c4d425c6e18ee68ec1964740b9d4c2d797016e`
- Corresponding FFmpeg source archive SHA-256: `a6bee51a50591e82561efd448282d839ae0cc6206cede770ab1b1ebd79f0682e`

Sources: [FFmpeg commit](https://github.com/FFmpeg/FFmpeg/tree/989534991c8d2367cceb9754ac572b8dfb6723a6),
[build scripts](https://github.com/BtbN/FFmpeg-Builds),
[license guidance](https://ffmpeg.org/legal.html).
The executable reports LGPL version 3, with `--enable-version3` and without
`--enable-gpl` or `--enable-nonfree`. Its full configure line can be obtained
with `ffmpeg -version`. The exact FFmpeg source archive accompanies this
candidate. This static build also includes third-party libraries. Before
public distribution, obtain and verify the exact corresponding sources,
licenses, build scripts and relinking materials for all applicable components.
The moving release asset and repository link alone do not establish complete
corresponding-source compliance. Public redistribution remains pending review.
