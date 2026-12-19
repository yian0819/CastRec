"""Regression tests for privacy, desktop themes and exception boundaries."""
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from twitcasting_recorder.config import ConfigurationError, load_config
from twitcasting_recorder.diagnostics import MAX_EXPORT_BYTES, log_summaries, make_report
from twitcasting_recorder.errors import Category, describe_error
from twitcasting_recorder.exception_boundaries import install_exception_boundaries
from twitcasting_recorder.gui_controller import GuiConfigStore
from twitcasting_recorder.logging_config import create_app_logger
from twitcasting_recorder.security import redact_sensitive_text


def test_secret_redaction_in_message_and_exception(tmp_path):
    logger = create_app_logger(tmp_path, name="twitcasting_recorder.test_m5i")
    try:
        try:
            raise RuntimeError("access_token=private-token Cookie: private-cookie")
        except RuntimeError:
            logger.exception("Authorization: Basic YWRtaW46c2VjcmV0 "
                             "https://example.test/v?signature=private-signature")
        for handler in logger.handlers:
            handler.flush()
        text = (tmp_path / "logs" / "recorder.log").read_text(encoding="utf-8")
        for secret in ("private-token", "private-cookie", "YWRtaW46c2VjcmV0", "private-signature"):
            assert secret not in text
        assert "RuntimeError" in text
    finally:
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)


@pytest.mark.parametrize("key", ["access_token", "refresh_token", "client_secret",
                                 "Authorization", "Cookie", "Set-Cookie"])
@pytest.mark.parametrize("quote_style", ["json", "repr"])
def test_quoted_credentials_are_redacted_from_logs_and_error_details(tmp_path, key, quote_style):
    logger = create_app_logger(tmp_path, name=f"twitcasting_recorder.test_quoted_{key}_{quote_style}")
    secret = "synthetic-canary-741"
    payload = json.dumps({key: secret}) if quote_style == "json" else repr({key: secret})
    try:
        try:
            raise RuntimeError(payload)
        except RuntimeError as exc:
            record = describe_error(exc, Category.INTERNAL, "test")
            logger.exception("TCR_INTERNAL %s", payload)
        for handler in logger.handlers:
            handler.flush()
        text = (tmp_path / "logs" / "recorder.log").read_text(encoding="utf-8")
        assert secret not in text and secret not in record.details
        assert "<redacted>" in text and "RuntimeError" in text
    finally:
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)


def test_export_excludes_freeform_logs_and_identity(tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "recorder.log").write_text(
        "2026-12-19T12:00:00 ERROR recorder TCR_DATABASE user=private-name "
        "C:/Users/Example/video.ts access_token=private-token\n", encoding="utf-8")
    store = GuiConfigStore(tmp_path / "config.json")
    config, _ = store.save({"paths": {"data_dir": str(tmp_path)}, "monitor": {
        "poll_interval_seconds": 30}, "streamers": []})
    report = make_report(config, {"monitoring": True, "active_sessions": []}, "token", "test")
    exported = json.dumps(report)
    assert "TCR_DATABASE" in exported and len(exported.encode()) < MAX_EXPORT_BYTES
    assert all(s not in exported for s in ("private-name", "private-token", "video.ts", str(tmp_path)))
    assert log_summaries(log_dir)[0]["severity"] == "ERROR"


def test_theme_round_trip_and_invalid_config(tmp_path):
    store = GuiConfigStore(tmp_path / "config.json")
    payload = {"paths": {"data_dir": str(tmp_path / "data")}, "monitor": {
        "poll_interval_seconds": 30}, "streamers": [], "ui": {"theme": "dark"}}
    config, _ = store.save(payload)
    assert config.theme == load_config(store.path).theme == "dark"
    payload["ui"]["theme"] = "invalid"
    with pytest.raises(ConfigurationError):
        store.save(payload)
    assert load_config(store.path).theme == "dark"


