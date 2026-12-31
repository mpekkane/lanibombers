"""Small original tool icons and beveled chrome for the tile editor."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap, QPolygon
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget


INK = QColor("#202026")
BLUE = QColor("#244eaa")
PINK = QColor("#db7791")
WHITE = QColor("#ffffff")
GRAY = QColor("#808080")
TOOL_ICON_SIZE = QSize(36, 36)
OPTION_ICON_SIZE = QSize(40, 28)

CHROME = """
QMainWindow, #editorWorkspace, QMenuBar, QStatusBar, QToolBar, QTabWidget::pane,
#toolPanel, #swatchPanel, #windowTitle, QDialog {
    background: #c0c0c0;
    color: #141414;
}
QMainWindow {
    border: 2px solid;
    border-color: #ffffff #202020 #202020 #ffffff;
}
#windowTitle { background: #121b68; }
#windowTitleLabel { color: white; font-weight: bold; padding-left: 4px; }
QMenuBar { padding: 1px 2px; }
QMenu { background: #c0c0c0; color: #141414; }
QMenuBar::item:selected, QMenu::item:selected { background: #121b68; color: white; }
QMenu::item:disabled { color: #666666; }
#canvasScroll, #toolOptions, #swatchPanel {
    border: 2px solid;
    border-color: #555555 #ffffff #ffffff #555555;
}
#canvasScroll { background: #969696; }
QToolButton {
    background: #c0c0c0;
    color: #141414;
    padding: 1px;
    border: 2px solid;
    border-color: #ffffff #383838 #383838 #ffffff;
    border-radius: 0;
}
QToolButton:checked, QToolButton:pressed {
    background: #dedede;
    border-color: #383838 #ffffff #ffffff #383838;
}
QToolButton:disabled { color: #707070; }
QToolButton:focus { outline: 1px dotted #203073; }
QTabBar::tab { background: #b7b7b7; color: #141414; padding: 2px 6px; border: 1px solid #808080; }
QTabBar::tab:selected { background: #dedede; border-top-color: #ffffff; }
QTabWidget::pane { border: 1px solid #808080; }
"""


def polygon(*points: tuple[int, int]) -> QPolygon:
    return QPolygon([QPoint(x, y) for x, y in points])


def double_pixels(pixmap: QPixmap) -> QPixmap:
    return pixmap.scaled(pixmap.size() * 2, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)


def tool_icon(tool: str) -> QIcon:
    icon = QPixmap(18, 18)
    icon.fill(Qt.GlobalColor.transparent)
    p = QPainter(icon)
    p.setPen(INK)
    if tool == "Free-form Selection":
        p.setPen(QPen(INK, 1, Qt.PenStyle.DotLine))
        p.drawPolygon(polygon((2, 6), (7, 2), (14, 4), (16, 11), (11, 15), (3, 13)))
    elif tool == "Rectangular Selection":
        p.setPen(QPen(INK, 1, Qt.PenStyle.DotLine))
        p.drawRect(2, 3, 13, 11)
    elif tool == "Eraser":
        p.setBrush(PINK)
        p.drawPolygon(polygon((2, 11), (10, 4), (16, 9), (8, 16)))
        p.setPen(WHITE)
        p.drawLine(4, 11, 9, 15)
    elif tool == "Fill":
        p.setBrush(WHITE)
        p.drawPolygon(polygon((2, 9), (8, 3), (14, 8), (8, 14)))
        p.setPen(BLUE)
        p.drawLine(5, 9, 11, 9)
        p.drawLine(6, 10, 10, 10)
        p.fillRect(14, 11, 2, 4, BLUE)
        p.fillRect(13, 14, 4, 2, BLUE)
    elif tool == "Eyedropper":
        p.setBrush(WHITE)
        p.drawPolygon(polygon((2, 14), (3, 11), (12, 3), (15, 6), (6, 14)))
        p.setBrush(BLUE)
        p.drawPolygon(polygon((9, 4), (13, 1), (17, 5), (14, 9)))
    elif tool == "Magnifier":
        p.setBrush(QColor("#c5dbef"))
        p.drawEllipse(2, 2, 10, 10)
        p.setPen(QPen(INK, 3))
        p.drawLine(11, 11, 15, 15)
        p.setPen(WHITE)
        p.drawLine(5, 5, 8, 5)
    elif tool == "Pencil":
        p.setBrush(QColor("#e2b34e"))
        p.drawPolygon(polygon((2, 15), (4, 10), (12, 2), (16, 6), (8, 14)))
        p.setPen(INK)
        p.drawLine(2, 15, 5, 14)
    elif tool == "Brush":
        p.setBrush(QColor("#a56338"))
        p.drawPolygon(polygon((7, 9), (13, 2), (16, 4), (10, 12)))
        p.setBrush(BLUE)
        p.drawPolygon(polygon((7, 9), (10, 12), (7, 16), (2, 16), (5, 13)))
    elif tool == "Airbrush":
        p.setBrush(GRAY)
        p.drawRect(3, 7, 6, 8)
        p.drawLine(5, 5, 10, 5)
        p.setPen(BLUE)
        for x, y in ((12, 5), (14, 3), (14, 7), (16, 2), (16, 5), (16, 8)):
            p.drawPoint(x, y)
    elif tool == "Line":
        p.drawLine(2, 15, 15, 2)
    elif tool == "Curve":
        path = QPainterPath()
        path.moveTo(2, 14)
        path.cubicTo(4, 0, 12, 0, 15, 14)
        p.drawPath(path)
        p.fillRect(1, 13, 3, 3, BLUE)
        p.fillRect(14, 13, 3, 3, BLUE)
    elif tool == "Rectangle":
        p.drawRect(2, 4, 13, 9)
    elif tool == "Polygon":
        p.drawPolygon(polygon((2, 12), (5, 3), (10, 6), (15, 3), (14, 13), (8, 15)))
    elif tool == "Ellipse":
        p.drawEllipse(2, 4, 13, 9)
    elif tool == "Rounded Rectangle":
        p.drawRoundedRect(2, 3, 13, 11, 3, 3)
    p.end()
    return QIcon(double_pixels(icon))


def option_icon(kind: str, value: str | int | bool) -> QIcon:
    icon = QPixmap(20, 14)
    icon.fill(Qt.GlobalColor.transparent)
    p = QPainter(icon)
    p.setPen(INK)
    if kind == "tip":
        p.setBrush(INK)
        if value == "Round":
            p.drawEllipse(6, 3, 8, 8)
        elif value == "Diamond":
            p.drawPolygon(polygon((10, 2), (15, 7), (10, 12), (5, 7)))
        else:
            p.drawRect(6, 3, 8, 8)
    elif kind == "stroke":
        width = int(value)
        p.fillRect(2, (14 - width) // 2, 16, width, INK)
    elif kind == "fill":
        if value == 0:
            p.drawRect(3, 2, 13, 9)
        elif value == 1:
            p.setBrush(BLUE)
            p.drawRect(3, 2, 13, 9)
        else:
            p.fillRect(3, 2, 14, 10, BLUE)
    elif kind == "selection":
        if not value:
            p.fillRect(2, 2, 16, 10, WHITE)
        p.fillRect(6, 4, 8, 7, BLUE)
        p.setPen(QPen(INK, 1, Qt.PenStyle.DotLine))
        p.drawRect(2, 2, 15, 9)
    p.end()
    return QIcon(double_pixels(icon))


class TitleBar(QWidget):
    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.editor_window = window
        self.drag_origin: QPoint | None = None
        self.setObjectName("windowTitle")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(23)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)
        self.label = QLabel()
        self.label.setObjectName("windowTitleLabel")
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.label, 1)
        for symbol, name, handler in (
            ("_", "Minimize", window.showMinimized),
            ("□", "Maximize or restore", self.toggle_maximized),
            ("×", "Close editor", window.close),
        ):
            button = QToolButton()
            button.setText(symbol)
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setFixedSize(21, 19)
            button.clicked.connect(handler)
            layout.addWidget(button)

    def toggle_maximized(self) -> None:
        if self.editor_window.isMaximized():
            self.editor_window.showNormal()
        else:
            self.editor_window.showMaximized()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.editor_window.windowHandle()
            if handle is None or not handle.startSystemMove():
                self.drag_origin = event.globalPosition().toPoint() - self.editor_window.pos()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.drag_origin is not None and not self.editor_window.isMaximized():
            self.editor_window.move(event.globalPosition().toPoint() - self.drag_origin)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.drag_origin = None

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle_maximized()
