"""Desktop presentation for RecorderService. All I/O goes through GuiController."""
from __future__ import annotations

import copy
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import Qt, QTimer, QUrl, QSize, QRect
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap, QPainter, QColor, QPainterPath, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QVBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
    QSplitter, QStyle, QToolButton, QWidget, QSizePolicy,
)

from twitcasting_recorder.api_client import ApiCredentials
from twitcasting_recorder.auth import CALLBACK
from twitcasting_recorder.file_manager import streamer_directory
from twitcasting_recorder.i18n import LANGUAGES, translate
from twitcasting_recorder.profiles import parse_identifier
from twitcasting_recorder.path_policy import cloud_sync_path
from twitcasting_recorder.security import redact_sensitive_text

from twitcasting_recorder.theme import navigation_icon, stylesheet


def label(text, name=None):
    # Qt's word wrap cannot split long paths or diagnostic identifiers.
    text = re.sub(r"\S{64,}", lambda m: "\u200b".join(
        m.group()[i:i + 48] for i in range(0, len(m.group()), 48)), str(text))
    widget = QLabel(text)
    widget.setWordWrap(True)
    if name:
        widget.setObjectName(name)
    return widget


def button(text, action, style=None):
    widget = QPushButton(text)
    if style:
        widget.setObjectName(style)
    widget.clicked.connect(action)
    return widget


def card(parent_layout):
    frame = __import__("PySide6.QtWidgets", fromlist=["QFrame"]).QFrame()
    frame.setObjectName("card")
    frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(10)
    parent_layout.addWidget(frame)
    return layout


class ToggleSwitch(QCheckBox):
    """Keyboard-accessible checkbox with a switch indicator."""
    def sizeHint(self):
        size = super().sizeHint()
        return QSize(size.width() + 28, max(size.height(), 28))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = (self.height() - 20) // 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#555555" if self.isChecked() else "#aaaaaa"))
        painter.drawRoundedRect(QRect(0, y, 38, 20), 10, 10)
        painter.setBrush(QColor("white"))
        painter.drawEllipse(QRect(20 if self.isChecked() else 2, y + 2, 16, 16))
        painter.setPen(self.palette().text().color())
        painter.drawText(QRect(46, 0, max(0, self.width()-46), self.height()),
                         Qt.AlignmentFlag.AlignVCenter, self.text())
        if self.hasFocus():
            painter.setPen(QColor("#777777"))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 5, 5)
        painter.end()


def duration(seconds):
    h, r = divmod(max(0, int(seconds or 0)), 3600)
    m, s = divmod(r, 60)
    return f"{h:02}:{m:02}:{s:02}"


def session_state(session):
    if session.get("phase") == "MEDIA_PROCESSING":
        return "REMUXING"
    if session.get("phase") in ("CONNECTING", "WAITING"):
        return "CONNECTING" if session["phase"] == "CONNECTING" else "WAITING_RETRY"
    status = session.get("status")
    if status in ("ERROR", "NEEDS_REVIEW"):
        return "START_FAILED" if not session.get("had_recording") else status
    if status == "COMPLETED":
        return status
    return status if status in ("STARTING", "RECORDING", "RECONNECTING", "STOPPING", "FINALIZING") else None


def live_state(snapshot, state):
    if not snapshot.get("monitoring") or not state.get("enabled"):
        return "not_monitored"
    if state.get("checking"):
        return "checking"
    if (state.get("check") or {}).get("auth_failed"):
        return "auth_failed"
    if state.get("live_status") in ("UNKNOWN", "ERROR"):
        return "detection_failed"
    return state.get("live_status", "UNKNOWN")


def local_time(value):
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except (ValueError, TypeError):
        return "—"


