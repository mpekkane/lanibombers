"""
Extra-health overlays for the player card health bar.

The base bar (card-relative x 100..108, y 2..28) shows 0-100 HP. Above 100 HP
the bar is split into N = ceil(HP / 100) equal columns: the leftmost column is
the base bar, and each further column k (k = 2..N) gets a white layer at
opacity (k-1)/N, filled from the bottom by the HP in 100*(k-1)..100*k. So
101-200 is 50/50 with a 50% layer, 201-300 is 33/33/33 with 33% and 66%
layers, 301-400 is 25/25/25/25 with 25%, 50% and 75% layers, and so on.
"""

import math
from typing import List

import arcade
from PIL import Image

BAR_LEFT = 100  # card-relative x of the bar's left edge
BAR_WIDTH = 8
BAR_BOTTOM = 28  # card-relative y of the bar's bottom edge (y grows down)
BAR_HEIGHT = 26
HP_PER_LAYER = 100

_overlay_texture = None


def _get_overlay_texture() -> arcade.Texture:
    global _overlay_texture
    if _overlay_texture is None:
        image = Image.new("RGBA", (1, 1), (255, 255, 255, 255))
        _overlay_texture = arcade.Texture(image, name="extra_health_overlay")
    return _overlay_texture


def create_extra_health_sprites(
    health: int, card_left: float, card_top: float, zoom: float, screen_height: float
) -> List[arcade.Sprite]:
    """Build overlay sprites for health above 100 on a card at (card_left, card_top)."""
    sprites = []
    columns = math.ceil(health / HP_PER_LAYER)
    if columns < 2:
        return sprites
    texture = _get_overlay_texture()
    bar_left_px = (card_left + BAR_LEFT) * zoom
    bar_width_px = BAR_WIDTH * zoom
    bottom_px = screen_height - (card_top + BAR_BOTTOM) * zoom
    for col in range(1, columns):
        fill = min(1.0, (health - HP_PER_LAYER * col) / HP_PER_LAYER)
        # Snap column edges to whole screen pixels
        left = bar_left_px + round(bar_width_px * col / columns)
        right = bar_left_px + round(bar_width_px * (col + 1) / columns)
        if right <= left:
            continue
        height_px = BAR_HEIGHT * fill * zoom
        sprite = arcade.Sprite()
        sprite.texture = texture
        sprite.alpha = round(255 * col / columns)
        sprite.width = right - left
        sprite.height = height_px
        sprite.center_x = (left + right) / 2
        sprite.center_y = bottom_px + height_px / 2
        sprites.append(sprite)
    return sprites
