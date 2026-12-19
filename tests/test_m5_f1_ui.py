import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("scale", ["1", "1.25", "1.5"])
def test_product_ui_scaled_and_first_run(scale):
    root = Path(__file__).resolve().parents[1]
    code = """
import runpy
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from twitcasting_recorder.desktop import DesktopWindow, ToggleSwitch
from twitcasting_recorder.product_ui import FirstRun
app = QApplication([])
controller = runpy.run_path('scripts/m5_f_ui_showcase.py')['Showcase']()
window = DesktopWindow(controller)
window.resize(900, 600)
window.show()
app.processEvents()
assert window.start_btn.isVisible()
guide = FirstRun(window)
guide.show()
app.processEvents()
assert guide.directory.text() and guide.language.count() == 3
guide.reject()
switch = ToggleSwitch('Auto')
switch.show()
switch.setFocus()
app.processEvents()
QTest.keyClick(switch, Qt.Key.Key_Space)
assert switch.isChecked()
window._allow_close = True
window.close()
"""
    env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM="offscreen",
               PYTHONPATH=str(root / "src"))
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True, timeout=30)
