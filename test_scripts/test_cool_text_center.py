"""Countdown and round-end banner are centered on the play area at any zoom."""

from types import SimpleNamespace

import pytest

from renderer.game_renderer import GameView, VIEWPORT_WIDTH, VIEWPORT_HEIGHT, SPRITE_SIZE


class FakeText:
    char_width, char_height = 16, 24

    def __init__(self):
        self.drawn = []

    def get_text_width(self, text):
        return len(text) * self.char_width

    def get_text_height(self):
        return self.char_height

    def draw_text(self, text, x, y, color):
        self.drawn.append((x, y))


@pytest.mark.parametrize("zoom", [2, 3, 4])
def test_banner_is_centered_on_the_play_area(zoom):
    view = SimpleNamespace(
        cool_text=FakeText(),
        viewport_pixels_x=VIEWPORT_WIDTH * SPRITE_SIZE * zoom,
        viewport_pixels_y=VIEWPORT_HEIGHT * SPRITE_SIZE * zoom,
    )
    GameView.cool_draw(view, "Round end", (255, 255, 255, 255))
    x, y = view.cool_text.drawn[-1]  # main text: left/top edge
    assert x + 9 * 16 / 2 == view.viewport_pixels_x / 2
    assert y - 24 / 2 == view.viewport_pixels_y / 2
