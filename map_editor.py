"""Standalone editor for Lanibombers maps and random-map room templates."""

from __future__ import annotations

import argparse
from array import array
from dataclasses import dataclass
from math import radians, tan
import os
from pathlib import Path
import sys
import tempfile
from typing import Callable

import numpy as np
from PySide6.QtCore import QMimeData, QPoint, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QCloseEvent, QFont, QIcon, QKeySequence, QMouseEvent,
    QPainter, QPaintEvent, QPalette, QPixmap, QTransform, QUndoStack,
)
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMenuBar, QMessageBox, QScrollArea,
    QSizeGrip, QSizePolicy, QSpinBox, QStackedWidget, QStyleFactory, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from cfg.value_limits import MAP_DIMENSION_MAX
from common.config_reader import resource_path
from common.tile_dictionary import (
    CONCRETE_TILE_ID, EMPTY_TILE_ID, MONSTER_SPAWN_TILES, TILE_DICTIONARY, TOOL_TILES, TREASURE_TILES,
)
from game_engine.map_loader import MAP_HEIGHT, MAP_WIDTH, SIZED_MAP_HEADER, parse_map, parse_sized_rows
from map_editor_canvas import MapCanvas, ResizeCanvas
from map_editor_chrome import CHROME, OPTION_ICON_SIZE, TOOL_ICON_SIZE, TitleBar, double_pixels, option_icon, tool_icon
from map_editor_tools import SELECTIONS, SHAPES, WIDTHS, TileSelection


def map_directory(relative: str) -> Path:
    if not getattr(sys, "frozen", False):
        return resource_path(relative)

    executable_dir = Path(sys.executable).resolve().parent
    for root in (executable_dir, Path.cwd()):
        directory = root / relative
        if directory.is_dir():
            return directory
    return executable_dir


MAPS_DIR = map_directory("assets/maps")
ROOMS_DIR = map_directory("common/room_templates")
DIRECTION_ARROWS = {"right": "→", "left": "←", "up": "↑", "down": "↓"}
TILE_LABELS = {
    "bigpick": "Big pick", "smallpick": "Small pick", "medpack": "Medpack",
    "crackerbarrel": "Cracker barrel", "securitydoor": "Security door",
    "doorswitch_red": "Door switch", "brics1": "Bricks",
    "brics2": "Damaged bricks", "brics3": "Heavily damaged bricks",
    "grenademonster": "Grenade monster",
}


def tile_name(tile_id: int) -> str:
    if tile_id in MONSTER_SPAWN_TILES:
        monster, direction = MONSTER_SPAWN_TILES[tile_id]
        return f"{TILE_LABELS.get(monster, monster.capitalize())} ({direction})"
    name = TILE_DICTIONARY.get(tile_id)
    if name is None:
        return f"Unknown tile (byte {tile_id})"
    return TILE_LABELS.get(name, name.replace("_", " ").capitalize())


@dataclass
class MapDocument:
    width: int
    height: int
    tiles: bytearray
    room: bool = False

    @classmethod
    def blank(cls, width: int = MAP_WIDTH, height: int = MAP_HEIGHT, *,
              room: bool = False, tile: int = EMPTY_TILE_ID) -> MapDocument:
        return cls(width, height, bytearray([tile]) * (width * height), room)

    @classmethod
    def read(cls, path: Path) -> MapDocument:
        with path.open("rb") as source:
            rows = [line.rstrip(b"\r\n") for line in source]
        if rows and rows[0] == SIZED_MAP_HEADER:
            width, height, rows = parse_sized_rows(rows[1:])
            return cls(width, height, bytearray(b"".join(rows)))
        if len(rows) >= 3 and all(len(line) <= 3 and line.isdigit() for line in rows[:2]):
            width, height, rows = parse_sized_rows(rows)
            return cls(width, height, bytearray(b"".join(rows)), room=True)

        tiles = bytearray(b"".join(rows))
        if len(tiles) != MAP_WIDTH * MAP_HEIGHT:
            raise ValueError(f"A game map must contain {MAP_WIDTH} × {MAP_HEIGHT} tiles.")
        return cls(MAP_WIDTH, MAP_HEIGHT, tiles)

    def encode(self) -> bytes:
        rows = [bytes(self.tiles[start:start + self.width]) for start in range(0, len(self.tiles), self.width)]
        if any(b"\n" in row or row.endswith(b"\r") for row in rows):
            raise ValueError("A tile byte conflicts with the map's line endings.")
        # The loader replaces pickup and monster IDs in place.
        parse_map(array("B", self.tiles), self.width, self.height)
        if self.room or (self.width, self.height) != (MAP_WIDTH, MAP_HEIGHT):
            rows[:0] = [str(self.width).encode("ascii"), str(self.height).encode("ascii")]
            if not self.room:
                rows.insert(0, SIZED_MAP_HEADER)
        return b"\r\n".join(rows) + b"\r\n"

    def resized(self, width: int, height: int, background: int = EMPTY_TILE_ID) -> MapDocument:
        document = self.blank(width, height, room=self.room, tile=background)
        copy_width = min(self.width, width)
        for y in range(min(self.height, height)):
            old_start = y * self.width
            new_start = y * width
            document.tiles[new_start:new_start + copy_width] = self.tiles[old_start:old_start + copy_width]
        return document


