"""Round-start player markers: opacity by ring distance from the player."""

from renderer.tile_renderer import ENEMY_MARKER_OPACITY, PLAYER_MARKER_OPACITY, marker_alphas


def test_own_marker_is_9x9_with_given_opacities():
    assert PLAYER_MARKER_OPACITY == (1.0, 0.8, 0.6, 0.3, 0.1)  # radius 4 -> 9x9
    assert marker_alphas(PLAYER_MARKER_OPACITY) == [255, 204, 153, 76, 26]


def test_enemy_marker_stays_3x3_opaque_then_half():
    assert marker_alphas(ENEMY_MARKER_OPACITY) == [255, 128]


def test_two_rings_outside_own_marker_fade_the_map_to_black():
    from renderer.tile_renderer import PLAYER_FADE_OPACITY
    assert len(PLAYER_FADE_OPACITY) == 2
    alphas = marker_alphas(PLAYER_FADE_OPACITY)  # black overlay, darker outwards
    assert 0 < alphas[0] < alphas[1] < 255
