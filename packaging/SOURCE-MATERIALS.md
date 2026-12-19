# Corresponding source and replacement

The matching CastRec pre-release includes CastRec-Corresponding-Sources.zip as a separate release asset. It contains the unmodified Qt 6.12.1 qtbase and qtsvg source releases, PySide/Shiboken 6.12.1 source, and the pycountry and certifi source distributions. Source archive checksums and origins are recorded in its manifest.

Qt and PySide/Shiboken are distributed under LGPLv3. Their shared libraries and Python extension modules are separate in _internal and can be replaced with interface-compatible modified builds. The pycountry and certifi Python source files and data are also separately replaceable there. No restriction is imposed on modification or reverse engineering for debugging modifications to LGPL components. See licenses/ for applicable license texts and copyright notices. The source archives contain additional third-party notices.

FFmpeg and FFprobe are not included. Install them separately.