class TileArt:
    def __init__(self) -> None:
        self.cache: dict[int, QPixmap] = {}

    def pixmap(self, tile_id: int) -> QPixmap:
        if tile_id not in self.cache:
            self.cache[tile_id] = self.make_pixmap(tile_id)
        return self.cache[tile_id]

    def make_pixmap(self, tile_id: int) -> QPixmap:
        monster = MONSTER_SPAWN_TILES.get(tile_id)
        name = f"{monster[0]}_{monster[1]}_1" if monster else TILE_DICTIONARY.get(tile_id, "")
        sprite = QPixmap(str(resource_path(f"assets/sprites/{name}.png"))) if name else QPixmap()
        image = QPixmap(32, 32)
        image.fill(QColor("#302d2a"))
        painter = QPainter(image)
        if not sprite.isNull():
            painter.drawPixmap(image.rect(), sprite)
        else:
            image_color = QColor.fromHsv(tile_id * 47 % 360, 120, 115)
            painter.fillRect(image.rect(), image_color)
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, str(tile_id))
        if monster:
            badge = QRect(17, 17, 15, 15)
            painter.fillRect(badge, QColor("#172433"))
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, DIRECTION_ARROWS[monster[1]])
        painter.end()
        return image


TILE_CLIPBOARD = "application/x-lanibombers-tile-selection"
TILE_ICON_SIZE = QSize(34, 34)
BASE_ZOOM = 16
ZOOM_LEVELS = (8, 12, 16, 24, 32, 48, 64, 96, 128)
TOOL_SHORTCUTS = (
    ("Free-form Selection", "L"), ("Rectangular Selection", "M"),
    ("Eraser", "E"), ("Fill", "F"), ("Eyedropper", "I"), ("Magnifier", "Z"),
    ("Pencil", "P"), ("Brush", "B"), ("Airbrush", "A"), ("Line", "N"),
    ("Curve", "C"), ("Rectangle", "R"), ("Polygon", "G"),
    ("Ellipse", "O"), ("Rounded Rectangle", "U"),
)
TOOL_HINTS = {
    "Curve": "Drag a line, then place two control points. Enter commits early.",
    "Polygon": "Click to place vertices. Double-click or press Enter to close.",
    "Eyedropper": "Left click samples foreground. Right click samples background.",
    "Magnifier": "Left click zooms in. Right click zooms out.",
    "Rectangular Selection": "Drag a region, then drag it to move or use a corner handle to resize.",
    "Free-form Selection": "Trace around tiles to select them. Drag the selection to move it.",
}


def dialog_buttons(dialog: QDialog) -> QDialogButtonBox:
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class TileButton(QToolButton):
    background_requested = Signal()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.background_requested.emit()
            event.accept()
        else:
            super().mousePressEvent(event)


class ActiveTiles(QWidget):
    def __init__(self, art: TileArt) -> None:
        super().__init__()
        self.art = art
        self.foreground = CONCRETE_TILE_ID
        self.background = EMPTY_TILE_ID
        self.setFixedSize(104, 96)
        self.setObjectName("swatchPanel")

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#808080"))
        for tile, x, y in ((self.background, 40, 30), (self.foreground, 10, 10)):
            rect = QRect(x, y, 54, 54)
            painter.fillRect(rect.adjusted(-4, -4, 2, 2), QColor("#202020"))
            painter.fillRect(rect.adjusted(-2, -2, 0, 0), Qt.GlobalColor.white)
            sprite = self.art.pixmap(tile).scaled(27, 27, mode=Qt.TransformationMode.FastTransformation)
            painter.drawPixmap(rect.topLeft(), double_pixels(sprite))
        painter.end()


