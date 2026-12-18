"""Border stripes that point at players outside the visible play area."""

from __future__ import annotations

import math
from typing import Optional, Tuple

Rect = Tuple[float, float, float, float]  # left, bottom, width, height


def indicator_rect(
    dx: float, dy: float, width: float, height: float, length: float, thickness: float
) -> Optional[Rect]:
    """Stripe on the play-area border for a player at (dx, dy) from its center.

    All values are screen pixels, y up; the play area spans (0, 0)-(width,
    height). The stripe lies against the inside of the border, `thickness`
    deep and `length` long, centered where the line from the center of the
    play area to the player crosses it (moved along the edge only as far as
    needed to stay inside a corner). Returns None for a visible player.
    """
    half_w, half_h = width / 2, height / 2
    if abs(dx) <= half_w and abs(dy) <= half_h:
        return None

    # the line reaches the stripe's center line after this fraction of (dx, dy)
    tx = (half_w - thickness / 2) / abs(dx) if dx else math.inf
    ty = (half_h - thickness / 2) / abs(dy) if dy else math.inf

    if tx <= ty:  # crosses the left or right edge
        y = min(max(half_h + dy * tx, length / 2), height - length / 2)
        left = width - thickness if dx > 0 else 0.0
        return (left, y - length / 2, thickness, length)

    x = min(max(half_w + dx * ty, length / 2), width - length / 2)
    bottom = height - thickness if dy > 0 else 0.0
    return (x - length / 2, bottom, length, thickness)
