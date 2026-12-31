"""Pixel-perfect canvas: the largest integer zoom of the design that fits the screen."""

from __future__ import annotations

from typing import NamedTuple, Tuple

DESIGN_WIDTH = 854   # 640 game + side panel
DESIGN_HEIGHT = 480
MAX_CROP = 1         # design pixels that may be cut off the right edge


class CanvasLayout(NamedTuple):
    zoom: int
    width: int    # canvas size in screen pixels
    height: int
    left: int     # canvas position on the screen (black borders around it)
    bottom: int

    def to_canvas(self, x: float, y: float) -> Tuple[float, float]:
        """Screen pixel position to canvas pixel position."""
        return x - self.left, y - self.bottom


def canvas_layout(screen_width: int, screen_height: int) -> CanvasLayout:
    """Canvas for a screen: zoom picked so the height fits and at most
    MAX_CROP design pixels are cut from the right; centered, borders rounded down."""
    zoom = max(1, screen_height // DESIGN_HEIGHT)
    while zoom > 1 and DESIGN_WIDTH * zoom - screen_width > MAX_CROP * zoom:
        zoom -= 1
    width, height = DESIGN_WIDTH * zoom, DESIGN_HEIGHT * zoom
    return CanvasLayout(zoom, width, height,
                        max(0, (screen_width - width) // 2),
                        max(0, (screen_height - height) // 2))