def avatar_pixmap(data, size=64):
    result = QPixmap(size, size)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addEllipse(0, 0, size, size)
    painter.setClipPath(path)
    painter.fillRect(0, 0, size, size, QColor("#dddddd"))
    image = QPixmap()
    if data and image.loadFromData(data):
        image = image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                             Qt.TransformationMode.SmoothTransformation)
        painter.drawPixmap((size-image.width())//2, (size-image.height())//2, image)
    else:
        painter.setPen(QColor("#666666"))
        painter.drawText(result.rect(), Qt.AlignmentFlag.AlignCenter, "●")
    painter.end()
    return result


def quality_choice(t, preferences, *, inherit=False):
    """Keep legacy preference lists intact until the user chooses a new value."""
    combo = QComboBox()
    choices = []
    if inherit:
        choices.append((t("quality_inherit"), ()))
    choices.extend([(t("quality_best"), ("best",)), ("1080p", ("1080p",)),
                    ("720p", ("720p",)), ("480p", ("480p",)), ("360p", ("360p",)),
                    (t("quality_worst"), ("worst",))])
    current = tuple(preferences)
    if not any(value == current for _, value in choices):
        choices.append((t("quality_legacy", value=", ".join(current) or "—"), current))
    for title, value in choices:
        combo.addItem(title, value)
        if value == current:
            combo.setCurrentIndex(combo.count() - 1)
    return combo


class Settings(QDialog):
    def __init__(self, config, payload, language, parent=None, *, quality_only=False):
        super().__init__(parent)
        self.t = lambda key, **kw: translate(language, key, **kw)
        self.payload = copy.deepcopy(payload)
        self.setWindowTitle(self.t("settings"))
        self.resize(620, 650)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        def section(key):
            group = QGroupBox(self.t(key))
            form = QFormLayout(group)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            layout.addWidget(group)
            return form

        def path_field(form, key, value):
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            field = QLineEdit(value or "")
            h.addWidget(field, 1)
            def browse():
                path = QFileDialog.getExistingDirectory(self, self.t(key), field.text())
                if path:
                    field.setText(path)
            h.addWidget(button(self.t("browse"), browse))
            form.addRow(self.t(key), row)
            return field

        general = section("general")
        self.open_auth = False
        def account():
            self.open_auth = True
            self.reject()
        general.addRow(button(self.t("auth"), account))
        self.language = QComboBox()
        for code, name in LANGUAGES.items():
            self.language.addItem(name, code)
        self.language.setCurrentIndex(max(0, self.language.findData(language)))
        general.addRow(self.t("language"), self.language)
        self.theme = QComboBox()
        for value in ("system", "light", "dark"):
            self.theme.addItem(self.t("theme_" + value), value)
        self.theme.setCurrentIndex(max(0, self.theme.findData(config.theme)))
        general.addRow(self.t("theme"), self.theme)
        self.startup = QCheckBox(self.t("startup"))
        self.hidden = QCheckBox(self.t("start_hidden"))
        self.auto_monitor = QCheckBox(self.t("auto_monitor"))
        self.notifications = QCheckBox(self.t("notifications"))
        self.tray_close = QCheckBox(self.t("tray_close"))
        self.minimize_tray = QCheckBox(self.t("minimize_tray"))
        options = payload.get("ui", {})
        for widget, key, default in ((self.startup, "startup", False), (self.hidden, "hidden", False),
                (self.auto_monitor, "auto_monitor", False), (self.notifications, "notifications", True),
                (self.tray_close, "tray_close", False), (self.minimize_tray, "minimize_tray", True)):
            widget.setChecked(options.get(key, default))
            general.addRow(widget)
        self.data = path_field(general, "data_dir", str(config.data_dir))
        recording = section("record_settings")
        self.recordings = path_field(recording, "recordings_dir", str(config.recording_root))
        self.cloud_warning = label(self.t("path_cloud_warning"), "muted")
        recording.addRow(self.cloud_warning)
        def update_cloud_warning(value):
            self.cloud_warning.setVisible(cloud_sync_path(value))
        self.recordings.textChanged.connect(update_cloud_warning)
        update_cloud_warning(self.recordings.text())
        recording.addRow(button(self.t("open_folder"), lambda: parent.open_local_path(
            self.recordings.text().strip(), create=True)) if parent else QLabel())
        self.quality = quality_choice(self.t, config.default_quality)
        recording.addRow(self.t("quality"), self.quality)
        self.keep_segments = QCheckBox(self.t("keep_segments"))
        self.keep_segments.setChecked(config.keep_original_segments)
        recording.addRow(self.keep_segments)
        self.container = QComboBox()
        self.container.addItems(["mp4", "mkv"])
        self.container.setCurrentText(config.target_container)
        recording.addRow(self.t("container"), self.container)
        self.poll = QSpinBox()
        self.poll.setRange(5, 3600)
        self.poll.setValue(config.poll_interval_seconds)
        recording.addRow(self.t("poll"), self.poll)
        toggle = QToolButton()
        toggle.setText(self.t("advanced"))
        toggle.setCheckable(True)
        layout.addWidget(toggle)
        advanced = QGroupBox(self.t("advanced"))
        form = QFormLayout(advanced)
        self.retries = QSpinBox()
        self.retries.setRange(0, 2147483647)
        self.retries.setValue(min(config.max_reconnect_attempts, 2147483647))
        self.delay = QSpinBox()
        self.delay.setRange(1, 3600)
        self.delay.setValue(config.reconnect_delay_seconds)
        self.space = QDoubleSpinBox()
        self.space.setRange(.1, 100000)
        self.space.setValue(config.minimum_free_space_bytes / 1024**3)
        self.action = QComboBox()
        self.action.addItem(self.t("stop_safely"), "STOP_SAFELY")
        self.action.addItem(self.t("warn_only"), "WARN_ONLY")
        self.action.setCurrentIndex(max(0, self.action.findData(config.low_disk_action)))
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setRange(0, 1000000)
        self.tolerance.setValue(config.duration_tolerance_seconds)
        for key, widget in (("retries", self.retries), ("delay", self.delay), ("space", self.space),
                            ("disk_action", self.action), ("tolerance", self.tolerance)):
            form.addRow(self.t(key), widget)
        self.tools = None if getattr(sys, "frozen", False) else path_field(form, "tools", config.media_tools_dir)
        layout.addWidget(advanced)
        advanced.hide()
        toggle.toggled.connect(advanced.setVisible)
        layout.addStretch()
        if quality_only:
            for widget in self.findChildren(QWidget):
                if isinstance(widget, (QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox,
                                       QCheckBox, QPushButton, QToolButton)) and widget not in (self.quality, self.theme):
                    widget.setEnabled(False)
            toggle.setEnabled(True)
            layout.addWidget(label(self.t("quality_next"), "muted"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(self.t("save"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.t("cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def value(self):
        p = self.payload
        p.setdefault("ui", {})["language"] = self.language.currentData()
        p["ui"]["theme"] = self.theme.currentData()
        p["ui"].update(startup=self.startup.isChecked(), hidden=self.hidden.isChecked(),
            auto_monitor=self.auto_monitor.isChecked(), notifications=self.notifications.isChecked(),
            tray_close=self.tray_close.isChecked(), minimize_tray=self.minimize_tray.isChecked())
        p.setdefault("paths", {})["data_dir"] = self.data.text().strip()
        p["paths"]["recordings_dir"] = self.recordings.text().strip() or None
        p.setdefault("monitor", {})["poll_interval_seconds"] = self.poll.value()
        p.setdefault("recorder", {}).update(max_reconnect_attempts=self.retries.value(),
            reconnect_delay_seconds=self.delay.value(),
            default_quality_preference=list(self.quality.currentData()))
        p.setdefault("media", {}).update(target_container=self.container.currentText(),
            minimum_free_space_gb=self.space.value(), low_disk_action=self.action.currentData(),
            duration_tolerance_seconds=self.tolerance.value(), tools_dir=(self.tools.text().strip() or None) if self.tools else None,
            keep_original_segments=self.keep_segments.isChecked())
        return p


class Authentication(QDialog):
    def __init__(self, language, info, parent=None):
        super().__init__(parent)
        self.t = lambda key, **kw: translate(language, key, **kw)
        self.result_value = None
        from twitcasting_recorder.product import public_app_id
        self.setWindowTitle(self.t("auth"))
        self.resize(500, 400)
        layout = QVBoxLayout(self)
        mode = "app" if info["mode"] == "application" else info["mode"]
        layout.addWidget(label(self.t("auth_" + mode), "subheading"))
        if info.get("account"):
            layout.addWidget(label(info["account"], "muted"))
        if info.get("expired"):
            layout.addWidget(label(self.t("expired"), "muted"))
        if info.get("expiry"):
            layout.addWidget(label(self.t("expiry", date=datetime.fromtimestamp(info["expiry"]).strftime("%Y-%m-%d %H:%M"))))
        layout.addWidget(label(self.t("public_auth_note" if public_app_id() else "public_auth_missing"), "muted"))
        layout.addWidget(button(self.t("connect"), lambda: self.finish("public"), "primary"))
        if not public_app_id():
            layout.itemAt(layout.count()-1).widget().setEnabled(False)
        advanced = QGroupBox(self.t("advanced_auth"))
        advanced_layout = QVBoxLayout(advanced)
        layout.addWidget(advanced)
        advanced_layout.addWidget(label(self.t("auth_note"), "muted"))
        form = QFormLayout()
        self.client = QLineEdit()
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(self.t("client_id"), self.client)
        form.addRow(self.t("client_secret"), self.secret)
        advanced_layout.addLayout(form)
        self.persist = QCheckBox(self.t("persist"))
        self.persist.setChecked(True)
        layout.addWidget(self.persist)
        advanced_layout.addWidget(button(self.t("advanced_auth"), lambda: self.finish("basic")))
        advanced_layout.addWidget(button(self.t("manual_token"), self.token))
        layout.addWidget(button(self.t("clear"), lambda: self.finish("clear")))
        layout.addWidget(button(self.t("cancel"), self.reject))

    def finish(self, mode):
        if mode in ("oauth", "basic") and not (self.client.text().strip() and self.secret.text()):
            return
        self.result_value = (mode, self.client.text().strip(), self.secret.text(), self.persist.isChecked())
        self.secret.clear()
        self.accept()

    def token(self):
        from PySide6.QtWidgets import QInputDialog
        value, ok = QInputDialog.getText(self, self.t("token"), self.t("token"), QLineEdit.EchoMode.Password)
        if ok and value.strip() and not any(c.isspace() for c in value.strip()):
            self.result_value = ("token", value.strip(), "", self.persist.isChecked())
            self.accept()


def segment_description(segment, tr):
    import json
    from fractions import Fraction
    try:
        probe = json.loads(segment.get("probe") or "{}")
        video = next((v for v in probe.get("streams", []) if v.get("codec_type") == "video"), {})
        parts = [tr("quality") + " · " + ", ".join(probe.get("preferred") or ["—"]),
                 tr("source_name") + " · " + (segment.get("quality") or "—")]
        if video.get("width") and video.get("height"):
            parts.append(f"{video['width']}×{video['height']}")
        if video.get("codec_name"):
            parts.append(video["codec_name"])
        if probe.get("bit_rate"):
            parts.append(f"{int(probe['bit_rate']) / 1000:.1f} kb/s (TS)")
        fps = video.get("avg_frame_rate")
        if fps and fps not in ("0/0", "N/A") and Fraction(fps) > 0:
            parts.append(f"{float(Fraction(fps)):.3f} fps")
        parts.append(tr("cleanup_" + segment.get("cleanup_state", "UNKNOWN")))
        return " · ".join(parts)
    except (TypeError, ValueError, AttributeError, ZeroDivisionError):
        return "—"


class DesktopWindow(QMainWindow):
    def __init__(self, controller, *, defer_load=False):
        super().__init__()
        self.controller = controller
        self.language = "zh-CN"
        self.config = None
        self.snapshot = {"streamers": {}, "monitoring": False, "active_sessions": []}
        self.page = "overview"
        self.selected = None
        self.profile_data = {}
        self.avatars = {}
        self.avatar_pending = set()
        self.history = []
        self.log_text = ""
        self.diagnostic_report = None
        self.pending_add = None
        self._closing = False
        self._allow_close = False
        self._signature = None
        self.setWindowTitle("CastRec")
        self.resize(1180, 760)
        self.setMinimumSize(760, 480)
        self.setStyleSheet(stylesheet())
        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(14)
        split = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(split)
        self.side = QWidget()
        self.side.setObjectName("sidebar")
        self.side.setMinimumWidth(200)
        sl = QVBoxLayout(self.side)
        sl.setContentsMargins(12, 14, 12, 12)
        self.brand = label("CastRec", "subheading")
        sl.addWidget(self.brand)
        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.returnPressed.connect(self.add)
        row.addWidget(self.input, 1)
        self.add_btn = button("", self.add, "primary")
        row.addWidget(self.add_btn)
        sl.addLayout(row)
        self.nav = QListWidget()
        self.nav.setFixedHeight(195)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.itemClicked.connect(self.navigate)
        self.list = QListWidget()
        self.list.setIconSize(QSize(40, 40))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self.select_streamer)
        sl.addWidget(self.list, 1)
        sl.addWidget(self.nav)
        self.languages = QComboBox()
        for code, name in LANGUAGES.items():
            self.languages.addItem(name, code)
        self.languages.currentIndexChanged.connect(self.change_language)
        sl.addWidget(self.languages)
        split.addWidget(self.side)
        self.main = QWidget()
        self.main.setObjectName("page")
        ml = QVBoxLayout(self.main)
        ml.setContentsMargins(12, 8, 12, 8)
        self.heading = label("", "heading")
        ml.addWidget(self.heading)
        self.status = label("", "muted")
        ml.addWidget(self.status)
        self.auth_banner = QWidget()
        banner = QHBoxLayout(self.auth_banner)
        banner.setContentsMargins(0, 0, 0, 0)
        self.auth_hint = label("", "muted")
        banner.addWidget(self.auth_hint, 1)
        self.auth_button = button("", self.auth)
        banner.addWidget(self.auth_button)
        ml.addWidget(self.auth_banner)
        controls = QHBoxLayout()
        self.start_btn = button("", lambda: self.stop() if self.snapshot.get("monitoring") else self.start(), "primary")
        self.stop_btn = button("", self.stop)
        controls.addWidget(self.start_btn)
        controls.addWidget(self.stop_btn)
        self.stop_btn.hide()
        controls.addStretch()
        ml.addLayout(controls)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        ml.addWidget(self.scroll, 1)
        split.addWidget(self.main)
        split.setSizes([265, 880])
        split.setStretchFactor(1, 1)
        self.layout_timer = QTimer(self)
        self.layout_timer.setSingleShot(True)
        self.layout_timer.setInterval(150)
        self.layout_timer.timeout.connect(self.relayout)
        split.splitterMoved.connect(lambda *_: self.layout_timer.start())
        controller.config_ready.connect(self.loaded)
        controller.snapshot_ready.connect(self.updated)
        controller.task_result.connect(self.result)
        controller.task_error.connect(self.error)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.system_theme_changed)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(controller.request_snapshot)
        self.timer.start()
        self.retranslate()
        if not defer_load:
            controller.load_configuration()

    def t(self, key, **kw):
        return translate(self.language, key, **kw)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "layout_timer"):
            self.layout_timer.start()

    def relayout(self):
        self._signature = None
        self.render()

    def system_theme_changed(self, *_):
        if self.config and self.config.theme == "system":
            self.setStyleSheet(stylesheet("system"))
            self.retranslate()

    def loaded(self, config, payload):
        self.config = config
        self.language = config.language
        self.setStyleSheet(stylesheet(config.theme))
        self.retranslate()
        self.controller.request_snapshot()
        if self.controller.auth_info["mode"] != "none":
            self.controller.refresh_missing_profiles()

    def retranslate(self):
        self.auth_hint.setText(self.t("not_connected"))
        self.auth_button.setText(self.t("auth"))
        self.input.setPlaceholderText(self.t("input"))
        self.add_btn.setText(self.t("add"))
        self.start_btn.setText(self.t("monitor_start"))
        self.stop_btn.setText(self.t("monitor_stop"))
        self.languages.blockSignals(True)
        self.languages.setCurrentIndex(max(0, self.languages.findData(self.language)))
        self.languages.blockSignals(False)
        self.nav.clear()
        for key in ("overview", "streamers", "history", "logs", "settings"):
            item = QListWidgetItem(self.t("diagnostics" if key == "logs" else key))
            item.setIcon(navigation_icon(key, self.config.theme if self.config else "system"))
            item.setSizeHint(QSize(0, 36))
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.nav.addItem(item)
            if key == self.page:
                self.nav.setCurrentItem(item)
        self._signature = None
        self.render()

    def change_language(self):
        if not self.config:
            return
        code = self.languages.currentData()
        if code != self.language:
            self.language = code
            self.retranslate()
            self.controller.set_language(code)

    def updated(self, snapshot):
        self.snapshot = snapshot
        self.render()

    def navigate(self, item):
        key = item.data(Qt.ItemDataRole.UserRole)
        if key == "settings":
            # Settings is a dialog; keep the underlying page selected.
            self.nav.clearSelection()
            self.nav.setCurrentRow(-1)
            for row in range(self.nav.count()):
                candidate = self.nav.item(row)
                if candidate.data(Qt.ItemDataRole.UserRole) == self.page:
                    self.nav.setCurrentItem(candidate)
                    break
            self.settings()
            return
        if key == "auth":
            self.auth()
            return
        self.page, self.selected = key, None
        self.list.clearSelection()
        self._signature = None
        self.render()
        if key == "history":
            self.controller.read_history()
        elif key == "logs":
            self.controller.diagnostics()

    def select_streamer(self, item):
        self.selected = item.data(Qt.ItemDataRole.UserRole)
        self.page = "detail"
        self.nav.clearSelection()
        self.nav.setCurrentRow(-1)
        self._signature = None
        self.render()
        self.controller.read_history()

    def render(self):
        if not self.config:
            self.heading.setText(self.t("overview"))
            self.status.setText(self.t("working"))
            return
        streams = self.snapshot.get("streamers", {})
        monitoring = self.snapshot.get("monitoring", False)
        active = self.snapshot.get("active_sessions", [])
        status = [self.t("monitor_on" if monitoring else "monitor_off"),
                  self.t("recording_count", n=len(active)),
                  self.t("streamers_count", n=len(self.config.streamers))]
        if self.snapshot.get("free_gib") is not None:
            status.append(self.t("disk", n=self.snapshot["free_gib"]))
        if any(s.get("live_status") == "ERROR" for s in streams.values()):
            status.append(self.t("ERROR"))
        auth = self.controller.auth_info
        auth_failed = any((s.get("check") or {}).get("auth_failed") for s in streams.values())
        self.auth_hint.setText(self.t("auth_failed" if auth_failed else "not_connected"))
        self.auth_banner.setVisible(auth.get("mode") == "none" or auth_failed)
        if auth.get("expiry") and auth["expiry"] < time.time() + 86400:
            status.append(self.t("expired" if auth["expiry"] <= time.time() else "expiring"))
        self.status.setText("  •  ".join(status))
        self.start_btn.setText(self.t("monitor_stop" if monitoring else "monitor_start"))
        self.start_btn.setEnabled(monitoring or bool(self.config.enabled_streamers))
        self.stop_btn.setEnabled(monitoring or bool(active))
        signature = (self.page, self.selected, self.language, self.config.streamers, monitoring,
                     tuple((sid, state.get("live_status"), state.get("enabled"),
                            (state.get("check") or {}).get("auth_failed"),
                            (state.get("session") or {}).get("actual_quality"),
                            (state.get("session") or {}).get("error"),
                            (state.get("session") or {}).get("output_path"),
                            session_state(state.get("session") or {}),
                            (state.get("session") or {}).get("retry_number")) for sid, state in streams.items()),
                     repr(self.profile_data), tuple(self.avatars),
                     self.check_signature((streams.get(self.selected) or {}).get("check") or {})
                     if self.page == "detail" else "",
                     repr(self.history) if self.page in ("history", "detail") else "",
                     repr(self.diagnostic_report) if self.page == "logs" else "")
        # Timers and output paths can change without rebuilding the whole page.
        if signature == self._signature:
            if self.page == "detail" and getattr(self, "_check_labels", None):
                check = (streams.get(self.selected) or {}).get("check") or {}
                self.update_check_labels(check)
                selected_state = streams.get(self.selected) or {}
                self._check_button.setEnabled(bool(monitoring and selected_state.get("enabled")
                                                   and not selected_state.get("checking")))
            for sid, widget in getattr(self, "_overview_durations", {}).items():
                if sid in streams:
                    widget.setText(self.recording_metrics(streams[sid]))
            if getattr(self, "_duration_label", None) is not None and self.page == "detail" and self.selected in streams:
                state = streams[self.selected]
                session = state.get("session") or {}
                active = session.get("status") in ("STARTING", "RECORDING", "RECONNECTING", "STOPPING", "FINALIZING")
                self._duration_label.setText(self.t("current_duration" if active else "last_duration",
                    n=duration(state.get("recording_seconds") if active else session.get("recorded_duration_seconds"))))
                if getattr(self, "_size_label", None) is not None:
                    size = state.get("current_file_bytes") if session.get("status") == "RECORDING" else None
                    self._size_label.setVisible(size is not None)
                    if size is not None:
                        self._size_label.setText(self.t("file_size", n=f"{size / 1024**2:.1f}"))
            return
        self._signature = signature
        self._overview_durations = {}
        self._duration_label = None
        self._size_label = None
        self.list.clear()
        self.profile_data = self.controller.profiles()
        for streamer in self.config.streamers:
            sid = streamer.screen_id
            profile = self.profile_data.get(sid, {})
            state = streams.get(sid, {})
            title = profile.get("name") or sid
            state_key = session_state(state.get("session") or {}) if sid in streams else None
            status = self.t(state_key or live_state(self.snapshot, state))
            item = QListWidgetItem()
            row = QWidget()
            row.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            h = QHBoxLayout(row)
            h.setContentsMargins(5, 5, 5, 5)
            portrait = QLabel()
            portrait.setPixmap(avatar_pixmap(self.avatars.get(sid), 36))
            h.addWidget(portrait)
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(label(title))
            text.addWidget(label("@" + sid, "muted"))
            status_text = f"{status} · {self.t('auto_short')}: {'✓' if streamer.enabled else '—'}"
            text.addWidget(label(status_text, "muted"))
            h.addLayout(text, 1)
            width = max(95, self.list.viewport().width() - 82)
            metrics = self.fontMetrics()
            height = sum(max(metrics.height(), metrics.boundingRect(
                QRect(0, 0, width, 10000), Qt.TextFlag.TextWordWrap, value).height())
                for value in (title, "@" + sid, status_text))
            item.setSizeHint(QSize(0, max(82, height + 22)))
            item.setToolTip(f"{title}\n@{sid} · {status}")
            item.setData(Qt.ItemDataRole.UserRole, sid)
            self.list.addItem(item)
            self.list.setItemWidget(item, row)
            if sid == self.selected:
                self.list.setCurrentItem(item)
            url = profile.get("image_url")
            if url and (sid, url) not in self.avatar_pending:
                self.avatar_pending.add((sid, url))
                self.controller.avatar(sid, url)
        scroll_position = self.scroll.verticalScrollBar().value()
        self._check_labels = None
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 4, 4, 4)
        layout.setSpacing(12)
        self.scroll.setWidget(body)
        self.heading.setText(self.t("diagnostics" if self.page == "logs" else self.page))
        if self.page in ("overview", "streamers"):
            if not self.config.streamers:
                card(layout).addWidget(label(self.t("empty"), "muted"))
            for streamer in self.config.streamers:
                c = card(layout)
                sid = streamer.screen_id
                row = QHBoxLayout()
                portrait = QLabel()
                portrait.setPixmap(avatar_pixmap(self.avatars.get(sid), 56))
                row.addWidget(portrait)
                info = QVBoxLayout()
                info.addWidget(label(self.profile_data.get(sid, {}).get("name") or sid, "subheading"))
                st = streams.get(sid, {})
                key = session_state(st.get("session") or {}) or live_state(self.snapshot, st)
                color = self.palette().text().color().name()
                state_label = label(f"● {self.t(key)}  ·  @{sid}  ·  {self.t('auto_short')}: {'✓' if streamer.enabled else '—'}")
                state_label.setStyleSheet("color: " + color)
                info.addWidget(state_label)
                if key == "RECORDING":
                    self._overview_durations[sid] = label(self.recording_metrics(st), "muted")
                    info.addWidget(self._overview_durations[sid])
                row.addLayout(info, 1)
                row.addWidget(button(self.t("detail"), lambda checked=False, s=sid: self.show_detail(s)))
                c.addLayout(row)
        elif self.page == "detail":
            self.detail(layout, streams)
        elif self.page == "history":
            self.history_cards(layout, self.history)
        elif self.page == "logs":
            layout.addWidget(label(self.t("diagnostic_description"), "muted"))
            report = self.diagnostic_report or {}
            if report:
                summary = card(layout)
                summary.addWidget(label(f'{report.get("version", "—")} · {report.get("os", "—")}', "muted"))
                summary.addWidget(label(f'{report.get("build", "—")} · ' + self.t(
                    "uptime", value=duration(report.get("uptime_seconds"))), "muted"))
                mode = {"token": "auth_token", "application": "auth_app"}.get(report.get("auth_mode"), "auth_none")
                summary.addWidget(label(self.t(mode) + " · " + self.t(
                    "monitor_on" if report.get("monitoring") else "monitor_off"), "muted"))
                summary.addWidget(label(self.t("last_check", value=local_time(report.get("last_api_success")))))
                if report.get("api_rate_remaining") is not None:
                    summary.addWidget(label(self.t("rate_remaining", n=report["api_rate_remaining"])))
                for tool, available in report.get("tools", {}).items():
                    summary.addWidget(label(f'{tool} · {self.t("available" if available else "unavailable")}'))
                summary.addWidget(label(self.t("worker_count", n=report.get("active_session_count", 0))))
                for state in report.get("session_states", []):
                    summary.addWidget(label(self.t(state), "muted"))
                if report.get("free_bytes") is not None:
                    summary.addWidget(label(self.t("disk", n=report["free_bytes"] // (1024**3))))
            actions = QHBoxLayout()
            actions.addWidget(button(self.t("diagnostic_refresh"), self.controller.diagnostics))
            actions.addWidget(button(self.t("diagnostic_preview"), self.preview_diagnostics))
            actions.addWidget(button(self.t("open_logs"), lambda: self.open_local_path(
                self.config.data_dir / "logs", create=True)))
            layout.addLayout(actions)
            filters = QHBoxLayout()
            search = QLineEdit()
            search.setPlaceholderText(self.t("search"))
            levels = QComboBox()
            levels.addItem(self.t("all_levels"), "")
            for level in ("INFO", "WARNING", "ERROR", "CRITICAL"):
                levels.addItem(level, level)
            filters.addWidget(search, 1)
            filters.addWidget(levels)
            layout.addLayout(filters)
            box = QPlainTextEdit()
            box.setReadOnly(True)
            def filter_logs():
                rows = (self.diagnostic_report or {}).get("logs", [])
                box.setPlainText("\n".join(" ".join(str(v) for v in row.values()) for row in rows
                    if (not levels.currentData() or row.get("severity") == levels.currentData())
                    and search.text().casefold() in str(row).casefold()) or self.t("no_logs"))
            search.textChanged.connect(filter_logs)
            levels.currentIndexChanged.connect(filter_logs)
            filter_logs()
            layout.addWidget(box, 1)
            def copy_diagnostics():
                from PySide6.QtWidgets import QApplication
                QApplication.clipboard().setText(box.textCursor().selectedText() or box.toPlainText())
            layout.addWidget(button(self.t("copy_error"), copy_diagnostics))
        layout.addStretch()
        if scroll_position and self.page == "detail":
            bar = self.scroll.verticalScrollBar()
            QTimer.singleShot(0, lambda: bar.setValue(scroll_position))

    @staticmethod
    def check_signature(check):
        return tuple(check.get(key) for key in ("last_result", "failure_reason", "auth_failed",
                                                "last_confirmed_status"))

    def recording_metrics(self, state):
        text = duration(state.get("recording_seconds"))
        size = state.get("current_file_bytes")
        return text + (" · " + self.t("file_size", n=f"{size / 1024**2:.1f}") if size is not None else "")

    def update_check_labels(self, check):
        labels = self._check_labels
        labels[0].setText(self.t("last_check", value=local_time(check.get("last_checked_at"))))
        labels[1].setText(self.t("last_success", value=local_time(check.get("last_success_at"))))
        labels[2].setText(self.t("last_result", value=self.t(check.get("last_result", "UNKNOWN"))))
        if len(labels) > 3:
            labels[3].setText(self.t("last_confirmed", status=self.t(check["last_confirmed_status"]),
                                    time=local_time(check.get("last_success_at"))))

    def show_detail(self, sid):
        self.selected, self.page = sid, "detail"
        self.nav.clearSelection()
        self.nav.setCurrentRow(-1)
        self._signature = None
        self.render()
        self.controller.read_history()

    def detail(self, layout, streams):
        sid = self.selected
        streamer = next((s for s in self.config.streamers if s.screen_id == sid), None)
        if not streamer:
            return
        p = self.profile_data.get(sid, {})
        st = streams.get(sid, {})
        session = st.get("session") or {}
        c = card(layout)
        portrait = QLabel()
        portrait.setPixmap(avatar_pixmap(self.avatars.get(sid), 80))
        profile_row = QHBoxLayout()
        profile_row.addWidget(portrait)
        identity = QVBoxLayout()
        identity.addWidget(label(p.get("name") or sid, "subheading"))
        identity.addWidget(label("@" + sid, "muted"))
        identity.addWidget(label(self.t(live_state(self.snapshot, st)), "badge"))
        profile_row.addLayout(identity, 1)
        c.addLayout(profile_row)
        check = st.get("check") or {}
        self._check_labels = [
            label(self.t("last_check", value=local_time(check.get("last_checked_at"))), "muted"),
            label(self.t("last_success", value=local_time(check.get("last_success_at"))), "muted"),
            label(self.t("last_result", value=self.t(check.get("last_result", "UNKNOWN"))), "muted"),
        ]
        for widget in self._check_labels:
            c.addWidget(widget)
        if check.get("failure_reason"):
            reason = check["failure_reason"].lower()
            key = ("auth_failed" if check.get("auth_failed") else "rate" if "rate limit" in reason or "budget" in reason
                   else "check_timeout" if "timed out" in reason else "check_network" if "network" in reason
                   else "check_failed")
            c.addWidget(label(self.t("check_failure", value=self.t(key)), "muted"))
            if check.get("last_confirmed_status"):
                confirmed = label(self.t("last_confirmed", status=self.t(check["last_confirmed_status"]),
                                         time=local_time(check.get("last_success_at"))), "muted")
                self._check_labels.append(confirmed)
                c.addWidget(confirmed)
        check_button = button(self.t("check_now"), lambda: self.controller.inspect_streamer(sid))
        self._check_button = check_button
        check_button.setEnabled(bool(self.snapshot.get("monitoring") and streamer.enabled and not st.get("checking")))
        c.addWidget(check_button)
        if session:
            c.addWidget(label(self.t(session_state(session) or "UNKNOWN")))
            if session.get("error"):
                error = redact_sensitive_text(session["error"]) or ""
                category = ("database_failed" if "sqlite" in error.lower() or "persistence" in error.lower()
                            else "media_failed" if "remux" in error.lower() or "media" in error.lower()
                            else "record_failed" if session.get("had_recording") else "record_start_failed")
                c.addWidget(label(f"{self.t(category)} · {error}", "muted"))
            if session.get("retry_number"):
                c.addWidget(label(self.t("retry_count", n=session["retry_number"]), "muted"))
            active = session.get("status") in ("STARTING", "RECORDING", "RECONNECTING", "STOPPING", "FINALIZING")
            self._duration_label = label(self.t("current_duration" if active else "last_duration",
                n=duration(st.get("recording_seconds") if active else session.get("recorded_duration_seconds"))), "muted")
            c.addWidget(self._duration_label)
            self._size_label = label("", "muted")
            size = st.get("current_file_bytes") if session.get("status") == "RECORDING" else None
            self._size_label.setVisible(size is not None)
            if size is not None:
                self._size_label.setText(self.t("file_size", n=f"{size / 1024**2:.1f}"))
            c.addWidget(self._size_label)
            if session.get("actual_quality"):
                quality = session["actual_quality"]
                key = quality.upper()
                display = self.t(key) if key in ("HLS_HIGH", "HLS_MEDIUM", "HLS_LOW", "WS_MAIN",
                                                  "WS_MOBILESOURCE", "WS_BASE") else quality
                c.addWidget(label(self.t("actual_quality", value=display), "muted"))
            c.addWidget(label(session.get("output_path") or "", "muted"))
        row = QHBoxLayout()
        row.addWidget(button(self.t("open_page"), lambda: QDesktopServices.openUrl(
            QUrl("https://twitcasting.tv/" + quote(sid, safe=":")))))
        row.addWidget(button(self.t("open_folder"), lambda: self.open_local_path(
            Path(session["output_path"]).parent if session.get("output_path") else
            streamer_directory(self.config.data_dir, sid, self.config.recordings_dir),
            create=not bool(session.get("output_path")))))
        c.addLayout(row)
        controls = QHBoxLayout()
        auto_card = card(controls)
        auto = ToggleSwitch(self.t("auto"))
        auto.setChecked(streamer.enabled)
        auto.clicked.connect(lambda checked: self.controller.enable_streamer(sid) if checked else
                             self.controller.disable_streamer(sid))
        auto_card.addWidget(auto)
        control_card = card(controls)
        start = button(self.t("record_start"), lambda: self.controller.record_control(sid, True), "primary")
        start.setEnabled(self.snapshot.get("monitoring", False) and streamer.enabled and st.get("live_status") == "LIVE"
                         and session.get("status") != "RECORDING")
        start.setToolTip(self.t("record_hint"))
        stop = button(self.t("record_stop"), lambda: self.controller.record_control(sid, False))
        stop.setEnabled(session.get("status") in ("STARTING", "RECORDING", "RECONNECTING"))
        row = QHBoxLayout()
        row.addWidget(start)
        row.addWidget(stop)
        control_card.addLayout(row)
        if not start.isEnabled():
            control_card.addWidget(label(self.t("record_hint"), "muted"))
        layout.addLayout(controls)
        c.addWidget(button(self.t("quality") + " · " + self.t("edit"), self.quality))
        c.addWidget(button(self.t("refresh"), lambda: self.lookup(sid, False)))
        c.addWidget(button(self.t("remove"), self.remove, "danger"))
        recent = card(layout)
        recent.addWidget(label(self.t("recent"), "subheading"))
        self.history_cards(recent, [h for h in self.history if h["streamer"] == sid][:5])

    def history_cards(self, layout, entries):
        if not entries:
            layout.addWidget(label(self.t("no_history"), "muted"))
        for entry in entries:
            c = card(layout) if self.page == "history" else None
            target = c or layout
            target.addWidget(label(f"{entry['streamer']} · {self.t(entry['status'])}", "subheading"))
            target.addWidget(label(entry.get("modified", ""), "muted"))
            if entry.get("size_bytes") is not None:
                target.addWidget(label(self.t("file_size", n=f"{entry['size_bytes']/1024**2:.1f}"), "muted"))
            if entry.get("media_duration") is not None:
                target.addWidget(label(self.t("media_duration", n=duration(entry["media_duration"])), "muted"))
            segments = entry.get("segments") or []
            target.addWidget(label(self.t("segments", n=len(segments))))
            retries = entry.get("retries", max(0, len(segments) - 1))
            target.addWidget(label(self.t("retry_count", n=retries), "muted"))
            if entry.get("processing"):
                target.addWidget(label(self.t("processing_result") + " · " + entry["processing"], "muted"))
            if retries or len(segments) > 1:
                target.addWidget(label(self.t("gap"), "muted"))
            target.addWidget(label(entry.get("path", ""), "muted"))
            target.addWidget(button(self.t("open_folder"), lambda checked=False, p=entry.get("path"):
                                    self.open_local_path(Path(p).parent) if p else None))
            target.addWidget(button(self.t("open_file"), lambda checked=False, p=entry.get("path"):
                                    self.open_local_path(p) if p else None))
            if segments:
                for seg in segments:
                    target.addWidget(label(segment_description(seg, self.t), "muted"))
                    path = seg.get("path", "")
                    target.addWidget(label(path, "muted"))
                    target.addWidget(button(self.t("source"), lambda checked=False, p=path:
                                            self.open_local_path(Path(p).parent) if p else None))
            if entry.get("error"):
                code, _, detail = entry["error"].partition(": ")
                summary = self.t("err_" + code[4:].lower()) if code.startswith("TCR_") else ""
                target.addWidget(label(f"{summary} · {detail}" if summary else entry["error"], "muted"))

    def add(self):
        value = self.input.text()
        try:
            parse_identifier(value)
        except ValueError:
            self.warn("invalid")
            return
        self.lookup(value, True)

    def lookup(self, value, add):
        if self.controller.auth_info["mode"] == "none":
            self.pending_add = value if add else None
            if not self.auth():
                self.pending_add = None
            return
        self.status.setText(self.t("searching"))
        self.add_btn.setEnabled(False)
        self.controller.lookup_profile(value, add=add)

    def start(self):
        if self.controller.auth_info["mode"] == "none":
            self.auth()
            return
        credentials = getattr(self.controller, "_credentials", None)
        if credentials:
            self.controller.start_monitoring(credentials)

    def stop(self):
        self.status.setText(self.t("stopping"))
        self.controller.stop_monitoring()

    def preview_diagnostics(self):
        if self.diagnostic_report is None:
            self.controller.diagnostics()
            return
        import json
        dialog = QDialog(self)
        dialog.setWindowTitle(self.t("diagnostic_preview"))
        dialog.resize(650, 480)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(self.t("diagnostic_description"), "muted"))
        preview = QPlainTextEdit()
        preview.setReadOnly(True)
        preview.setPlainText(json.dumps(self.diagnostic_report, ensure_ascii=False, indent=2))
        layout.addWidget(preview, 1)

        def save_report():
            path, _ = QFileDialog.getSaveFileName(dialog, self.t("diagnostic_export"),
                                                  "diagnostics.json", "JSON (*.json)")
            if path:
                self.controller.export_diagnostics(path, self.diagnostic_report)
                dialog.accept()

        actions = QHBoxLayout()
        actions.addWidget(button(self.t("diagnostic_export"), save_report))
        actions.addWidget(button(self.t("close"), dialog.reject))
        layout.addLayout(actions)
        dialog.exec()

    def settings(self):
        if not self.config:
            return
        quality_only = bool(self.snapshot.get("monitoring") or self.snapshot.get("active_sessions"))
        dialog = Settings(self.config, self.controller.payload, self.language, self, quality_only=quality_only)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if quality_only:
                if dialog.theme.currentData() != self.config.theme:
                    self.controller.set_theme(dialog.theme.currentData())
                self.controller.set_default_quality(tuple(dialog.quality.currentData()))
            else:
                self.controller.save_config(dialog.value())
        elif dialog.open_auth:
            self.auth()

    def auth(self):
        dialog = Authentication(self.language, self.controller.auth_info, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.result_value:
            return False
        mode, client, secret, persist = dialog.result_value
        if mode == "oauth":
            self.status.setText(self.t("working"))
            self.controller.authorize(client, secret, persist)
        elif mode == "public":
            self.status.setText(self.t("working"))
            self.controller.authorize_public(persist)
        else:
            credentials = (ApiCredentials(client, secret) if mode == "basic" else
                           ApiCredentials(access_token=client) if mode == "token" else None)
            self.controller.set_auth(credentials, persist=persist and mode == "token")
        return True

    def quality(self):
        streamer = next(s for s in self.config.streamers if s.screen_id == self.selected)
        dialog = QDialog(self)
        dialog.setWindowTitle(self.t("quality"))
        layout = QVBoxLayout(dialog)
        choice = quality_choice(self.t, streamer.quality_preference, inherit=True)
        layout.addWidget(choice)
        layout.addWidget(label(self.t("quality_next"), "muted"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            p = self.controller.payload
            for s in p["streamers"]:
                if s["screen_id"] == self.selected:
                    s["quality_preference"] = list(choice.currentData())
            self.controller.save_streamers(p)

    def open_local_path(self, path, *, create=False):
        if not path:
            self.warn("folder_failed")
            return
        self.controller.prepare_open_path(path, create)

    def remove(self):
        if QMessageBox.question(self, self.t("remove"), self.t("confirm_remove")) != QMessageBox.StandardButton.Yes:
            return
        p = self.controller.payload
        p["streamers"] = [s for s in p["streamers"] if s["screen_id"] != self.selected]
        self.controller.save_streamers(p)

    def result(self, name, value):
        if name == "open_path":
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(value)):
                self.warn("folder_failed")
            return
        if name == "shutdown":
            if value:
                self._allow_close = True
                self.close()
            else:
                self._closing = False
                self.warn("stop_failed")
            return
        if name == "oauth_result":
            credentials, expiry, persist = value
            self.controller.set_auth(credentials, expiry, persist)
            return
        if name == "auth":
            self._signature = None
            self.render()
            if value["mode"] != "none":
                self.controller.refresh_missing_profiles()
            if self.pending_add:
                pending, self.pending_add = self.pending_add, None
                self.lookup(pending, True)
            return
        if name == "avatar":
            sid, data = value
            if data:
                self.avatars[sid] = data
            else:
                return
        elif name == "profile_add":
            self.selected, self.page = value.screen_id, "detail"
            self.input.clear()
            self.add_btn.setEnabled(True)
            self.controller.read_history()
        elif name == "history":
            self.history = value
        elif name == "logs":
            self.log_text = value
        elif name == "diagnostics":
            self.diagnostic_report = value
        elif name == "diagnostics_saved":
            self.status.setText(self.t("diagnostic_saved"))
            return
        elif name in ("_config", "save_config", "streamers", "profile_refresh", "enable_streamer", "disable_streamer"):
            self.config = self.controller.config
            if self.config:
                self.language = self.config.language
            if name == "streamers" and self.selected and not any(s.screen_id == self.selected for s in self.config.streamers):
                self.selected, self.page = None, "overview"
        elif name == "language":
            return
        old_theme = self.config.theme if self.config else None
        self.config = self.controller.config
        if self.config:
            self.setStyleSheet(stylesheet(self.config.theme))
            if old_theme != self.config.theme:
                self.retranslate()
        self.profile_data = self.controller.profiles()
        self._signature = None
        self.render()
        self.controller.request_snapshot()

    def error(self, name, message):
        if name == "_config":
            from twitcasting_recorder.errors import safe_detail
            self.language = getattr(self.controller, "start_language", self.language)
            message = (self.t("instance_busy") if "instance_busy" in message else
                       self.t("startup_failure") + "\n" + safe_detail(message))
        self.add_btn.setEnabled(True)
        display_message = re.sub(r"^TCR_[A-Z_]+:\s*", "", message)
        path_code = display_message.partition(":")[0]
        if path_code in {"path_invalid", "path_runtime", "path_system", "path_overlap",
                         "path_unavailable", "path_access", "path_space"}:
            message = display_message = self.t(path_code)
        key = {"Account already added": "duplicate", "Account not found": "notfound",
               "Authentication failed": "auth_failed", "API rate limit reached": "rate",
               "Profile lookup failed": "lookup_failed"}.get(display_message, "error")
        if "sqlite" in message.lower() or "persistence" in message.lower():
            key = "database_failed"
        elif "remux" in message.lower() or "media processing" in message.lower():
            key = "media_failed"
        elif name == "record_control" and key == "error":
            key = "record_failed"
        if name == "oauth_result":
            key = "denied" if "denied" in message.lower() or "canceled" in message.lower() else "auth_failed"
        dialog = QDialog(self)
        dialog.setWindowTitle(self.t("error"))
        dialog.resize(560, 300)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(self.t(key), "subheading"))
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText(redact_sensitive_text(message or self.t(key)))
        layout.addWidget(details, 1)
        actions = QHBoxLayout()
        actions.addWidget(button(self.t("copy_error"), lambda: __import__(
            "PySide6.QtWidgets", fromlist=["QApplication"]).QApplication.clipboard().setText(details.toPlainText())))
        actions.addWidget(button(self.t("close"), dialog.accept))
        layout.addLayout(actions)
        dialog.exec()
        if name == "_config":
            self.controller.close_executor()
            from PySide6.QtWidgets import QApplication
            QApplication.quit()

    def warn(self, key):
        QMessageBox.warning(self, self.t("error"), self.t(key))

    def closeEvent(self, event):
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        if self._closing:
            return
        self._closing = True
        self.status.setText(self.t("stopping"))
        self.controller.shutdown()
