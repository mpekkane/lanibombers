"""Shop: red blinking over the cards of players who are not ready yet."""

import pytest

from game_engine.shop import Shop
from game_engine.shop_pricing import MarketType
from game_engine.session_parser import SessionPlayer
from common.item_dictionary import READY_ITEM
from renderer.shop_renderer import ready_alert_opacity, ready_alert_on, OWN_ALERT_SCALE


@pytest.mark.parametrize("ready, total", [(0, 4), (1, 4), (2, 9), (5, 16), (0, 1)])
def test_no_alert_before_a_third_are_ready(ready, total):
    assert ready_alert_opacity(ready, total) == 0.0


@pytest.mark.parametrize("ready, total, opacity", [
    (33, 100, 0.10),  # 33 % ready
    (1, 3, 0.10),
    (2, 3, 0.45),     # ~67 % ready: halfway from 33 % to 100 %
    (3, 3, 0.80),     # all ready
    (6, 16, 0.10 + 0.70 * (6 / 16 - 0.33) / 0.67),
])
def test_opacity_grows_from_10_to_80_percent(ready, total, opacity):
    assert ready_alert_opacity(ready, total) == pytest.approx(opacity, abs=0.01)


def test_no_players_no_alert():
    assert ready_alert_opacity(0, 0) == 0.0


def test_blinks_on_for_half_of_each_second():
    assert [ready_alert_on(t) for t in (0.0, 0.25, 0.49, 0.5, 0.75, 0.99, 1.0, 1.3, 1.6)] == \
        [True, True, True, False, False, False, True, True, False]


def test_shop_render_state_carries_ready_flags():
    players = [SessionPlayer(name=n, color=(0, 0, 0), appearance=1, money=0, base_dig_power=1)
               for n in ("a", "b")]
    shop = Shop(players, MarketType.STATIC)
    ready_index = next(i for i, (item, _) in enumerate(shop.items) if item == READY_ITEM)
    shop.purchase(ready_index, "b")
    assert shop.get_state().ready == [("a", False), ("b", True)]


def test_own_marker_is_half_the_card_opacity():
    assert OWN_ALERT_SCALE == 0.5
