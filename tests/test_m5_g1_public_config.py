import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton
from twitcasting_recorder.desktop import Authentication
from twitcasting_recorder.product import PUBLIC_CALLBACK, public_app_id


def test_registered_public_application_enables_connect():
    app = QApplication.instance() or QApplication([])
    assert public_app_id().startswith("g104174367993856526033.")
    assert PUBLIC_CALLBACK == "http://127.0.0.1:8765/callback"
    dialog = Authentication("en-US", {"mode": "none", "expired": False})
    buttons = [b for b in dialog.findChildren(QPushButton) if b.text() == "Connect account"]
    assert len(buttons) == 1 and buttons[0].isEnabled()
    buttons[0].click()
    assert dialog.result_value[0] == "public"