def test_exception_hook_reports_and_preserves_termination(tmp_path):
    from unittest.mock import Mock
    controller = Mock()
    restore = install_exception_boundaries(controller)
    try:
        try:
            raise RuntimeError("client_secret=private-secret")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())
        operation, message = controller.task_error.emit.call_args.args
        assert operation == "gui_callback" and "TCR_INTERNAL" in message
        assert "private-secret" not in message
        record = describe_error(RuntimeError("Bearer private-token"), Category.AUTH, "test")
        assert record.code == "TCR_AUTH" and "private-token" not in record.details
    finally:
        restore()


def test_monochrome_styles_and_language_keys():
    from PySide6.QtWidgets import QApplication
    from twitcasting_recorder.theme import stylesheet, navigation_icon
    from twitcasting_recorder.i18n import translate
    app = QApplication.instance() or QApplication([])
    assert stylesheet("light") != stylesheet("dark")
    for theme in ("light", "dark", "system"):
        assert not navigation_icon("diagnostics", theme).isNull()
    for key in ("theme", "diagnostics", "diagnostic_preview", "diagnostic_description"):
        values = [translate(lang, key) for lang in ("zh-CN", "ja-JP", "en-US")]
        assert all(value and value != key for value in values)


def test_log_rotation_is_bounded(tmp_path):
    logger = create_app_logger(tmp_path, name="twitcasting_recorder.test_rotation")
    try:
        handler = logger.handlers[0]
        assert handler.maxBytes == 5_000_000 and handler.backupCount == 5
        handler.maxBytes, handler.backupCount = 300, 2
        for _ in range(30):
            logger.warning("TCR_API access_token=private-token %s", "x" * 100)
        files = list((tmp_path / "logs").glob("recorder.log*"))
        assert len(files) == 3
        assert all("private-token" not in p.read_text(encoding="utf-8") for p in files)
    finally:
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)


def test_structured_exception_preserves_context_without_secret(tmp_path):
    from twitcasting_recorder.errors import log_exception
    logger = create_app_logger(tmp_path, name="twitcasting_recorder.test_structured")
    try:
        try:
            raise OSError("client_secret=private-value")
        except OSError as exc:
            record = log_exception(logger, exc, Category.FILESYSTEM, "publish", session="test-session")
        assert record.code == "TCR_FILESYSTEM" and record.operation == "publish"
        for handler in logger.handlers:
            handler.flush()
        text = (tmp_path / "logs" / "recorder.log").read_text(encoding="utf-8")
        assert "TCR_FILESYSTEM" in text and "OSError" in text and "private-value" not in text
    finally:
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)


def test_recording_metrics_distinguish_missing_size():
    from PySide6.QtWidgets import QApplication
    from twitcasting_recorder.desktop import DesktopWindow
    from twitcasting_recorder.i18n import translate
    app = QApplication.instance() or QApplication([])
    view = SimpleNamespace(t=lambda key, **kw: translate("en-US", key, **kw))
    assert DesktopWindow.recording_metrics(view, {"recording_seconds": 61}) == "00:01:01"
    value = DesktopWindow.recording_metrics(view, {"recording_seconds": 61, "current_file_bytes": 1048576})
    assert "00:01:01" in value and "1.0 MiB" in value


def test_diagnostic_uptime_starts_with_controller_import():
    import os
    import subprocess
    root = Path(__file__).resolve().parents[1]
    code = ("import time, sys; import twitcasting_recorder.gui_controller; "
            "assert 'twitcasting_recorder.diagnostics' in sys.modules; "
            "from twitcasting_recorder.diagnostics import STARTED; "
            "from datetime import datetime, timezone; time.sleep(.1); "
            "assert (datetime.now(timezone.utc) - STARTED).total_seconds() >= .1")
    subprocess.run([sys.executable, "-c", code], check=True,
                   env=dict(os.environ, PYTHONPATH=str(root / "src")), timeout=20)
