"""Off-screen player indicators: stripe placement on the play-area border."""

import pytest

from renderer.offscreen_indicators import indicator_rect

W, H = 1280.0, 900.0  # play area in screen pixels
L, T = 20.0, 4.0      # stripe length and thickness


def rect(dx, dy):
    """Stripe for a player at (dx, dy) screen pixels from the view center."""
    return indicator_rect(dx, dy, W, H, L, T)


def test_visible_player_has_no_stripe():
    assert rect(0, 0) is None
    assert rect(W / 2 - 1, H / 2 - 1) is None
    assert rect(-W / 2 + 1, -H / 2 + 1) is None


def test_player_straight_right_gets_vertical_stripe_on_right_edge():
    left, bottom, width, height = rect(W, 0)
    assert (left, width) == (W - T, T)
    assert (bottom, height) == (H / 2 - L / 2, L)


def test_player_straight_left_up_and_down():
    assert rect(-W, 0) == (0.0, H / 2 - L / 2, T, L)
    assert rect(0, H) == (W / 2 - L / 2, H - T, L, T)
    assert rect(0, -H) == (W / 2 - L / 2, 0.0, L, T)


@pytest.mark.parametrize("dx, dy", [(900, 200), (-700, 300), (300, -800), (-2000, -1500),
                                    (650, 449), (5000, 10)])
def test_projection_from_center_crosses_the_stripe(dx, dy):
    left, bottom, width, height = rect(dx, dy)
    # stripe lies inside the play area, against an edge
    assert 0 <= left and left + width <= W and 0 <= bottom and bottom + height <= H
    assert left == 0 or bottom == 0 or left + width == W or bottom + height == H
    # the segment from the center to the player passes through the stripe
    hits = [(W / 2 + dx * s / 1000, H / 2 + dy * s / 1000) for s in range(1001)]
    assert any(left <= x <= left + width and bottom <= y <= bottom + height for x, y in hits)


def test_stripe_is_clamped_inside_the_corner():
    left, bottom, width, height = rect(W * 10, H * 10 - 1)
    assert left + width <= W and bottom + height <= H
    assert left >= 0 and bottom >= 0
