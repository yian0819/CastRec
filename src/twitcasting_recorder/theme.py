"""Shared monochrome desktop styles."""
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QGuiApplication, QIcon, QPixmap, QPainter, QPen, QColor


def resolved_theme(theme):
    if theme == "system":
        return "dark" if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark else "light"
    return theme


def navigation_icon(name, theme="system"):
    """Small, consistent monochrome line icons in a 24-unit coordinate system."""
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(2, 2)
    painter.setPen(QPen(QColor("#eeeeee" if resolved_theme(theme) == "dark" else "#404040"),
                        1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin))
    def line(x, y, a, b):
        painter.drawLine(QPointF(x, y), QPointF(a, b))
    def rect(x, y, w, h):
        painter.drawRoundedRect(QRectF(x, y, w, h), 2, 2)
    def circle(x, y, size):
        painter.drawEllipse(QRectF(x, y, size, size))
    if name == "overview":
        for x in (4, 14):
            for y in (4, 14):
                rect(x, y, 6, 6)
    elif name == "streamers":
        circle(8, 3, 8)
        painter.drawArc(QRectF(4, 13, 16, 13), 0, 180 * 16)
    elif name == "history":
        circle(3, 3, 18)
        line(12, 7, 12, 12)
        line(12, 12, 16, 15)
    elif name == "logs":
        rect(5, 3, 14, 18)
        for y in (8, 12, 16):
            line(8, y, 16, y)
    elif name == "settings":
        circle(4, 4, 16)
        circle(9, 9, 6)
        for x, y, a, b in ((12, 2, 12, 5), (12, 19, 12, 22), (2, 12, 5, 12), (19, 12, 22, 12)):
            line(x, y, a, b)
    painter.end()
    return QIcon(pixmap)


def stylesheet(theme="system"):
    theme = resolved_theme(theme)
    if theme == "dark":
        bg, surface, text, muted, border, hover, selected, on = (
            "#202020", "#292929", "#f1f1f1", "#b7b7b7", "#464646", "#383838", "#484848", "#ffffff")
        accent = "#555555"
    else:
        bg, surface, text, muted, border, hover, selected, on = (
            "#f2f2f2", "#ffffff", "#202020", "#606060", "#d4d4d4", "#e8e8e8", "#dcdcdc", "#ffffff")
        accent = "#383838"
    return f"""
    QMainWindow, QDialog, QWidget#page {{ background: {bg}; }}
    QWidget {{ font-family: 'Segoe UI', 'Yu Gothic UI', 'Microsoft YaHei UI'; font-size: 10pt; color: {text}; }}
    QWidget#sidebar, QFrame#card, QGroupBox {{ background: {surface}; border: 1px solid {border}; border-radius: 7px; }}
    QLabel#heading {{ font-size: 19pt; font-weight: 600; }}
    QLabel#subheading {{ font-size: 12pt; font-weight: 600; }}
    QLabel#muted, QLabel#badge {{ color: {muted}; }}
    QPushButton, QToolButton, QComboBox, QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {{
      background: {surface}; color: {text}; border: 1px solid {border}; border-radius: 5px; padding: 6px 9px; }}
    QPushButton:hover, QToolButton:hover, QListWidget::item:hover {{ background: {hover}; }}
    QPushButton:focus, QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border: 2px solid {muted}; }}
    QPushButton#primary {{ background: {accent}; color: {on}; border: 1px solid {accent}; }}
    QPushButton:disabled {{ color: {muted}; background: {bg}; }}
    QListWidget {{ background: {surface}; color: {text}; border: none; outline: none; }}
    QListWidget::item {{ padding: 5px; border-radius: 5px; }}
    QListWidget::item:selected {{ background: {selected}; color: {text}; }}
    QScrollArea {{ border: none; background: {bg}; }}
    QScrollArea > QWidget > QWidget {{ background: {bg}; }}
    QGroupBox {{ margin-top: 12px; padding: 10px; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; }}
    QMenu, QMessageBox {{ background: {surface}; color: {text}; }}
    """
