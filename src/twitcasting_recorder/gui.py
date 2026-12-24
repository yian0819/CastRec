"""PySide6 desktop user interface; business work stays in GuiController/RecorderService."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPlainTextEdit, QPushButton, QDoubleSpinBox, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from twitcasting_recorder.api_client import ApiCredentials
from twitcasting_recorder.config import AppConfig, ConfigurationError, SCREEN_ID_PATTERN, StreamerConfig
from twitcasting_recorder.gui_controller import GuiController
from twitcasting_recorder.security import redact_sensitive_text
from twitcasting_recorder.session import SessionStatus


APP_STYLE = """
QMainWindow, QDialog { background: #f4f7fb; }
QWidget { color: #182235; font-family: 'Segoe UI'; font-size: 10pt; }
QLabel#title { font-size: 22pt; font-weight: 700; color: #14233b; }
QLabel#subtitle { color: #65748b; }
QLabel#section { font-size: 12pt; font-weight: 650; }
QPushButton { background: #ffffff; border: 1px solid #ccd5e1; border-radius: 7px; padding: 8px 13px; }
QPushButton:hover { background: #eaf0f8; }
QPushButton:disabled { color: #9aa6b5; background: #eef1f5; }
QPushButton#primary { color: white; background: #2563eb; border: 0; font-weight: 650; }
QPushButton#primary:hover { background: #1d4ed8; }
QPushButton#danger { color: #9f2525; }
QTableWidget { background: white; border: 1px solid #d9e1eb; border-radius: 9px; gridline-color: #edf1f6; selection-background-color: #dbeafe; selection-color: #13233b; }
QHeaderView::section { background: #eef3f8; color: #40516a; padding: 9px; border: 0; border-bottom: 1px solid #d9e1eb; font-weight: 650; }
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: white; border: 1px solid #cbd5e1; border-radius: 6px; padding: 6px; }
QStatusBar { background: #eaf0f7; color: #43536a; }
"""


class CredentialDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("TwitCasting API credentials")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Credentials stay in memory for this run and are never saved to config or logs."))
        form = QFormLayout()
        self.client_id = QLineEdit()
        self.client_secret = QLineEdit()
        self.client_secret.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Client ID", self.client_id)
        form.addRow("Client Secret", self.client_secret)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def credentials(self) -> ApiCredentials | None:
        if self.exec() != QDialog.DialogCode.Accepted:
            return None
        client_id = self.client_id.text().strip()
        secret = self.client_secret.text()
        if not client_id or not secret:
            QMessageBox.warning(self, "Credentials required", "Enter both Client ID and Client Secret.")
            return None
        return ApiCredentials(client_id, secret)


class StreamerDialog(QDialog):
    def __init__(self, parent=None, streamer: StreamerConfig | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit streamer" if streamer else "Add streamer")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.screen_id = QLineEdit(streamer.screen_id if streamer else "")
        self.enabled = QCheckBox("Monitor this streamer")
        self.enabled.setChecked(streamer.enabled if streamer else True)
        self.qualities = QLineEdit(", ".join(streamer.quality_preference) if streamer else "")
        self.qualities.setPlaceholderText("Streamlink names from Probe, e.g. high, live")
        form.addRow("Screen ID", self.screen_id)
        form.addRow("", self.enabled)
        form.addRow("Quality preference", self.qualities)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate(self):
        value = self.screen_id.text().strip()
        if not SCREEN_ID_PATTERN.fullmatch(value):
            QMessageBox.warning(self, "Invalid screen ID", "Use 1–100 ASCII letters, digits, or underscores.")
            return
        qualities = self.quality_preference
        if any(not quality for quality in qualities) or len(set(qualities)) != len(qualities):
            QMessageBox.warning(self, "Invalid quality list", "Enter distinct, non-empty Streamlink names.")
            return
        self.accept()

    @property
    def quality_preference(self) -> tuple[str, ...]:
        return tuple(part.strip() for part in self.qualities.text().split(",") if part.strip())

    def value(self) -> StreamerConfig:
        return StreamerConfig(self.screen_id.text().strip(), self.enabled.isChecked(), self.quality_preference)


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        path_row = QWidget()
        path_layout = QHBoxLayout(path_row)
        path_layout.setContentsMargins(0, 0, 0, 0)
        self.data_dir = QLineEdit(str(config.data_dir))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        path_layout.addWidget(self.data_dir, 1)
        path_layout.addWidget(browse)
        self.poll_interval = QSpinBox()
        self.poll_interval.setRange(5, 3600)
        self.poll_interval.setValue(config.poll_interval_seconds)
        self.minimum_gb = QDoubleSpinBox()
        self.minimum_gb.setRange(0.1, 100000)
        self.minimum_gb.setDecimals(1)
        self.minimum_gb.setValue(config.minimum_free_space_bytes / 1024**3)
        self.low_disk_action = QComboBox()
        self.low_disk_action.addItems(["STOP_SAFELY", "WARN_ONLY"])
        self.low_disk_action.setCurrentText(config.low_disk_action)
        self.retries = QSpinBox()
        self.retries.setRange(0, 2147483647)
        self.retries.setValue(min(config.max_reconnect_attempts, 2147483647))
        self.retry_delay = QSpinBox()
        self.retry_delay.setRange(1, 3600)
        self.retry_delay.setValue(config.reconnect_delay_seconds)
        self.container = QComboBox()
        self.container.addItems(["mp4", "mkv"])
        self.container.setCurrentText(config.target_container)
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setRange(0, 1000000)
        self.tolerance.setDecimals(2)
        self.tolerance.setValue(config.duration_tolerance_seconds)
        self.tools_dir = QLineEdit(config.media_tools_dir or "")
        self.tools_dir.setPlaceholderText("Leave empty to use PATH")
        tools_browse = QPushButton("Browse…")
        tools_row = QWidget()
        tools_layout = QHBoxLayout(tools_row)
        tools_layout.setContentsMargins(0, 0, 0, 0)
        tools_layout.addWidget(self.tools_dir, 1)
        tools_layout.addWidget(tools_browse)
        tools_browse.clicked.connect(self._browse_tools)
        form.addRow("Recording data directory", path_row)
        form.addRow("API poll interval (seconds)", self.poll_interval)
        form.addRow("Minimum free space (GiB)", self.minimum_gb)
        form.addRow("Low disk action", self.low_disk_action)
        form.addRow("Maximum reconnect attempts", self.retries)
        form.addRow("Reconnect delay (seconds)", self.retry_delay)
        form.addRow("Target container", self.container)
        form.addRow("Duration tolerance per segment (seconds)", self.tolerance)
        form.addRow("FFmpeg / FFprobe directory", tools_row)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse(self):
        directory = QFileDialog.getExistingDirectory(self, "Choose recording directory", self.data_dir.text())
        if directory:
            self.data_dir.setText(directory)

    def _browse_tools(self):
        directory = QFileDialog.getExistingDirectory(self, "Choose FFmpeg / FFprobe directory", self.tools_dir.text())
        if directory:
            self.tools_dir.setText(directory)

    def _validate(self):
        if not self.data_dir.text().strip():
            QMessageBox.warning(self, "Invalid path", "Recording data directory cannot be empty.")
            return
        self.accept()

    def apply_to(self, payload: dict) -> dict:
        updated = dict(payload)
        updated["paths"] = dict(payload.get("paths", {}), data_dir=self.data_dir.text().strip())
        updated["monitor"] = dict(payload.get("monitor", {}),
                                  poll_interval_seconds=self.poll_interval.value())
        updated["media"] = dict(payload.get("media", {}),
                                minimum_free_space_gb=self.minimum_gb.value(),
                                low_disk_action=self.low_disk_action.currentText(),
                                target_container=self.container.currentText(),
                                duration_tolerance_seconds=self.tolerance.value(),
                                tools_dir=self.tools_dir.text().strip() or None)
        updated["recorder"] = dict(payload.get("recorder", {}),
                                   max_reconnect_attempts=self.retries.value(),
                                   reconnect_delay_seconds=self.retry_delay.value())
        return updated


class HistoryDialog(QDialog):
    def __init__(self, entries: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Recording history")
        self.resize(980, 520)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 5)
        self.entries = entries
        self.table.setHorizontalHeaderLabels(["Streamer", "Modified", "Result", "File path", "Error / state note"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for entry in entries:
            row = self.table.rowCount()
            self.table.insertRow(row)
            outcome = entry["outcome"]
            if entry.get("segments"):
                outcome += f" · {len(entry['segments'])} segments"
            retries = sum(1 for segment in entry.get("segments", []) if segment.get("retry_number", 0) > 0)
            if retries:
                outcome += f" · {retries} retries · possible broadcast gaps"
            for column, value in enumerate((entry["streamer"], entry["modified"], outcome,
                                            entry["path"], entry.get("error") or "")):
                self.table.setItem(row, column, QTableWidgetItem(redact_sensitive_text(str(value)) or ""))
        self.table.doubleClicked.connect(self.open_selected_folder)
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        open_button = QPushButton("Open containing folder")
        open_button.clicked.connect(self.open_selected_folder)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.accept)
        buttons.addWidget(open_button)
        details = QPushButton("View source segments")
        details.clicked.connect(self.show_segments)
        buttons.addWidget(details)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

    def show_segments(self):
        row = self.table.currentRow()
        if row < 0:
            return
        segments = self.entries[row].get("segments", [])
        text = "\n".join(f"{s['number']:03d} · {s['status']} · {s['path']} · {s.get('reason') or ''}"
                         for s in segments) or "No source segments recorded."
        QMessageBox.information(self, "Source segments", text)

    def open_selected_folder(self):
        row = self.table.currentRow()
        if row < 0:
            return
        path = Path(self.table.item(row, 3).text())
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))):
            QMessageBox.warning(self, "Could not open folder", f"Could not open {path.parent}")


class LogsDialog(QDialog):
    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Application logs")
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        self.viewer = QPlainTextEdit()
        self.viewer.setReadOnly(True)
        self.viewer.setPlainText(text or "No log entries yet.")
        layout.addWidget(self.viewer)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)


class MainWindow(QMainWindow):
    def __init__(self, controller: GuiController, *, credential_provider=None):
        super().__init__()
        self.controller = controller
        self.credential_provider = credential_provider or self._prompt_credentials
        self._config: AppConfig | None = None
        self._payload: dict | None = None
        self._allow_close = False
        self._close_pending = False
        self._closing_from_task = False
        self._service_starting = False
        self._status_override: str | None = None
        self._loaded = False
        self.setWindowTitle("CastRec")
        self.resize(1260, 760)
        self.setMinimumSize(980, 600)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(15)

        heading = QHBoxLayout()
        titles = QVBoxLayout()
        title = QLabel("CastRec")
        title.setObjectName("title")
        subtitle = QLabel("Independent monitoring and recording for every enabled streamer")
        subtitle.setObjectName("subtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        heading.addLayout(titles, 1)
        self.start_button = QPushButton("Start monitoring")
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self._start_monitoring)
        self.stop_button = QPushButton("Stop all")
        self.stop_button.setObjectName("danger")
        self.stop_button.clicked.connect(self._stop_monitoring)
        heading.addWidget(self.start_button)
        heading.addWidget(self.stop_button)
        layout.addLayout(heading)

        section_row = QHBoxLayout()
        section = QLabel("Dashboard")
        section.setObjectName("section")
        self.status_label = QLabel("Loading configuration…")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        section_row.addWidget(section)
        section_row.addStretch(1)
        section_row.addWidget(self.status_label)
        layout.addLayout(section_row)

        self.table = QTableWidget(0, 7)
        self.table.setObjectName("dashboardTable")
        self.table.setHorizontalHeaderLabels(["Streamer", "Monitor", "Live state", "Recording", "Duration", "Output file", "Error"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._update_controls)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table, 1)

        controls = QHBoxLayout()
        self.add_button = QPushButton("Add streamer")
        self.edit_button = QPushButton("Edit")
        self.delete_button = QPushButton("Delete")
        self.toggle_button = QPushButton("Enable / disable")
        self.stop_streamer_button = QPushButton("Stop streamer")
        self.settings_button = QPushButton("Settings")
        self.history_button = QPushButton("Recording history")
        self.logs_button = QPushButton("Logs")
        for button in (self.add_button, self.edit_button, self.delete_button,
                       self.toggle_button, self.stop_streamer_button):
            controls.addWidget(button)
        controls.addStretch(1)
        controls.addWidget(self.settings_button)
        controls.addWidget(self.history_button)
        controls.addWidget(self.logs_button)
        layout.addLayout(controls)

        self.add_button.clicked.connect(self._add_streamer)
        self.edit_button.clicked.connect(self._edit_streamer)
        self.delete_button.clicked.connect(self._delete_streamer)
        self.toggle_button.clicked.connect(self._toggle_streamer)
        self.stop_streamer_button.clicked.connect(self._stop_selected_streamer)
        self.settings_button.clicked.connect(self._settings)
        self.history_button.clicked.connect(self._history)
        self.logs_button.clicked.connect(self._logs)
        self.table.itemDoubleClicked.connect(lambda *_: self._edit_streamer())

        self.controller.config_ready.connect(self._config_loaded)
        self.controller.snapshot_ready.connect(self._snapshot_updated)
        self.controller.task_result.connect(self._task_result)
        self.controller.task_error.connect(self._task_error)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(1000)
        self.refresh_timer.timeout.connect(self.controller.request_snapshot)
        self.refresh_timer.start()
        self.controller.load_configuration()

    def _prompt_credentials(self):
        return CredentialDialog(self).credentials()

    def _config_loaded(self, config: AppConfig, payload: dict):
        self._config, self._payload = config, payload
        self._loaded = True
        self._render_snapshot(None)
        self._update_controls()

    def _snapshot_updated(self, snapshot: dict):
        self._render_snapshot(snapshot)

    def _render_snapshot(self, snapshot: dict | None):
        if self._config is None:
            return
        if snapshot is None:
            states = {streamer.screen_id: {"enabled": streamer.enabled, "live_status": "UNKNOWN",
                                           "message": "Monitoring has not started", "session": None,
                                           "recording_seconds": 0}
                      for streamer in self._config.streamers}
            monitoring = False
        else:
            states = snapshot.get("streamers", {})
            monitoring = snapshot.get("monitoring", False)
        selected = self._selected_screen_id()
        self.table.setRowCount(0)
        for streamer in self._config.streamers:
            info = states.get(streamer.screen_id, {})
            session = info.get("session") or {}
            row = self.table.rowCount()
            self.table.insertRow(row)
            live = info.get("live_status", "UNKNOWN")
            recording = session.get("status", "—")
            if recording == "RECONNECTING":
                recording += f" ({session.get('retry_number', 0)} · waiting)"
            elif recording == "FINALIZING" and session.get("phase") == "MEDIA_PROCESSING":
                recording += " · Media processing"
            if session.get("retry_number", 0) and session.get("status") != "RECONNECTING":
                recording += f" · retry {session['retry_number']} · {session.get('segment_count', 0)} segments · possible gaps"
            duration = (_format_duration(info.get("recording_seconds", 0))
                        if session.get("status") == "RECORDING" else "—")
            output = session.get("output_path", "")
            error = redact_sensitive_text(
                session.get("error") or (info.get("message", "") if live == "ERROR" else "")
            ) or ""
            values = (streamer.screen_id, "Enabled" if info.get("enabled", streamer.enabled) else "Disabled",
                      live, recording, duration, output, error)
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 5 and value:
                    item.setToolTip(str(value))
                if column == 2:
                    item.setForeground({"LIVE": Qt.GlobalColor.darkGreen,
                                        "OFFLINE": Qt.GlobalColor.darkGray,
                                        "UNKNOWN": Qt.GlobalColor.darkYellow,
                                        "ERROR": Qt.GlobalColor.darkRed}.get(live, Qt.GlobalColor.black))
                if column == 3 and recording == "ERROR":
                    item.setForeground(Qt.GlobalColor.darkRed)
                if column in (0, 1, 2, 3, 4):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, column, item)
            if streamer.screen_id == selected:
                self.table.selectRow(row)
        if self._status_override is None:
            self.status_label.setText("Monitoring active" if monitoring else
                                      f"{len(self._config.streamers)} configured streamer(s)")
        self._update_controls(monitoring)

    def _update_controls(self, monitoring: bool | None = None):
        if not self._loaded:
            for button in (self.start_button, self.stop_button, self.add_button, self.edit_button,
                           self.delete_button, self.toggle_button, self.stop_streamer_button,
                           self.settings_button, self.history_button, self.logs_button):
                button.setEnabled(False)
            return
        if monitoring is None:
            service = self.controller.current_service
            monitoring = bool(service and service.snapshot().get("monitoring"))
        self.start_button.setEnabled(not monitoring and bool(self._config.enabled_streamers))
        self.stop_button.setEnabled(monitoring)
        self.add_button.setEnabled(not monitoring)
        self.edit_button.setEnabled(not monitoring and self.table.currentRow() >= 0)
        self.delete_button.setEnabled(not monitoring and self.table.currentRow() >= 0)
        self.toggle_button.setEnabled(self.table.currentRow() >= 0)
        self.stop_streamer_button.setEnabled(monitoring and self.table.currentRow() >= 0)
        self.settings_button.setEnabled(not monitoring)
        self.history_button.setEnabled(True)
        self.logs_button.setEnabled(True)

    def _selected_screen_id(self) -> str | None:
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return item.text() if item else None

    def _start_monitoring(self):
        if self._config is None or not self._config.enabled_streamers:
            self._show_error("Enable at least one streamer before starting monitoring.")
            return
        credentials = self.credential_provider()
        if credentials is None:
            return
        self.start_button.setEnabled(False)
        self._service_starting = True
        self._set_status("Starting monitor…")
        self.controller.start_monitoring(credentials)

    def _stop_monitoring(self):
        self.stop_button.setEnabled(False)
        self._set_status("Stopping sessions safely…")
        self.controller.stop_monitoring()

    def _add_streamer(self):
        if not self._editing_allowed():
            return
        dialog = StreamerDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        streamer = dialog.value()
        if any(item.screen_id.casefold() == streamer.screen_id.casefold()
               for item in self._config.streamers):
            self._show_error("That screen ID is already configured.")
            return
        payload = self.controller.payload or self._payload
        payload["streamers"] = list(payload.get("streamers", [])) + [_streamer_payload(streamer)]
        self.controller.save_config(payload)

    def _edit_streamer(self):
        if not self._editing_allowed():
            return
        screen_id = self._selected_screen_id()
        streamer = next((item for item in self._config.streamers if item.screen_id == screen_id), None)
        if streamer is None:
            return
        dialog = StreamerDialog(self, streamer)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        updated = dialog.value()
        if any(item.screen_id.casefold() == updated.screen_id.casefold() and item.screen_id != screen_id
               for item in self._config.streamers):
            self._show_error("That screen ID is already configured.")
            return
        payload = self.controller.payload or self._payload
        payload["streamers"] = [_streamer_payload(updated) if item.get("screen_id") == screen_id else item
                                for item in payload.get("streamers", [])]
        self.controller.save_config(payload)

    def _delete_streamer(self):
        if not self._editing_allowed():
            return
        screen_id = self._selected_screen_id()
        if screen_id is None:
            return
        answer = QMessageBox.question(self, "Remove streamer", f"Remove {screen_id} from configuration?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        payload = self.controller.payload or self._payload
        payload["streamers"] = [item for item in payload.get("streamers", [])
                                if item.get("screen_id") != screen_id]
        self.controller.save_config(payload)

    def _toggle_streamer(self):
        screen_id = self._selected_screen_id()
        if not screen_id:
            return
        streamer = next(item for item in self._config.streamers if item.screen_id == screen_id)
        if streamer.enabled:
            self.controller.disable_streamer(screen_id)
        else:
            self.controller.enable_streamer(screen_id)

    def _stop_selected_streamer(self):
        screen_id = self._selected_screen_id()
        if screen_id:
            self.controller.disable_streamer(screen_id)

    def _settings(self):
        if not self._editing_allowed():
            return
        dialog = SettingsDialog(self._config, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.controller.save_config(dialog.apply_to(self.controller.payload or self._payload))

    def _history(self):
        self.controller.read_history()

    def _logs(self):
        self.controller.read_logs()

    def _editing_allowed(self) -> bool:
        service = self.controller.current_service
        if service and service.snapshot().get("monitoring"):
            self._show_error("Stop monitoring before editing streamer settings.")
            return False
        return self._config is not None and self._payload is not None

    def _task_result(self, name: str, result):
        if name == "_config" or name == "save_config":
            self._config, self._payload = self.controller.config, self.controller.payload
            self._render_snapshot(None)
            self._set_status("Configuration saved")
        elif name == "start_monitoring":
            self._service_starting = False
            self._set_status("Monitoring started")
        elif name == "stop_monitoring":
            if result:
                self._set_status("All sessions stopped")
                if self._closing_from_task:
                    self._close_pending = False
                    self._allow_close = True
                    self.controller.close_executor()
                    QTimer.singleShot(0, self.close)
            else:
                self._set_status("Stop is still in progress")
                if self._closing_from_task:
                    self._close_pending = False
                    self._closing_from_task = False
                    QMessageBox.warning(self, "Stop not confirmed",
                                        "One or more recording tasks did not stop before the timeout. "
                                        "The window will stay open; review status and try again.")
        elif name in ("enable_streamer", "disable_streamer"):
            self._config, self._payload = self.controller.config, self.controller.payload
            if name == "disable_streamer" and not result["stopped"]:
                self._set_status("Monitoring disabled; recording stop is still in progress")
            else:
                self._set_status("Streamer setting updated")
            self._render_snapshot(None)
        elif name == "history":
            HistoryDialog(result, self).exec()
        elif name == "logs":
            LogsDialog(result, self).exec()
        self.controller.request_snapshot()
        self._update_controls()

    def _task_error(self, name: str, message: str):
        if name == "start_monitoring":
            self._service_starting = False
        self._set_status(message)
        self._show_error(message)
        if name == "stop_monitoring":
            self.stop_button.setEnabled(True)
            if self._closing_from_task:
                self._close_pending = False
                self._closing_from_task = False

    def _show_error(self, message: str):
        QMessageBox.critical(self, "CastRec", message)

    def _set_status(self, message: str):
        self._status_override = message
        self.status_label.setText(message)

    def closeEvent(self, event):
        if self._allow_close:
            event.accept()
            return
        service = self.controller.current_service
        active = False
        if service is not None:
            snapshot = service.snapshot()
            active = snapshot.get("monitoring", False) or bool(snapshot.get("active_sessions"))
        active = active or self._service_starting
        if not active:
            self.controller.close_executor()
            event.accept()
            return
        event.ignore()
        if self._close_pending:
            return
        self._close_pending = True
        self._closing_from_task = True
        self._set_status("Closing safely: stopping monitoring and recordings…")
        self.controller.stop_monitoring()


def _streamer_payload(streamer: StreamerConfig) -> dict:
    return {"screen_id": streamer.screen_id, "enabled": streamer.enabled,
            "quality_preference": list(streamer.quality_preference)}


def _format_duration(seconds: int) -> str:
    hours, remainder = divmod(max(0, seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def main(argv=None) -> int:
    from twitcasting_recorder.runtime import default_config_path
    from twitcasting_recorder.product import mark_running
    parser = argparse.ArgumentParser(prog="twitcasting-recorder-gui")
    parser.add_argument("--config", type=Path, default=default_config_path(),
                        help="Configuration file path")
    parser.add_argument("--background", action="store_true")
    parser.add_argument("--hidden", action="store_true")
    parser.add_argument("--auto-monitor", action="store_true")
    args = parser.parse_args(argv)
    mark_running()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("CastRec")
    from twitcasting_recorder.desktop import DesktopWindow
    controller = GuiController(args.config)
    from twitcasting_recorder.exception_boundaries import install_exception_boundaries
    restore_hooks = install_exception_boundaries(controller)
    window = DesktopWindow(controller, defer_load=True)
    from twitcasting_recorder.activation import ActivationServer
    listener = ActivationServer(window)
    controller.activation_ready.connect(listener.bind)
    controller.secondary.connect(app.quit)
    from twitcasting_recorder.product_ui import DesktopIntegration
    integration = DesktopIntegration(window, controller, first_run=not args.config.exists(),
                                     hidden=args.hidden, auto_monitor=args.auto_monitor)
    window.integration = integration
    first_launch = integration.first_run
    def present(config, payload):
        if listener.pending or not (args.hidden and integration.can_hide() and not first_launch):
            integration.restore()
    controller.config_ready.connect(present)
    QTimer.singleShot(0, controller.load_configuration)
    try:
        return app.exec()
    finally:
        restore_hooks()


if __name__ == "__main__":
    raise SystemExit(main())