class MapEditor(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        font = QFont("Tahoma")
        font.setPixelSize(11)
        self.setFont(font)
        self.path: Path | None = None
        self.art = TileArt()
        self.history = QUndoStack(self)
        self.history.setUndoLimit(100)
        self.canvas = MapCanvas(MapDocument.blank(), self.art, self.history)
        self.swatches: dict[int, QToolButton] = {}
        self.swatch_groups: dict[int, int] = {}
        self.palette_buttons = QButtonGroup(self)

        header = QWidget()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(2, 2, 2, 0)
        header_layout.setSpacing(0)
        self.title_bar = TitleBar(self)
        header_layout.addWidget(self.title_bar)
        self.menus = QMenuBar(header)
        self.menus.setNativeMenuBar(False)
        header_layout.addWidget(self.menus)
        self.setMenuWidget(header)

        workspace = QWidget()
        workspace.setObjectName("editorWorkspace")
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(3, 1, 3, 3)
        workspace_layout.setSpacing(3)
        drawing = QHBoxLayout()
        drawing.setSpacing(3)
        workspace_layout.addLayout(drawing, 1)
        self.tool_panel = self.make_tool_panel()
        drawing.addWidget(self.tool_panel)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("canvasScroll")
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.scroll.setWidget(self.canvas)
        drawing.addWidget(self.scroll, 1)
        self.palette_panel = self.make_palette()
        workspace_layout.addWidget(self.palette_panel)
        self.hidden_status_grip = QSizeGrip(workspace)
        workspace_layout.addWidget(self.hidden_status_grip, alignment=Qt.AlignmentFlag.AlignRight)
        self.hidden_status_grip.hide()
        self.setCentralWidget(workspace)

        self.brush_status = QLabel()
        self.dimensions = QLabel()
        status = self.statusBar()
        status.setSizeGripEnabled(True)
        status.addPermanentWidget(self.brush_status)
        status.addPermanentWidget(self.dimensions)
        self.setStyleSheet(CHROME)
        self.make_actions()
        self.history.cleanChanged.connect(self.update_title)
        self.history.indexChanged.connect(self.update_edit_actions)
        self.canvas.picked.connect(self.pick_tile)
        self.canvas.background_picked.connect(self.select_background)
        self.canvas.hovered.connect(self.show_canvas_status)
        self.canvas.document_changed.connect(self.update_dimensions)
        self.canvas.selection_changed.connect(self.update_edit_actions)
        self.canvas.transient_changed.connect(self.update_title)
        self.canvas.transient_changed.connect(self.update_edit_actions)
        self.canvas.zoom_requested.connect(self.step_zoom)
        QApplication.clipboard().dataChanged.connect(self.update_edit_actions)
        self.select_tile(CONCRETE_TILE_ID)
        self.select_background(EMPTY_TILE_ID)
        self.set_document(self.canvas.document, None)
        self.resize(1220, 960)

    def make_actions(self) -> None:
        file = self.menus.addMenu("&File")
        file.addAction("&New Map…", self.new_map, QKeySequence("Ctrl+N"))
        file.addAction("New Room &Template…", self.new_room)
        file.addAction("&Open…", self.open_dialog, QKeySequence("Ctrl+O"))
        file.addSeparator()
        file.addAction("&Save", self.save, QKeySequence("Ctrl+S"))
        file.addAction("Save &As…", self.save_as, QKeySequence("Ctrl+Shift+S"))
        file.addSeparator()
        file.addAction("E&xit", self.close, QKeySequence("Alt+F4"))

        edit = self.menus.addMenu("&Edit")
        self.undo_action = edit.addAction("&Undo", self.undo, QKeySequence("Ctrl+Z"))
        self.redo_action = edit.addAction("&Redo", self.redo, QKeySequence("Ctrl+Y"))
        edit.addSeparator()
        self.cut_action = edit.addAction("Cu&t", self.cut, QKeySequence("Ctrl+X"))
        self.copy_action = edit.addAction("&Copy", self.copy, QKeySequence("Ctrl+C"))
        self.paste_action = edit.addAction("&Paste", self.paste, QKeySequence("Ctrl+V"))
        self.clear_selection_action = edit.addAction("Clear Se&lection", lambda: self.canvas.delete_selection(), QKeySequence("Delete"))
        edit.addAction("Select &All", self.select_all, QKeySequence("Ctrl+A"))

        view = self.menus.addMenu("&View")
        for label, widget in (("&Toolbox", self.tool_panel), ("Tile &Palette", self.palette_panel)):
            action = view.addAction(label)
            action.setCheckable(True)
            action.setChecked(True)
            action.toggled.connect(widget.setVisible)
        status = view.addAction("&Status Bar")
        status.setCheckable(True)
        status.setChecked(True)
        status.toggled.connect(self.set_status_visible)
        view.addSeparator()
        view.addAction("&Normal Size", lambda: self.set_zoom(BASE_ZOOM))
        view.addAction("&Large Size", lambda: self.set_zoom(BASE_ZOOM * 4))
        view.addAction("&Custom Zoom…", self.custom_zoom)
        self.grid_action = view.addAction("Show &Grid")
        self.grid_action.setCheckable(True)
        self.grid_action.setChecked(self.canvas.grid)
        self.grid_action.toggled.connect(self.toggle_grid)

        image = self.menus.addMenu("&Map")
        image.addAction("Flip &Horizontally", lambda: self.transform(QTransform().scale(-1, 1), "Flip Horizontally"))
        image.addAction("Flip &Vertically", lambda: self.transform(QTransform().scale(1, -1), "Flip Vertically"))
        image.addAction("&Rotate…", self.rotate)
        image.addAction("&Stretch and Skew…", self.stretch_skew)
        image.addAction("&Invert Tiles", self.invert_tiles)
        image.addSeparator()
        image.addAction("Map &Attributes…", self.resize_map)
        image.addAction("&Clear Map", self.clear_map)

        tiles = self.menus.addMenu("&Tiles")
        tiles.addAction("Choose &Foreground…", self.choose_foreground)
        tiles.addAction("Choose &Background…", self.choose_background)
        tiles.addAction("&Swap Foreground and Background", self.swap_tiles, QKeySequence("X"))

        help_menu = self.menus.addMenu("&Help")
        help_menu.addAction("Help &Contents", self.show_help, QKeySequence("F1"))
        help_menu.addAction("&About", lambda: QMessageBox.about(
            self, "About Lanibombers Map Editor", "Lanibombers Map Editor\nA tile editor for game maps and room templates.",
        ))
        for keys, handler in (("Escape", self.canvas.cancel), ("Return", self.canvas.finish_pending)):
            action = QAction(self)
            action.setShortcut(QKeySequence(keys))
            action.triggered.connect(handler)
            self.addAction(action)

    def make_tool_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("toolPanel")
        panel.setFixedWidth(162)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(3, 2, 3, 2)
        layout.setSpacing(5)
        buttons = QGridLayout()
        buttons.setSpacing(1)
        buttons.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        layout.addLayout(buttons)
        tools = QActionGroup(self)
        self.tool_actions: dict[str, QAction] = {}
        for index, (label, key) in enumerate(TOOL_SHORTCUTS):
            action = QAction(tool_icon(label), label, self)
            self.addAction(action)
            action.setCheckable(True)
            action.setShortcut(QKeySequence(key))
            action.setToolTip(f"{label} ({key})")
            action.triggered.connect(lambda checked, tool=label: self.choose_tool(tool))
            tools.addAction(action)
            self.tool_actions[label] = action
            button = QToolButton(panel)
            button.setDefaultAction(action)
            button.setAccessibleName(label)
            button.setIconSize(TOOL_ICON_SIZE)
            button.setFixedSize(46, 44)
            buttons.addWidget(button, index // 2, index % 2)

        self.options = QStackedWidget()
        self.options.setObjectName("toolOptions")
        self.options.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.options)
        self.option_pages = {}
        self.make_options()
        self.tool_actions["Brush"].setChecked(True)
        self.options.setCurrentWidget(self.option_pages["Brush"])
        layout.addStretch()
        return panel

    def option_page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.options.addWidget(page)
        return page, layout

    def option_buttons(
        self, layout: QVBoxLayout, options: list[tuple[str, QIcon]], handler: Callable[[int], None],
    ) -> QButtonGroup:
        group = QButtonGroup(layout.parentWidget())
        row = QGridLayout()
        row.setSpacing(1)
        row.setAlignment(Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(row)
        for index, (label, icon) in enumerate(options):
            button = QToolButton()
            button.setIcon(icon)
            button.setIconSize(OPTION_ICON_SIZE)
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setCheckable(True)
            button.setChecked(index == 0)
            button.setFixedSize(46, 34)
            group.addButton(button, index)
            row.addWidget(button, index // 3, index % 3)
        group.idClicked.connect(handler)
        return group

    def make_options(self) -> None:
        empty, _ = self.option_page()
        self.default_options = empty
        brush, brush_layout = self.option_page()
        width = QSpinBox()
        width.setRange(1, 32)
        width.setAccessibleName("Brush width")
        width.setToolTip("Tip width in tiles")
        width.setKeyboardTracking(False)
        width.setSuffix(" tile")
        brush_layout.addWidget(width)
        tips = ("Round", "Square", "Diamond")
        brush_layout.addSpacing(1)
        self.brush_tip = tips[0]
        self.option_buttons(brush_layout, [(tip, option_icon("tip", tip)) for tip in tips],
                            lambda chosen: self.set_tip(width.value(), tips[chosen]))
        def change_width(value: int) -> None:
            width.setSuffix(" tile" if value == 1 else " tiles")
            self.canvas.set_brush_tip(value, self.brush_tip)

        width.valueChanged.connect(change_width)
        for tool in ("Brush", "Eraser", "Airbrush"):
            self.option_pages[tool] = brush

        self.stroke_groups = []
        for tools, shape_options in ((("Line", "Curve"), False), (SHAPES, True)):
            page, layout = self.option_page()
            choices = [(f"{value} tile stroke" if value == 1 else f"{value} tile-wide stroke", option_icon("stroke", value))
                       for value in WIDTHS]
            group = self.option_buttons(layout, choices, lambda index: self.set_stroke_width(WIDTHS[index]))
            self.stroke_groups.append(group)
            if shape_options:
                modes = ("Outline", "Filled with outline", "Filled without outline")
                self.option_buttons(layout, [(label, option_icon("fill", i)) for i, label in enumerate(modes)],
                                    self.set_shape_mode)
            for tool in tools:
                self.option_pages[tool] = page

        selection, selection_layout = self.option_page()
        self.option_buttons(selection_layout, [
            ("Opaque selection", option_icon("selection", False)),
            ("Transparent selection", option_icon("selection", True)),
        ], self.set_selection_mode)
        for tool in SELECTIONS:
            self.option_pages[tool] = selection
        zoom, zoom_layout = self.option_page()
        self.zoom_choices = QComboBox()
        self.zoom_choices.setAccessibleName("Magnification")
        for size in ZOOM_LEVELS:
            self.zoom_choices.addItem(f"{size * 100 // BASE_ZOOM}%", size)
        self.zoom_choices.setCurrentIndex(ZOOM_LEVELS.index(BASE_ZOOM))
        self.zoom_choices.currentIndexChanged.connect(lambda: self.set_zoom(self.zoom_choices.currentData()))
        zoom_layout.addWidget(self.zoom_choices)
        self.option_pages["Magnifier"] = zoom

    def set_tip(self, width: int, shape: str) -> None:
        self.brush_tip = shape
        self.canvas.set_brush_tip(width, shape)

    def set_stroke_width(self, width: int) -> None:
        self.canvas.tool_width = width
        for group in self.stroke_groups:
            group.button(WIDTHS.index(width)).setChecked(True)
        self.canvas.update()

    def set_shape_mode(self, mode: int) -> None:
        self.canvas.shape_mode = mode
        self.canvas.update()

    def set_selection_mode(self, mode: int) -> None:
        self.canvas.transparent_selection = bool(mode)
        self.canvas.update()

    def choose_tool(self, name: str) -> None:
        self.canvas.set_tool(name)
        self.tool_actions[name].setChecked(True)
        self.options.setCurrentWidget(self.option_pages.get(name, self.default_options))
        self.options.setVisible(name in self.option_pages)
        self.show_canvas_status("")

    def make_palette(self) -> QWidget:
        panel = QWidget()
        panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        panel_layout = QHBoxLayout(panel)
        panel_layout.setContentsMargins(1, 0, 1, 0)
        panel_layout.setSpacing(5)
        self.active_tiles = ActiveTiles(self.art)
        panel_layout.addWidget(self.active_tiles, alignment=Qt.AlignmentFlag.AlignVCenter)
        items = TOOL_TILES.keys() | TREASURE_TILES.keys()
        groups = (
            ("Terrain", [tile for tile in TILE_DICTIONARY if tile not in items]),
            ("Monsters", list(MONSTER_SPAWN_TILES)),
            ("Items & Treasure", sorted(items)),
        )
        self.palette = QTabWidget()
        self.palette.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.palette_buttons.idClicked.connect(self.select_tile)
        for index, (category, tiles) in enumerate(groups):
            page = QWidget()
            layout = QGridLayout(page)
            layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            layout.setContentsMargins(3, 3, 3, 3)
            layout.setSpacing(0)
            for position, tile_id in enumerate(tiles):
                name = tile_name(tile_id)
                button = TileButton()
                sprite = self.art.pixmap(tile_id).scaled(TILE_ICON_SIZE / 2, mode=Qt.TransformationMode.FastTransformation)
                button.setIcon(QIcon(double_pixels(sprite)))
                button.setIconSize(TILE_ICON_SIZE)
                button.setFixedSize(40, 40)
                button.setAccessibleName(name)
                button.setToolTip(f"{name}\nLeft: foreground · Right: background")
                button.setCheckable(True)
                button.background_requested.connect(lambda value=tile_id: self.select_background(value))
                self.palette_buttons.addButton(button, tile_id)
                self.swatches[tile_id] = button
                self.swatch_groups[tile_id] = index
                layout.addWidget(button, position // 15, position % 15)
            self.palette.addTab(page, category.replace("&", "&&"))
        panel_layout.addWidget(self.palette)
        panel_layout.addStretch()
        return panel

    def select_tile(self, tile_id: int) -> None:
        self.canvas.brush = tile_id
        button = self.swatches.get(tile_id)
        if button is not None:
            button.setChecked(True)
        elif (previous := self.palette_buttons.checkedButton()) is not None:
            self.palette_buttons.setExclusive(False)
            previous.setChecked(False)
            self.palette_buttons.setExclusive(True)
        self.active_tiles.foreground = tile_id
        self.update_active_tiles()

    def select_background(self, tile_id: int) -> None:
        self.canvas.background = tile_id
        self.active_tiles.background = tile_id
        self.update_active_tiles()

    def update_active_tiles(self) -> None:
        foreground = tile_name(self.canvas.brush)
        background = tile_name(self.canvas.background)
        self.brush_status.setText(f"{foreground} / {background}")
        self.active_tiles.setToolTip(f"Foreground: {foreground}\nBackground: {background}")
        self.active_tiles.update()
        self.canvas.update()

    def pick_tile(self, tile_id: int) -> None:
        self.select_tile(tile_id)
        if tile_id in self.swatch_groups:
            self.palette.setCurrentIndex(self.swatch_groups[tile_id])

    def swap_tiles(self) -> None:
        foreground, background = self.canvas.brush, self.canvas.background
        self.select_tile(background)
        self.select_background(foreground)

    def choose_foreground(self) -> None:
        self.choose_tile(background=False)

    def choose_background(self) -> None:
        self.choose_tile(background=True)

    def choose_tile(self, *, background: bool) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Choose Background Tile" if background else "Choose Foreground Tile")
        combo = QComboBox()
        combo.setIconSize(TILE_ICON_SIZE)
        for tile in sorted(self.swatches, key=tile_name):
            combo.addItem(self.swatches[tile].icon(), tile_name(tile), tile)
        combo.setCurrentIndex(max(0, combo.findData(self.canvas.background if background else self.canvas.brush)))
        layout = QVBoxLayout(dialog)
        layout.addWidget(combo)
        layout.addWidget(dialog_buttons(dialog))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            (self.select_background if background else self.pick_tile)(combo.currentData())

    def show_canvas_status(self, context: str) -> None:
        cell = self.canvas.cursor_cell
        if cell is not None and context:
            x, y = cell
            name = tile_name(int(self.canvas.grid_data()[y, x]))
            self.statusBar().showMessage(f"{context}  |  {name}")
        else:
            self.statusBar().showMessage(TOOL_HINTS.get(self.canvas.tool, self.canvas.tool))

    def toggle_grid(self, enabled: bool) -> None:
        self.canvas.grid = enabled
        self.canvas.update()

    def set_status_visible(self, visible: bool) -> None:
        self.statusBar().setVisible(visible)
        self.hidden_status_grip.setVisible(not visible)

    def set_zoom(self, size: int) -> None:
        self.canvas.tile_size = size
        self.canvas.resize_canvas()
        with QSignalBlocker(self.zoom_choices):
            self.zoom_choices.setCurrentIndex(ZOOM_LEVELS.index(size))
        self.update_dimensions()

    def step_zoom(self, direction: int, point: QPoint) -> None:
        previous = self.canvas.tile_size
        index = ZOOM_LEVELS.index(previous)
        size = ZOOM_LEVELS[max(0, min(len(ZOOM_LEVELS) - 1, index + direction))]
        if previous != size:
            viewport_point = self.canvas.mapTo(self.scroll.viewport(), point)
            self.set_zoom(size)
            self.scroll.horizontalScrollBar().setValue(round(point.x() * size / previous) - viewport_point.x())
            self.scroll.verticalScrollBar().setValue(round(point.y() * size / previous) - viewport_point.y())

    def custom_zoom(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Custom Zoom")
        choices = QComboBox()
        for size in ZOOM_LEVELS:
            choices.addItem(f"{size * 100 // BASE_ZOOM}%", size)
        choices.setCurrentIndex(ZOOM_LEVELS.index(self.canvas.tile_size))
        form = QFormLayout(dialog)
        form.addRow("&Magnification", choices)
        form.addRow(dialog_buttons(dialog))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.set_zoom(choices.currentData())

    def update_title(self) -> None:
        name = self.path.name if self.path else "Untitled"
        dirty = not self.history.isClean() or self.canvas.selection_before is not None
        self.setWindowTitle(f"{name}{'*' if dirty else ''} — Lanibombers Map Editor")
        self.title_bar.label.setText(self.windowTitle())

    def update_edit_actions(self) -> None:
        undo = self.history.undoText()
        redo = self.history.redoText()
        has_selection = self.canvas.selection is not None
        pending = self.canvas.selection_before is not None
        self.undo_action.setText(f"&Undo {undo}" if undo and not pending else "&Undo")
        self.redo_action.setText(f"&Redo {redo}" if redo else "&Redo")
        self.undo_action.setEnabled(self.history.canUndo() or pending)
        self.redo_action.setEnabled(self.history.canRedo() and not pending)
        for action in (self.cut_action, self.copy_action, self.clear_selection_action):
            action.setEnabled(has_selection)
        mime = QApplication.clipboard().mimeData()
        self.paste_action.setEnabled(mime is not None and mime.hasFormat(TILE_CLIPBOARD))

    def undo(self) -> None:
        self.canvas.finish_pending()
        self.history.undo()

    def redo(self) -> None:
        self.canvas.finish_pending()
        self.history.redo()

    def set_document(self, document: MapDocument, path: Path | None) -> None:
        self.path = path
        self.history.clear()
        self.canvas.set_document(document)
        self.scroll.horizontalScrollBar().setValue(0)
        self.scroll.verticalScrollBar().setValue(0)
        self.update_title()

    def update_dimensions(self) -> None:
        document = self.canvas.document
        kind = "Room" if document.room else "Map"
        self.dimensions.setText(f"{kind} {document.width} × {document.height}  |  {self.canvas.tile_size * 100 // BASE_ZOOM}%")

    def select_all(self) -> None:
        self.choose_tool("Rectangular Selection")
        self.canvas.select_all()

    def copy(self) -> None:
        selection = self.canvas.selection
        if selection is not None:
            mime = QMimeData()
            mime.setData(TILE_CLIPBOARD, selection.encode(self.canvas.background, self.canvas.transparent_selection))
            QApplication.clipboard().setMimeData(mime)

    def cut(self) -> None:
        self.copy()
        self.canvas.delete_selection("Cut Selection")

    def paste(self) -> None:
        mime = QApplication.clipboard().mimeData()
        if mime is None:
            return
        origin = self.canvas.cursor_cell or (
            self.scroll.horizontalScrollBar().value() // self.canvas.tile_size,
            self.scroll.verticalScrollBar().value() // self.canvas.tile_size,
        )
        selection = TileSelection.decode(bytes(mime.data(TILE_CLIPBOARD)), *origin)
        if selection is not None:
            self.choose_tool("Rectangular Selection")
            self.canvas.paste_selection(selection)

    def target(self) -> TileSelection:
        selection = self.canvas.selection
        if selection is not None:
            mask = selection.mask
            if self.canvas.transparent_selection:
                mask = mask & (selection.tiles != self.canvas.background)
            return TileSelection(selection.x, selection.y, selection.tiles, mask)
        tiles = self.canvas.grid_data().copy()
        return TileSelection(0, 0, tiles, np.ones(tiles.shape, dtype=bool))

    def apply_target(self, target: TileSelection, label: str) -> None:
        if self.canvas.selection is not None:
            self.canvas.settle_selection(keep=True)
            self.canvas.apply_to_selection(target, label)
            return
        document = self.canvas.document
        if (target.width, target.height) == (document.width, document.height):
            before = bytes(document.tiles)
            self.canvas.grid_data()[:] = self.canvas.background
            target.composite(self.canvas.grid_data(), self.canvas.background, False)
            self.canvas.push_change(before, label)
        else:
            replacement = MapDocument.blank(target.width, target.height, room=document.room, tile=self.canvas.background)
            grid = np.frombuffer(replacement.tiles, dtype=np.uint8).reshape(target.height, target.width)
            target.composite(grid, self.canvas.background, False)
            self.history.push(ResizeCanvas(self.canvas, replacement, label))

    def transform(self, transform: QTransform, label: str) -> None:
        try:
            result = self.target().transformed(transform, MAP_DIMENSION_MAX)
        except ValueError as error:
            QMessageBox.warning(self, "Map Transformation", str(error))
            return
        self.apply_target(result, label)

    def invert_tiles(self) -> None:
        target = self.target()
        original = target.tiles
        foreground, background = self.canvas.brush, self.canvas.background
        exchanged = np.where(original == foreground, background, np.where(original == background, foreground, original))
        target = TileSelection(target.x, target.y, exchanged.astype(np.uint8), target.mask)
        self.apply_target(target, "Invert Tiles")

    def clear_map(self) -> None:
        self.canvas.finish_pending()
        before = bytes(self.canvas.document.tiles)
        self.canvas.grid_data()[:] = self.canvas.background
        self.canvas.push_change(before, "Clear Map")

    def rotate(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Rotate Tiles")
        angles = QComboBox()
        for angle in (90, 180, 270):
            angles.addItem(f"{angle}° clockwise", angle)
        layout = QFormLayout(dialog)
        layout.addRow("&Angle", angles)
        layout.addRow(dialog_buttons(dialog))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.transform(QTransform().rotate(angles.currentData()), "Rotate Tiles")

    def stretch_skew(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Stretch and Skew")
        form = QFormLayout(dialog)
        fields = []
        for label, minimum, maximum, value, suffix in (
            ("Horizontal stretch", 1, 1000, 100, "%"), ("Vertical stretch", 1, 1000, 100, "%"),
            ("Horizontal skew", -80, 80, 0, "°"), ("Vertical skew", -80, 80, 0, "°"),
        ):
            field = QSpinBox()
            field.setRange(minimum, maximum)
            field.setValue(value)
            field.setSuffix(suffix)
            form.addRow(label, field)
            fields.append(field)
        form.addRow(dialog_buttons(dialog))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            sx, sy, kx, ky = (field.value() for field in fields)
            source = self.target()
            width = max(1, (source.width * sx + 50) // 100)
            height = max(1, (source.height * sy + 50) // 100)
            try:
                if width > MAP_DIMENSION_MAX or height > MAP_DIMENSION_MAX:
                    raise ValueError(f"The result must fit within {MAP_DIMENSION_MAX} × {MAP_DIMENSION_MAX} tiles.")
                result = source.resized(source.x, source.y, width, height)
                if kx or ky:
                    matrix = QTransform().shear(tan(radians(kx)), tan(radians(ky)))
                    result = result.transformed(matrix, MAP_DIMENSION_MAX)
            except ValueError as error:
                QMessageBox.warning(self, "Map Transformation", str(error))
                return
            self.apply_target(result, "Stretch and Skew")

    def show_help(self) -> None:
        QMessageBox.information(
            self, "Map Editor Help",
            "Pick tiles with the palette. Left click selects foreground and right click selects background. "
            "Draw with either button, or use the eyedropper to sample the map. Alt+right click samples foreground.\n\n"
            "Hold Shift to constrain lines and shapes. For curves, drag the baseline and place two control points. "
            "For polygons, double-click the last vertex to close. Enter commits and Esc cancels.\n\n"
            "Drag a selection or its corner handles to move or resize it. Transparent mode skips background tiles. "
            "Copy and paste use the tile clipboard.\n\n"
            "Invert swaps foreground and background tiles in the selected area or map. "
            "Save game maps in assets/maps and room templates in common/room_templates.",
        )

    def confirm_close_document(self) -> bool:
        before = self.canvas.before
        stroke_changed = before is not None and before != self.canvas.document.tiles
        if self.history.isClean() and self.canvas.selection_before is None and not stroke_changed:
            return True
        buttons = QMessageBox.StandardButton
        result = QMessageBox.question(
            self, "Unsaved changes", "Save changes to this map?",
            buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save,
        )
        if result == buttons.Save:
            return self.save()
        return result == buttons.Discard

    def new_map(self) -> None:
        size = self.ask_dimensions("New game map", MAP_WIDTH, MAP_HEIGHT)
        if size and self.confirm_close_document():
            self.set_document(MapDocument.blank(*size), None)

    def new_room(self) -> None:
        size = self.ask_dimensions("New room template", 6, 6)
        if size and self.confirm_close_document():
            self.set_document(MapDocument.blank(*size, room=True), None)

    def resize_map(self) -> None:
        document = self.canvas.document
        current_size = document.width, document.height
        size = self.ask_dimensions("Resize canvas", *current_size)
        if size and size != current_size:
            self.canvas.finish_pending()
            self.history.push(ResizeCanvas(self.canvas, document.resized(*size, background=self.canvas.background)))

    def ask_dimensions(self, title: str, current_width: int, current_height: int) -> tuple[int, int] | None:
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        form = QFormLayout(dialog)
        width = QSpinBox()
        width.setRange(1, MAP_DIMENSION_MAX)
        width.setValue(current_width)
        height = QSpinBox()
        height.setRange(1, MAP_DIMENSION_MAX)
        height.setValue(current_height)
        form.addRow("&Width", width)
        form.addRow("&Height", height)
        form.addRow(dialog_buttons(dialog))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return width.value(), height.value()
        return None

    def open_dialog(self) -> None:
        directory = self.path.parent if self.path else ROOMS_DIR if self.canvas.document.room else MAPS_DIR
        path, _ = QFileDialog.getOpenFileName(
            self, "Open map or room template", str(directory),
            "Lanibombers maps (*.MNE *.MNL *.mne *.mnl)",
        )
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path) -> None:
        try:
            document = MapDocument.read(path)
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, "Could not open map", str(error))
            return
        if self.confirm_close_document():
            self.set_document(document, path)

    def save(self) -> bool:
        return self.write(self.path) if self.path else self.save_as()

    def save_as(self) -> bool:
        room = self.canvas.document.room
        mne = "Room template (*.MNE)" if room else "Lanibombers map (*.MNE)"
        mnl = "Lanibombers level (*.MNL)"
        filters = mne if room else f"{mne};;{mnl}"
        directory = ROOMS_DIR if room else MAPS_DIR
        suggested = self.path or directory / "Untitled"
        selected = mnl if not room and suggested.suffix.upper() == ".MNL" else mne
        filename, selected = QFileDialog.getSaveFileName(
            self, "Save room template" if room else "Save game map", str(suggested),
            filters, selected, QFileDialog.Option.DontConfirmOverwrite,
        )
        if not filename:
            return False
        path = Path(filename)
        suffix = path.suffix.upper()
        if suffix not in ((".MNE",) if room else (".MNE", ".MNL")):
            if suffix:
                QMessageBox.warning(self, "Invalid file extension", f"Choose {'an .MNE' if room else 'an .MNE or .MNL'} file.")
                return False
            suffix = ".MNL" if selected == mnl else ".MNE"
        path = path.with_suffix(suffix)
        if path.exists():
            buttons = QMessageBox.StandardButton
            if QMessageBox.question(
                self, "Replace file?", f"Replace {path.name}?", buttons.Yes | buttons.No, buttons.No,
            ) != buttons.Yes:
                return False
        return self.write(path)

    def write(self, path: Path) -> bool:
        try:
            self.canvas.finish_pending()
            payload = self.canvas.document.encode()
            # QSaveFile's commit fails on \\wsl.localhost shares; os.replace works there too.
            fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(payload)
                os.chmod(temp, path.stat().st_mode if path.exists() else 0o644)
                os.replace(temp, path)
            except BaseException:
                Path(temp).unlink(missing_ok=True)
                raise
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, "Could not save map", str(error))
            return False
        self.path = path
        self.history.setClean()
        self.update_title()
        self.statusBar().showMessage(f"Saved {path.name}", 4000)
        return True

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.confirm_close_document():
            event.accept()
        else:
            event.ignore()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map", type=Path, nargs="?", help="map or room template to open")
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Lanibombers Map Editor")
    style = QStyleFactory.create("Windows")
    if style is not None:
        app.setStyle(style)
    palette = QPalette(QColor("#c0c0c0"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#171717"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#121b68"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)
    editor = MapEditor()
    editor.show()
    if args.map:
        editor.open_path(args.map)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
