"""Tile-grid geometry and selection operations for the map editor."""

from __future__ import annotations

from dataclasses import dataclass
from math import atan2, cos, hypot, isqrt, pi, sin

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QImage, QPainter, QPainterPath, QPen, QPolygonF, QTransform


WIDTHS = (1, 2, 3, 5, 8)
SHAPES = {"Rectangle", "Polygon", "Ellipse", "Rounded Rectangle"}
SELECTIONS = {"Free-form Selection", "Rectangular Selection"}
GEOMETRY = SHAPES | {"Line", "Curve"}
OUTLINE, FILLED_OUTLINE, FILLED = range(3)


def brush_spans(width: int, shape: str) -> list[tuple[int, int, int]]:
    spans = []
    origin = width // 2
    for row in range(width):
        distance = abs(2 * row - width + 1)
        if shape == "Round":
            reach = isqrt(width * width - distance * distance)
        elif shape == "Diamond":
            reach = width - distance
        else:
            reach = width
        inset = max(0, (width - reach) // 2)
        spans.append((row - origin, inset - origin, width - inset - origin))
    return spans


def line_cells(start: tuple[int, int], end: tuple[int, int]):
    x, y = start
    dx, dy = end[0] - x, end[1] - y
    steps = max(abs(dx), abs(dy), 1)
    for step in range(steps + 1):
        yield x + round(step * dx / steps), y + round(step * dy / steps)


def constrain(tool: str, origin: tuple[int, int], point: tuple[int, int]) -> tuple[int, int]:
    x, y = origin
    dx, dy = point[0] - x, point[1] - y
    if tool in ("Line", "Curve"):
        angle = round(atan2(dy, dx) / (pi / 4)) * (pi / 4)
        length = hypot(dx, dy)
        return x + round(length * cos(angle)), y + round(length * sin(angle))
    size = max(abs(dx), abs(dy))
    return x + (size if dx >= 0 else -size), y + (size if dy >= 0 else -size)


def mask_for(
    width: int,
    height: int,
    tool: str,
    points: list[tuple[int, int]],
    stroke: int = 1,
    filled: bool = False,
) -> np.ndarray:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    pen = QPen(Qt.GlobalColor.white, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap)
    painter.setPen(Qt.PenStyle.NoPen if filled else pen)
    painter.setBrush(QBrush(Qt.GlobalColor.white) if filled else QBrush(Qt.BrushStyle.NoBrush))
    first = QPointF(*points[0])
    last = QPointF(*points[-1])
    if tool == "Curve" and len(points) > 2:
        path = QPainterPath(first)
        if len(points) == 3:
            path.quadTo(QPointF(*points[2]), QPointF(*points[1]))
        else:
            path.cubicTo(QPointF(*points[2]), QPointF(*points[3]), QPointF(*points[1]))
        painter.drawPath(path)
    elif tool in ("Line", "Curve"):
        painter.drawLine(first, last)
    elif tool in ("Polygon", "Free-form Selection") and len(points) > 2:
        painter.drawPolygon(QPolygonF([QPointF(x + 0.5, y + 0.5) for x, y in points]))
    else:
        rect = QRectF(first, last).normalized()
        if filled:
            rect.adjust(0, 0, 1, 1)
        if rect.width() == 0 or rect.height() == 0:
            painter.drawLine(first, last)
        elif tool == "Ellipse":
            painter.drawEllipse(rect)
        elif tool == "Rounded Rectangle":
            radius = min(rect.width(), rect.height()) / 4
            painter.drawRoundedRect(rect, radius, radius)
        else:
            painter.drawRect(rect)
    painter.end()
    return (np.frombuffer(image.constBits(), dtype=np.uint32).reshape(height, width) & 255) != 0


def geometry_layers(
    width: int, height: int, tool: str, points: list[tuple[int, int]],
    stroke: int, mode: int, primary: int, secondary: int,
) -> list[tuple[np.ndarray, int]]:
    if tool not in SHAPES or mode == OUTLINE:
        return [(mask_for(width, height, tool, points, stroke), primary)]
    fill = mask_for(width, height, tool, points, filled=True)
    if mode == FILLED:
        return [(fill, primary)]
    return [(fill, secondary), (mask_for(width, height, tool, points, stroke), primary)]


def flood_fill(grid: np.ndarray, x: int, y: int, tile: int) -> None:
    target = grid[y, x]
    if target == tile:
        return
    height, width = grid.shape
    pending = [(x, y)]
    while pending:
        x, y = pending.pop()
        if grid[y, x] != target:
            continue
        left = right = x
        while left > 0 and grid[y, left - 1] == target:
            left -= 1
        while right + 1 < width and grid[y, right + 1] == target:
            right += 1
        grid[y, left:right + 1] = tile
        for neighbor in (y - 1, y + 1):
            if 0 <= neighbor < height:
                matches = grid[neighbor, left:right + 1] == target
                starts = matches.copy()
                starts[1:] &= ~matches[:-1]
                pending.extend((left + int(index), neighbor) for index in np.flatnonzero(starts))


@dataclass
class TileSelection:
    x: int
    y: int
    tiles: np.ndarray
    mask: np.ndarray

    @property
    def width(self) -> int:
        return self.tiles.shape[1]

    @property
    def height(self) -> int:
        return self.tiles.shape[0]

    @classmethod
    def from_mask(cls, grid: np.ndarray, mask: np.ndarray) -> TileSelection | None:
        ys, xs = np.nonzero(mask)
        if not len(xs):
            return None
        x, y = int(xs.min()), int(ys.min())
        region = np.s_[y:ys.max() + 1, x:xs.max() + 1]
        return cls(x, y, grid[region].copy(), mask[region].copy())

    def bounds_slices(self, grid: np.ndarray) -> tuple[tuple, tuple]:
        height, width = grid.shape
        left, top = max(0, self.x), max(0, self.y)
        right = max(left, min(width, self.x + self.width))
        bottom = max(top, min(height, self.y + self.height))
        return (
            np.s_[top:bottom, left:right],
            np.s_[top - self.y:bottom - self.y, left - self.x:right - self.x],
        )

    def composite(self, grid: np.ndarray, background: int, transparent: bool, *, erase: bool = False) -> None:
        area, source = self.bounds_slices(grid)
        if not grid[area].size:
            return
        mask = self.mask[source]
        tiles = self.tiles[source]
        if transparent and not erase:
            mask = mask & (tiles != background)
        grid[area][mask] = background if erase else tiles[mask]

    def resized(self, x: int, y: int, width: int, height: int) -> TileSelection:
        xs = (2 * np.arange(width) + 1) * self.width // (2 * width)
        ys = (2 * np.arange(height) + 1) * self.height // (2 * height)
        indices = np.ix_(ys, xs)
        return TileSelection(x, y, self.tiles[indices], self.mask[indices])

    def transformed(self, transform: QTransform, maximum: int) -> TileSelection:
        result = transform.mapRect(QRectF(0, 0, self.width, self.height)).toAlignedRect()
        if not 1 <= result.width() <= maximum or not 1 <= result.height() <= maximum:
            raise ValueError(f"The result must fit within {maximum} × {maximum} tiles.")
        inverse, invertible = transform.inverted()
        if not invertible:
            raise ValueError("This stretch and skew collapses the tile grid.")
        ys, xs = np.indices((result.height(), result.width()), dtype=float)
        xs += result.left() + 0.5
        ys += result.top() + 0.5
        source_x = np.floor(inverse.m11() * xs + inverse.m21() * ys + inverse.dx()).astype(int)
        source_y = np.floor(inverse.m12() * xs + inverse.m22() * ys + inverse.dy()).astype(int)
        valid = (source_x >= 0) & (source_y >= 0) & (source_x < self.width) & (source_y < self.height)
        tiles = np.zeros(valid.shape, dtype=np.uint8)
        mask = valid.copy()
        tiles[valid] = self.tiles[source_y[valid], source_x[valid]]
        mask[valid] = self.mask[source_y[valid], source_x[valid]]
        return TileSelection(self.x, self.y, tiles, mask)

    def encode(self, background: int, transparent: bool) -> bytes:
        mask = self.mask & (self.tiles != background) if transparent else self.mask
        return bytes((self.width, self.height)) + self.tiles.tobytes() + mask.tobytes()

    @classmethod
    def decode(cls, payload: bytes, x: int, y: int) -> TileSelection | None:
        if len(payload) < 2:
            return None
        width, height = payload[:2]
        count = width * height
        if not count or len(payload) != 2 + count * 2:
            return None
        tiles = np.frombuffer(payload[2:2 + count], dtype=np.uint8).reshape(height, width).copy()
        mask = np.frombuffer(payload[2 + count:], dtype=np.uint8).reshape(height, width) != 0
        return cls(x, y, tiles, mask) if mask.any() else None
