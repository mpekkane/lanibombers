"""Viewport painting and drawing-tool interactions for tile maps."""

from __future__ import annotations

from math import floor
from random import Random
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen, QUndoCommand, QUndoStack
from PySide6.QtWidgets import QWidget

from cfg.value_limits import MAP_DIMENSION_MAX
from common.tile_dictionary import EMPTY_TILE_ID
from map_editor_tools import (
    GEOMETRY, OUTLINE, SELECTIONS, TileSelection, brush_spans, constrain, flood_fill,
    geometry_layers, line_cells, mask_for,
)

if TYPE_CHECKING:
    from map_editor import MapDocument, TileArt


LEFT = Qt.MouseButton.LeftButton
RIGHT = Qt.MouseButton.RightButton
NO_BUTTON = Qt.MouseButton.NoButton
SHIFT = Qt.KeyboardModifier.ShiftModifier
ALT = Qt.KeyboardModifier.AltModifier
BRUSHES = {"Pencil", "Brush", "Eraser", "Airbrush"}


def canvas_point(event: QMouseEvent) -> QPoint:
    position = event.position()
    return QPoint(floor(position.x()), floor(position.y()))


class PaintChange(QUndoCommand):
    def __init__(self, canvas: MapCanvas, before: bytes, after: bytes, label: str) -> None:
        super().__init__(label)
        self.canvas = canvas
        self.before = before
        self.after = after

    def undo(self) -> None:
        self.canvas.replace_tiles(self.before)

    def redo(self) -> None:
        self.canvas.replace_tiles(self.after)


class ResizeCanvas(QUndoCommand):
    def __init__(self, canvas: MapCanvas, document: MapDocument, label: str = "Resize Canvas") -> None:
        super().__init__(label)
        self.canvas = canvas
        self.before = canvas.document
        self.after = document

    def undo(self) -> None:
        self.canvas.set_document(self.before)

    def redo(self) -> None:
        self.canvas.set_document(self.after)


