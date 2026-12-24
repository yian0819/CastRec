"""Windows tray, first-run guide and notification presentation."""
from PySide6.QtCore import QObject, QEvent, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
    QStyle, QSystemTrayIcon, QVBoxLayout)

from twitcasting_recorder.i18n import LANGUAGES, translate
from twitcasting_recorder.path_policy import cloud_sync_path


class FirstRun(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.t = window.t
        self.setWindowTitle(self.t("first_run"))
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.t("first_intro")))
        form = QFormLayout()
        self.language = QComboBox()
        for code, name in LANGUAGES.items():
            self.language.addItem(name, code)
        form.addRow(self.t("language"), self.language)
        row = QHBoxLayout()
        self.directory = QLineEdit(str(window.config.recording_root))
        row.addWidget(self.directory)
        browse = QPushButton(self.t("browse"))
        browse.clicked.connect(self.browse)
        row.addWidget(browse)
        form.addRow(self.t("recordings_dir"), row)
        self.cloud_warning = QLabel(self.t("path_cloud_warning"))
        self.cloud_warning.setWordWrap(True)
        form.addRow(self.cloud_warning)
        self.directory.textChanged.connect(lambda value: self.cloud_warning.setVisible(cloud_sync_path(value)))
        self.cloud_warning.setVisible(cloud_sync_path(self.directory.text()))
        self.streamer = QLineEdit()
        self.streamer.setPlaceholderText(self.t("input"))
        form.addRow(self.t("add"), self.streamer)
        layout.addLayout(form)
        self.monitor = QCheckBox(self.t("monitor_start"))
        layout.addWidget(self.monitor)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(self.t("continue"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.t("cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(520, 240)

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, self.t("recordings_dir"), self.directory.text())
        if path:
            self.directory.setText(path)


class DesktopIntegration(QObject):
    def __init__(self, window, controller, *, first_run=False, hidden=False, auto_monitor=False):
        super().__init__(window)
        self.window, self.controller = window, controller
        self.first_run, self.hidden, self.auto_monitor = first_run, hidden, auto_monitor
        self.quitting = False
        self.guard = QTimer(self)
        self.guard.setInterval(3000)
        self.guard.timeout.connect(self.check_tray)
        self.explained = False
        self.previous = {}
        self.previous_disk = False
        self.sessions = {}
        self.finished = set()
        self.expiry_notice = False
        self.pending = None
        self.tray = QSystemTrayIcon(window.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon), self)
        self.menu = QMenu(window)
        self.open_action = self.menu.addAction("")
        self.open_action.triggered.connect(self.restore)
        self.start_action = self.menu.addAction("")
        self.start_action.triggered.connect(window.start)
        self.stop_action = self.menu.addAction("")
        self.stop_action.triggered.connect(window.stop)
        self.quit_action = self.menu.addAction("")
        self.quit_action.triggered.connect(self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.setToolTip("CastRec")
        self.tray.activated.connect(lambda reason: self.restore() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.available = QSystemTrayIcon.isSystemTrayAvailable()
        window.installEventFilter(self)
        controller.config_ready.connect(self.loaded)
        controller.snapshot_ready.connect(self.snapshot)
        controller.task_result.connect(self.result)
        self.relabel()

    def relabel(self):
        t = self.window.t
        for action, key in ((self.open_action, "open_window"), (self.start_action, "monitor_start"),
                (self.stop_action, "monitor_stop"), (self.quit_action, "safe_exit")):
            action.setText(t(key))

    def loaded(self, config, payload):
        if self.available:
            self.tray.show()
        self.relabel()
        if self.hidden and self.can_hide() and not self.first_run:
            self.window.hide()
            self.guard.start()
        if self.first_run:
            self.first_run = False
            QTimer.singleShot(0, self.guide)
        elif self.auto_monitor:
            self.auto_monitor = False
            if self.controller.auth_info["mode"] != "none" and config.enabled_streamers:
                self.window.start()
            else:
                self.restore()

    def guide(self):
        dialog = FirstRun(self.window)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        p = self.controller.payload
        p.setdefault("ui", {})["language"] = dialog.language.currentData()
        p.setdefault("paths", {})["recordings_dir"] = dialog.directory.text().strip() or None
        self.pending = (dialog.streamer.text().strip(), dialog.monitor.isChecked())
        self.controller.save_config(p)

    def result(self, name, value):
        if name == "history" and self.finished:
            for entry in value:
                if entry.get("session_id") in self.finished:
                    self.notice(entry["streamer"], self.window.t(
                        "COMPLETED" if entry.get("status") == "COMPLETED" else "ERROR"))
            self.finished.clear()
        if name == "save_config" and self.pending is not None:
            if self.controller.auth_info["mode"] == "none":
                if not self.window.auth():
                    self.pending = None
                return
            self.continue_guide()
        elif name == "auth" and self.pending is not None:
            self.continue_guide()
        elif name == "profile_add" and self.pending is not None:
            _, monitor = self.pending
            self.pending = None
            if monitor:
                self.window.start()

    def continue_guide(self):
        streamer, monitor = self.pending
        self.pending = None
        if streamer:
            self.pending = (streamer, monitor)
            self.window.lookup(streamer, True)
        elif monitor:
            self.window.start()

    def check_tray(self):
        if self.window.isVisible() or self.window._closing:
            self.guard.stop()
        elif not self.can_hide():
            self.restore()

    def can_hide(self):
        return (self.available and QSystemTrayIcon.isSystemTrayAvailable()
                and self.tray.isVisible() and not self.tray.icon().isNull())

    def hide_in_tray(self):
        if not self.can_hide() or self.quitting or self.window._closing:
            return
        self.window.hide()
        self.guard.start()
        if not self.explained:
            self.explained = True
            self.tray.showMessage("CastRec", self.window.t("tray_running"))

    def restore(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def quit(self):
        self.quitting = True
        self.restore()
        self.window.close()

    def eventFilter(self, obj, event):
        if (obj is self.window and event.type() == QEvent.Type.WindowStateChange and self.can_hide()
                and self.window.isMinimized()
                and (self.controller.payload or {}).get("ui", {}).get("minimize_tray", True)):
            QTimer.singleShot(0, lambda: self.hide_in_tray() if self.window.isMinimized() else None)
        if obj is self.window and event.type() == QEvent.Type.Close and not self.quitting:
            p = self.controller.payload or {}
            if self.can_hide() and not self.window._closing and p.get("ui", {}).get("tray_close", False):
                event.ignore()
                self.hide_in_tray()
                return True
        return super().eventFilter(obj, event)

    def snapshot(self, snapshot):
        self.relabel()
        monitoring = snapshot.get("monitoring", False)
        active = len(snapshot.get("active_sessions", []))
        self.tray.setToolTip(f"CastRec · {self.window.t('recording_count', n=active)}")
        self.start_action.setEnabled(not monitoring)
        self.stop_action.setEnabled(monitoring or bool(active))
        p = self.controller.payload or {}
        notify = p.get("ui", {}).get("notifications", True)
        current = {sid: value.get("live_status") for sid, value in snapshot.get("streamers", {}).items()}
        if notify and self.available and self.previous:
            for sid, state in current.items():
                if state == "LIVE" and self.previous.get(sid) != "LIVE":
                    self.tray.showMessage("CastRec", f"{sid} · {self.window.t('LIVE')}")
        sessions = {}
        for sid, stream in snapshot.get("streamers", {}).items():
            session = stream.get("session") or {}
            key = session.get("session_id")
            if key:
                if session.get("status") not in ("COMPLETED", "ERROR", "NEEDS_REVIEW"):
                    sessions[key] = sid
                if key not in self.sessions and session.get("status") == "RECORDING":
                    self.notice(sid, self.window.t("RECORDING"))
                if key in self.sessions and session.get("status") in ("COMPLETED", "ERROR", "NEEDS_REVIEW"):
                    self.finished.add(key)
                    self.controller.read_history()
        ended = set(self.sessions) - set(sessions)
        if ended:
            self.finished.update(ended)
            self.controller.read_history()
        self.sessions = sessions
        config = self.controller.config
        free = snapshot.get("free_gib")
        low = bool(config and free is not None and free * 1024**3 < config.minimum_free_space_bytes)
        if low and not self.previous_disk:
            self.notice("CastRec", self.window.t("space"))
        self.previous_disk = low
        auth = self.controller.auth_info
        import time
        expiring = bool(auth.get("expiry") and auth["expiry"] < time.time() + 86400)
        if (expiring or auth.get("expired")) and not self.expiry_notice:
            self.notice("CastRec", self.window.t("expired" if auth.get("expired") else "expiring"))
        self.expiry_notice = expiring or bool(auth.get("expired"))
        self.previous = current

    def notice(self, title, message):
        if self.available and (self.controller.payload or {}).get("ui", {}).get("notifications", True):
            self.tray.showMessage(title, message)
