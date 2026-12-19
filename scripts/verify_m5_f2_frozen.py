"""Run the separately built diagnostic GUI against loopback HLS. Never shipped."""
import os
import sys
from pathlib import Path

import pytest

root = Path(__file__).resolve().parents[1]
bundle = Path(sys.argv[1]).resolve()
if os.name != "nt" or not (bundle / "CastRec.exe").is_file():
    raise SystemExit("A Windows diagnostic bundle is required")
os.environ["TCR_F2_DIAGNOSTIC_BUNDLE"] = str(bundle)
os.environ["TCR_TEST_USE_OPENH264"] = "1"
os.environ["PATH"] = str(bundle / "_internal" / "media") + os.pathsep + str(
    Path(os.environ["SystemRoot"]) / "System32")
sys.path.insert(0, str(root / "tests"))
raise SystemExit(pytest.main(["-q", "-s", "-p", "no:cacheprovider",
                             str(root / "scripts/frozen_checks/test_polling.py")]))