class MapCanvas(QWidget):
    hovered = Signal(str)
    picked = Signal(int)
    background_picked = Signal(int)
    zoom_requested = Signal(int, QPoint)
    document_changed = Signal()
    selection_changed = Signal()
    transient_changed = Signal()

    def __init__(self, document: MapDocument, art: TileArt, history: QUndoStack) -> None:
        super().__init__()
        self.art = art
        self.history = history
        self.document = document
        self.tile_size = 16
        self.grid = True
        self.brush = EMPTY_TILE_ID
        self.background = EMPTY_TILE_ID
        self.tool = "Brush"
        self.tool_width = 1
        self.brush_width = 1
        self.spans = brush_spans(1, "Round")
        self.shape_mode = OUTLINE
        self.transparent_selection = False
        self.cursor_cell: tuple[int, int] | None = None
        self.before: bytes | None = None
        self.last_cell: tuple[int, int] | None = None
        self.anchor: tuple[int, int] | None = None
        self.points: list[tuple[int, int]] = []
        self.end: tuple[int, int] | None = None
        self.button = NO_BUTTON
        self.primary = self.secondary = EMPTY_TILE_ID
        self.selection: TileSelection | None = None
        self.selection_before: bytes | None = None
        self.selection_operation = "Move Selection"
        self.selection_drag: TileSelection | None = None
        self.selection_resize: tuple[int, int] | None = None
        self.selection_preview: TileSelection | None = None
        self.random = Random()
        self.spray = QTimer(self)
        self.spray.setInterval(43)
        self.spray.timeout.connect(self.spray_once)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMouseTracking(True)
        self.update_cursor()
        self.resize_canvas()

    def resize_canvas(self) -> None:
        self.setFixedSize(self.document.width * self.tile_size, self.document.height * self.tile_size)
        self.update()

    def set_document(self, document: MapDocument) -> None:
        self.reset_gesture()
        self.selection_before = None
        self.set_selection(None)
        self.cursor_cell = None
        self.document = document
        self.resize_canvas()
        self.document_changed.emit()

    def replace_tiles(self, tiles: bytes) -> None:
        self.document.tiles[:] = tiles
        self.update()

    def grid_data(self) -> np.ndarray:
        return np.frombuffer(self.document.tiles, dtype=np.uint8).reshape(self.document.height, self.document.width)

    def set_tool(self, tool: str) -> None:
        if tool != self.tool:
            self.finish_pending()
        self.tool = tool
        self.update_cursor()
        self.update()

    def set_brush_tip(self, width: int, shape: str) -> None:
        self.brush_width = width
        self.spans = brush_spans(width, shape)
        self.update()

    def set_selection(self, selection: TileSelection | None) -> None:
        self.selection = selection
        self.selection_changed.emit()
        self.update()

    def begin_floating(self, label: str = "Move Selection") -> None:
        if self.selection is not None and self.selection_before is None:
            self.selection_before = bytes(self.document.tiles)
            self.selection_operation = label
            self.selection.composite(self.grid_data(), self.background, False, erase=True)
            self.transient_changed.emit()

    def settle_selection(self, *, keep: bool = False, label: str | None = None) -> None:
        if self.selection_before is not None and self.selection is not None:
            self.selection.composite(self.grid_data(), self.background, self.transparent_selection)
            before, self.selection_before = self.selection_before, None
            self.push_change(before, label or self.selection_operation)
            self.transient_changed.emit()
        if not keep:
            self.set_selection(None)

    def delete_selection(self, label: str = "Clear Selection") -> None:
        if self.selection is None:
            return
        self.begin_floating()
        before, self.selection_before = self.selection_before, None
        self.set_selection(None)
        if before is not None:
            self.push_change(before, label)
        self.transient_changed.emit()

    def paste_selection(self, selection: TileSelection) -> None:
        self.finish_pending()
        self.selection_before = bytes(self.document.tiles)
        self.selection_operation = "Paste Tiles"
        self.set_selection(selection)
        self.transient_changed.emit()

    def select_all(self) -> None:
        self.finish_pending()
        data = self.grid_data().copy()
        self.set_selection(TileSelection(0, 0, data, np.ones(data.shape, dtype=bool)))

    def apply_to_selection(self, result: TileSelection, label: str) -> None:
        self.begin_floating(label)
        self.set_selection(result)
        self.settle_selection(keep=False, label=label)

    def push_change(self, before: bytes, label: str) -> None:
        after = bytes(self.document.tiles)
        if before != after:
            self.history.push(PaintChange(self, before, after, label))

    def reset_gesture(self) -> None:
        self.before = None
        self.anchor = None
        self.last_cell = None
        self.points.clear()
        self.end = None
        self.button = NO_BUTTON
        self.selection_drag = None
        self.selection_preview = None
        self.selection_resize = None
        self.spray.stop()

    def cancel(self) -> None:
        if self.before is not None:
            self.replace_tiles(self.before)
        if self.selection_before is not None:
            before, self.selection_before = self.selection_before, None
            self.replace_tiles(before)
            self.transient_changed.emit()
        self.reset_gesture()
        self.set_selection(None)
        self.update_cursor()

    def finish_pending(self) -> None:
        if self.tool == "Polygon" and len(self.points) >= 3:
            self.commit_geometry()
        elif self.tool == "Curve" and len(self.points) >= 2:
            self.commit_geometry()
        elif self.before is not None:
            self.push_change(self.before, self.tool)
        if self.selection_preview is not None:
            self.set_selection(self.selection_preview)
        self.reset_gesture()
        self.settle_selection()
        self.update()

    def brush_preview(self) -> tuple[tuple[int, int] | None, list[tuple[int, int, int]]]:
        if self.tool not in BRUSHES or self.cursor_cell is None:
            return None, []
        return self.cursor_cell, [(0, 0, 1)] if self.tool == "Pencil" else self.spans

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        size = self.tile_size
        data = self.grid_data()
        height, width = data.shape
        area = event.rect()
        left, top = max(0, area.left() // size), max(0, area.top() // size)
        right = min(width, area.right() // size + 1)
        bottom = min(height, area.bottom() // size + 1)

        selection = self.selection_preview or self.selection
        geometry = self.geometry_preview()
        if geometry or (selection is not None and self.selection_before is not None):
            data = data.copy()
            for mask, tile in geometry:
                data[mask] = tile
            if selection is not None and self.selection_before is not None:
                selection.composite(data, self.background, self.transparent_selection)

        grid_color = QColor(160, 174, 193, 62)
        tint = QColor(125, 190, 245, 100)
        brush_cell, spans = self.brush_preview()
        brush_rows = {brush_cell[1] + row: (brush_cell[0] + start, brush_cell[0] + stop)
                      for row, start, stop in spans} if brush_cell is not None else {}
        for y in range(top, bottom):
            start, stop = brush_rows.get(y, (0, 0))
            for x in range(left, right):
                rect = QRect(x * size, y * size, size, size)
                painter.drawPixmap(rect, self.art.pixmap(int(data[y, x])))
                if start <= x < stop:
                    painter.fillRect(rect, tint)
                if self.grid and size >= 4:
                    painter.fillRect(rect.x(), rect.y(), size, 1, grid_color)
                    painter.fillRect(rect.x(), rect.y() + 1, 1, size - 1, grid_color)
        self.paint_overlay(painter, selection)
        painter.end()

    def paint_overlay(self, painter: QPainter, selection: TileSelection | None) -> None:
        size = self.tile_size
        painter.setPen(QPen(Qt.GlobalColor.white, 1, Qt.PenStyle.DashLine))
        if self.tool == "Polygon" and self.points:
            painter.setPen(QPen(Qt.GlobalColor.white, 1, Qt.PenStyle.DotLine))
            points = [*self.points]
            if self.cursor_cell is not None:
                points.append(self.cursor_cell)
            for (x, y), (nx, ny) in zip(points, points[1:]):
                painter.drawLine(x * size + size // 2, y * size + size // 2,
                                 nx * size + size // 2, ny * size + size // 2)
        elif self.tool in SELECTIONS and self.anchor is not None and self.selection_drag is None:
            end = self.end or self.anchor
            if self.tool == "Free-form Selection":
                for (x, y), (nx, ny) in zip(self.points, self.points[1:]):
                    painter.drawLine(x * size + size // 2, y * size + size // 2,
                                     nx * size + size // 2, ny * size + size // 2)
            else:
                x, y = self.anchor
                nx, ny = end
                painter.drawRect(min(x, nx) * size, min(y, ny) * size,
                                 (abs(nx - x) + 1) * size - 1, (abs(ny - y) + 1) * size - 1)
        if selection is None:
            return
        width, height = selection.width * size, selection.height * size
        x, y = selection.x * size, selection.y * size
        mask = selection.mask
        horizontal = np.diff(np.pad(mask, ((1, 1), (0, 0))), axis=0)
        vertical = np.diff(np.pad(mask, ((0, 0), (1, 1))), axis=1)
        for row, col in zip(*np.nonzero(horizontal)):
            line_y = min(y + int(row) * size, y + height - 1)
            line_x = x + int(col) * size
            painter.drawLine(line_x, line_y, line_x + size - 1, line_y)
        for row, col in zip(*np.nonzero(vertical)):
            line_x = min(x + int(col) * size, x + width - 1)
            line_y = y + int(row) * size
            painter.drawLine(line_x, line_y, line_x, line_y + size - 1)
        for point in self.selection_corners(selection):
            painter.fillRect(self.handle_rect(point), Qt.GlobalColor.white)
            painter.setPen(Qt.GlobalColor.black)
            painter.drawRect(self.handle_rect(point).adjusted(0, 0, -1, -1))

    def selection_corners(self, selection: TileSelection) -> list[tuple[int, int]]:
        size = self.tile_size
        left, top = selection.x * size, selection.y * size
        right = left + selection.width * size - 1
        bottom = top + selection.height * size - 1
        return [(left, top), (right, top), (left, bottom), (right, bottom)]

    def handle_rect(self, point: tuple[int, int]) -> QRect:
        x, y = point
        radius = min(3, (self.tile_size - 2) // 4)
        return QRect(x - radius, y - radius, 2 * radius + 1, 2 * radius + 1)

    def handle_at(self, point: QPoint) -> int | None:
        if self.selection is not None:
            for index, corner in enumerate(self.selection_corners(self.selection)):
                if self.handle_rect(corner).contains(point):
                    return index
        return None

    def selection_contains(self, cell: tuple[int, int]) -> bool:
        if self.selection is None:
            return False
        x, y = cell[0] - self.selection.x, cell[1] - self.selection.y
        return (0 <= x < self.selection.width and 0 <= y < self.selection.height
                and bool(self.selection.mask[y, x]))

    def geometry_preview(self) -> list[tuple[np.ndarray, int]]:
        if self.tool not in GEOMETRY or self.tool == "Polygon":
            return []
        if self.tool == "Curve" and self.points:
            points = self.points if self.end is None else [*self.points, self.end]
        elif self.anchor is not None and self.end is not None:
            points = [self.anchor, self.end]
        else:
            return []
        return geometry_layers(self.document.width, self.document.height, self.tool, points,
                               self.tool_width, self.shape_mode, self.primary, self.secondary)

    def commit_geometry(self) -> None:
        before = bytes(self.document.tiles)
        grid = self.grid_data()
        if self.tool == "Polygon":
            layers = geometry_layers(self.document.width, self.document.height, self.tool, self.points,
                                     self.tool_width, self.shape_mode, self.primary, self.secondary)
        else:
            layers = self.geometry_preview()
        for mask, tile in layers:
            grid[mask] = tile
        self.reset_gesture()
        self.push_change(before, self.tool)
        self.update()

    def cell_at(self, point: QPoint, *, clamp: bool = False) -> tuple[int, int] | None:
        size = self.tile_size
        if self.rect().contains(point):
            return point.x() // size, point.y() // size
        if clamp:
            return (min(self.document.width - 1, max(0, point.x() // size)),
                    min(self.document.height - 1, max(0, point.y() // size)))
        return None

    def update_cursor(self, point: QPoint | None = None, cell: tuple[int, int] | None = None) -> None:
        cursor = Qt.CursorShape.CrossCursor
        if self.tool in SELECTIONS and point is not None and cell is not None:
            handle = self.handle_at(point)
            if handle is not None:
                cursor = Qt.CursorShape.SizeFDiagCursor if handle in (0, 3) else Qt.CursorShape.SizeBDiagCursor
            elif self.selection_contains(cell):
                cursor = Qt.CursorShape.SizeAllCursor
        elif self.tool == "Magnifier":
            cursor = Qt.CursorShape.PointingHandCursor
        elif self.tool in ("Fill", "Eyedropper"):
            cursor = Qt.CursorShape.UpArrowCursor
        self.setCursor(cursor)

    def show_cell(self, cell: tuple[int, int] | None, name: str = "") -> None:
        previous, self.cursor_cell = self.cursor_cell, cell
        if cell != previous and self.tool in BRUSHES:
            size = self.tile_size
            width = 1 if self.tool == "Pencil" else self.brush_width
            for point in (previous, cell):
                if point is not None:
                    x, y = ((coordinate - width // 2) * size for coordinate in point)
                    self.update(QRect(x, y, width * size, width * size).adjusted(-1, -1, 1, 1))
        if cell is None:
            self.hovered.emit("")
        else:
            status = f"{cell[0] + 1}, {cell[1] + 1}"
            selection = self.selection_preview or self.selection
            if selection is not None:
                status += f"  |  {selection.width} × {selection.height} selection"
            elif self.anchor is not None and self.end is not None:
                status += f"  |  {abs(self.end[0] - self.anchor[0]) + 1} × {abs(self.end[1] - self.anchor[1]) + 1}"
            self.hovered.emit(f"{status}  |  {name}" if name else status)

    def stamp(self, x: int, y: int, stamp: bytes) -> None:
        width, height = self.document.width, self.document.height
        spans = [(0, 0, 1)] if self.tool == "Pencil" else self.spans
        for row, start, stop in spans:
            target_y = y + row
            if 0 <= target_y < height:
                left, right = max(0, x + start), min(width, x + stop)
                offset = target_y * width
                self.document.tiles[offset + left:offset + right] = stamp[:right - left]

    def paint_line(self, cell: tuple[int, int]) -> None:
        stamp = bytes([self.primary]) * self.brush_width
        for x, y in line_cells(self.last_cell or cell, cell):
            if self.tool == "Airbrush":
                self.spray_at(x, y)
            else:
                self.stamp(x, y, stamp)
        self.last_cell = cell
        self.update()

    def spray_at(self, x: int, y: int) -> None:
        width, height = self.document.width, self.document.height
        for _ in range(max(1, self.brush_width // 2)):
            row, start, stop = self.random.choice(self.spans)
            nx, ny = x + self.random.randrange(start, stop), y + row
            if 0 <= nx < width and 0 <= ny < height:
                self.document.tiles[ny * width + nx] = self.primary

    def spray_once(self) -> None:
        if self.cursor_cell is not None:
            self.spray_at(*self.cursor_cell)
            self.update()

    def begin_selection(self, point: QPoint, cell: tuple[int, int]) -> None:
        handle = self.handle_at(point)
        if self.selection is not None and (handle is not None or self.selection_contains(cell)):
            self.selection_drag = self.selection
            if handle is not None:
                opposite = self.selection_corners(self.selection)[3 - handle]
                self.selection_resize = (opposite[0] // self.tile_size, opposite[1] // self.tile_size)
        else:
            self.settle_selection()
            self.points = [cell]
        self.anchor = self.end = cell

    def move_selection(self, cell: tuple[int, int]) -> None:
        original = self.selection_drag
        if original is None:
            if self.tool == "Free-form Selection" and cell != self.points[-1]:
                self.points.append(cell)
            self.end = cell
            return
        if cell == self.anchor and self.selection_before is None:
            return
        self.begin_floating("Resize Selection" if self.selection_resize is not None else "Move Selection")
        if self.selection_resize is not None:
            x, y = self.selection_resize
            nx, ny = cell
            width = min(MAP_DIMENSION_MAX, abs(x - nx) + 1)
            height = min(MAP_DIMENSION_MAX, abs(y - ny) + 1)
            self.selection_preview = original.resized(min(x, nx), min(y, ny), width, height)
        elif self.anchor is not None:
            x = original.x + cell[0] - self.anchor[0]
            y = original.y + cell[1] - self.anchor[1]
            self.selection_preview = TileSelection(x, y, original.tiles, original.mask)

    def commit_selection_gesture(self, cell: tuple[int, int]) -> None:
        self.move_selection(cell)
        if self.selection_drag is not None:
            self.set_selection(self.selection_preview or self.selection_drag)
        elif self.anchor is not None:
            height, width = self.grid_data().shape
            if self.tool == "Free-form Selection" and len(self.points) > 2:
                mask = mask_for(width, height, self.tool, self.points, filled=True)
                for start, stop in zip(self.points, self.points[1:] + self.points[:1]):
                    for x, y in line_cells(start, stop):
                        mask[y, x] = True
            else:
                x, y = self.anchor
                nx, ny = cell
                mask = np.zeros((height, width), dtype=bool)
                mask[min(y, ny):max(y, ny) + 1, min(x, nx):max(x, nx) + 1] = True
            self.set_selection(TileSelection.from_mask(self.grid_data(), mask))
        self.reset_gesture()
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        point = canvas_point(event)
        cell = self.cell_at(point)
        button = event.button()
        if cell is None or button not in (LEFT, RIGHT) or self.button != NO_BUTTON:
            return
        if self.tool == "Eyedropper" or (button == RIGHT and event.modifiers() & ALT):
            signal = self.background_picked if self.tool == "Eyedropper" and button == RIGHT else self.picked
            signal.emit(int(self.grid_data()[cell[1], cell[0]]))
            return
        if self.tool == "Magnifier":
            self.zoom_requested.emit(1 if button == LEFT else -1, point)
            return
        if self.tool in SELECTIONS:
            if button == LEFT:
                self.button = button
                self.begin_selection(point, cell)
                self.update()
            return
        self.button = button
        self.show_cell(cell)
        if not self.points:
            self.primary, self.secondary = (self.brush, self.background) if button == LEFT else (self.background, self.brush)
        if self.tool == "Eraser":
            self.primary = self.background
        if self.tool == "Fill":
            before = bytes(self.document.tiles)
            flood_fill(self.grid_data(), *cell, self.primary)
            self.push_change(before, "Fill")
            self.reset_gesture()
        elif self.tool in BRUSHES:
            self.before = bytes(self.document.tiles)
            self.paint_line(cell)
            if self.tool == "Airbrush":
                self.spray.start()
        elif self.tool == "Polygon":
            if not self.points or self.points[-1] != cell:
                self.points.append(cell)
        elif self.tool == "Curve" and self.points:
            self.end = cell
        else:
            self.anchor = self.end = cell
        self.update()

    def track_gesture(self, cell: tuple[int, int], modifiers: Qt.KeyboardModifier) -> None:
        if self.tool in SELECTIONS:
            self.move_selection(cell)
        elif self.tool in BRUSHES:
            self.paint_line(cell)
        elif self.tool in GEOMETRY and self.tool != "Polygon":
            if modifiers & SHIFT and self.anchor is not None:
                cell = constrain(self.tool, self.anchor, cell)
            self.end = cell

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        point = canvas_point(event)
        cell = self.cell_at(point)
        self.update_cursor(point, cell)
        if self.button != NO_BUTTON:
            constrained_cell = self.cell_at(point, clamp=True)
            if constrained_cell is not None:
                self.track_gesture(constrained_cell, event.modifiers())
        self.show_cell(cell)
        if self.button != NO_BUTTON or self.tool == "Polygon":
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.button == NO_BUTTON or event.button() != self.button:
            return
        cell = self.cell_at(canvas_point(event), clamp=True)
        if cell is None:
            return
        self.track_gesture(cell, event.modifiers())
        self.button = NO_BUTTON
        if self.tool in SELECTIONS:
            self.commit_selection_gesture(cell)
        elif self.tool in BRUSHES:
            if self.before is not None:
                self.push_change(self.before, self.tool)
            self.reset_gesture()
        elif self.tool == "Curve":
            if not self.points and self.anchor is not None and self.end is not None:
                self.points = [self.anchor, self.end]
            elif self.end is not None:
                self.points.append(self.end)
            self.anchor = self.end = None
            if len(self.points) >= 4:
                self.commit_geometry()
        elif self.tool in GEOMETRY and self.tool != "Polygon":
            self.commit_geometry()
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self.tool == "Polygon":
            cell = self.cell_at(canvas_point(event))
            if cell is not None and (not self.points or self.points[-1] != cell):
                self.points.append(cell)
            if len(self.points) >= 3:
                self.commit_geometry()
        else:
            self.mousePressEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.show_cell(None)
        if self.button == NO_BUTTON and self.tool == "Polygon":
            self.update()
        super().leaveEvent(event)
