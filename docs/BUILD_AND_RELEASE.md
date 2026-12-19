# Build and release

Build on Windows x64 with Python 3.12, PyInstaller and Inno Setup. Install the pinned build requirements in the project virtual environment. Run scripts/build_product_windows.ps1 with the compiler path, verified source-material directory and a new output directory. The script generates a GUI/CLI onedir, installer, portable ZIP and SHA256SUMS.txt. FFmpeg and FFprobe are external prerequisites and are not redistributed.

For a separate build interpreter set TCR_BUILD_PYTHON to its executable path. Never build with TCR_LOCAL_TEST_BUILD set. Keep private data and credentials out of artifacts. Test with isolated data and synthetic media.

Review THIRD_PARTY_NOTICES.md and DISTRIBUTION_REVIEW.md before publishing binaries. The product retains legacy data-directory, mutex and DPAPI identifiers for compatibility. The installer retains its application identity to support upgrades.

First run python scripts/collect_corresponding_sources.py with a new directory. Pass it as -SourceMaterials. The pinned manifest verifies source checksums. Upload the generated corresponding-sources archive with the binaries.
