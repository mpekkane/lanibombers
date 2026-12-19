"""Fullscreen: integer zoom canvas centered on the screen, black borders around it."""

import pytest

from renderer.canvas import canvas_layout, CanvasLayout


@pytest.mark.parametrize("screen, layout", [
    ((1708, 960), CanvasLayout(zoom=2, width=1708, height=960, left=0, bottom=0)),  # the window
    ((1920, 1080), CanvasLayout(zoom=2, width=1708, height=960, left=106, bottom=60)),
    ((3840, 2160), CanvasLayout(zoom=4, width=3416, height=1920, left=212, bottom=120)),
    ((2560, 1080), CanvasLayout(zoom=2, width=1708, height=960, left=426, bottom=60)),
    ((1280, 720), CanvasLayout(zoom=1, width=854, height=480, left=213, bottom=120)),
])
def test_largest_integer_zoom_that_fits_centered(screen, layout):
    assert canvas_layout(*screen) == layout


def test_odd_border_rounds_down():
    assert canvas_layout(1709, 961) == CanvasLayout(zoom=2, width=1708, height=960,
                                                     left=0, bottom=0)


@pytest.mark.parametrize("screen, zoom", [((2560, 1440), 3), ((5120, 2880), 6)])
def test_up_to_one_design_pixel_is_cropped_from_the_right(screen, zoom):
    layout = canvas_layout(*screen)
    assert layout == CanvasLayout(zoom=zoom, width=854 * zoom, height=480 * zoom,
                                  left=0, bottom=0)
    assert 0 < layout.width - screen[0] <= zoom


def test_more_than_one_design_pixel_is_not_cropped():
    assert canvas_layout(2556, 1440).zoom == 2  # zoom 3 would crop 6 px > 3


def test_height_is_never_cropped():
    assert canvas_layout(3840, 1439).zoom == 2


def test_zoom_is_at_least_one_on_a_tiny_screen():
    assert canvas_layout(800, 400).zoom == 1


def test_mouse_position_moves_into_the_canvas():
    layout = canvas_layout(1920, 1080)
    assert layout.to_canvas(106, 60) == (0, 0)
    assert layout.to_canvas(1000, 500) == (894, 440)
