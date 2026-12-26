from __future__ import annotations

import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import yaml

from common.bomb_dictionary import BombType
from common.config_reader import resource_path
from common.item_dictionary import PowerupType, READY_ITEM
from game_engine.entities.tool import Tool, ToolType
from game_engine.session_parser import Session, SessionPlayer
from game_engine.shop import Shop
from game_engine.shop_pricing import (
    SHOP_ITEMS, MarketParameters, MarketType, SupplyMarket, encode_banned_items,
)
from network_stack.messages.messages import ShopState
from server_engine.server_base import BomberServerBase


class ShopMarketTests(unittest.TestCase):
    def load_session(
        self, mode: int, increment: int = 1, **parameters: object
    ) -> Session:
        config = yaml.safe_load(resource_path("cfg/session.yaml").read_text())
        for key in ("initial_supply", "restock", "supply_sensitivity", "supply_randomness",
                    "softmax_sensitivity", "price_sensitivity"):
            config.pop(key, None)
        config.update(floating_market=mode, market_increment=increment, **parameters)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "session.yaml"
            path.write_text(yaml.safe_dump(config))
            return Session.parse_session(str(path))

    def test_market_modes_round_trip(self) -> None:
        for mode in MarketType:
            with self.subTest(mode=mode):
                session = self.load_session(int(mode))
                self.assertIs(session.floating_market, mode)
                shop = Shop([], session.floating_market)
                message = ShopState.from_bytes(ShopState.from_shop(shop).to_bytes())
                self.assertIs(message.market_type, mode)

    def test_banned_items_keep_their_slots_without_entering_the_market(self) -> None:
        bans = frozenset({BombType.SMALL_BOMB, PowerupType.DRILL})
        for mode in MarketType:
            with self.subTest(mode=mode):
                session = self.load_session(int(mode), banned_items=encode_banned_items(bans))
                player = SessionPlayer("Test", (0, 0, 0), 0, 500, 1)
                server = SimpleNamespace(shop=None, players=[player], session=session)
                BomberServerBase._update_shop(server)
                shop = server.shop
                self.assertEqual(session.banned_items, bans)
                self.assertEqual(tuple(item for item, _ in shop.items), (*SHOP_ITEMS, READY_ITEM))
                self.assertEqual(set(shop.pricing.market.item_prices), set(SHOP_ITEMS) - bans)
                self.assertFalse(shop.purchase(0, player.name))
                self.assertFalse(shop.purchase(SHOP_ITEMS.index(PowerupType.DRILL), player.name))
                self.assertEqual(player.money, 500)
                self.assertTrue(shop.purchase(1, player.name))
                self.assertTrue(shop.sell(1, player.name))
                BomberServerBase._update_shop(server)
                message = ShopState.from_bytes(ShopState.from_shop(shop).to_bytes())
                self.assertEqual({item for item, price in message.items if price is None}, bans)

    def test_banned_weapon_can_still_be_collected_from_a_crate(self) -> None:
        bomb = BombType.NUKE
        player = SessionPlayer("Test", (0, 0, 0), 0, 500, 1)
        shop = Shop([player], MarketType.STATIC, banned_items=frozenset({bomb}))
        game_player = player.to_player()
        with (
            patch("game_engine.entities.player.random.choice", return_value=bomb),
            patch("game_engine.entities.player.random.randint", return_value=2),
        ):
            self.assertTrue(game_player.pickup_tool(Tool.create(0, 0, ToolType.CRATE)))
        self.assertIn((bomb, 2), game_player.inventory)
        player.inventory = game_player.inventory
        self.assertFalse(shop.sell(SHOP_ITEMS.index(bomb), player.name))
        self.assertIn((bomb, 2), player.inventory)

    def test_constant_increment_and_refund(self) -> None:
        session = self.load_session(2, 7)
        player = SessionPlayer("Test", (0, 0, 0), 0, 500, 1)
        shop = Shop([player], session.floating_market, session.market_increment)
        item, price = shop.items[0]
        shop.purchase(0, player.name)
        self.assertEqual(shop.items[0], (item, price + 7))
        shop.sell(0, player.name)
        self.assertEqual(shop.items[0], (item, price))
        self.assertEqual(player.money, 500)

    def test_legacy_modes(self) -> None:
        self.assertIs(self.load_session(False).floating_market, MarketType.STATIC)
        self.assertIs(self.load_session(True).floating_market, MarketType.DYNAMIC_CONSTANT)

    def test_invalid_increment(self) -> None:
        with self.assertRaises(ValueError):
            self.load_session(2, 0)

    def test_legacy_market_defaults(self) -> None:
        self.assertEqual(self.load_session(3).market_parameters, MarketParameters())

    def test_supply_parameters(self) -> None:
        session = self.load_session(3, initial_supply=5, supply_sensitivity=1.5)
        shop = Shop([], session.floating_market, market_parameters=session.market_parameters)
        item, price = shop.items[0]
        shop.pricing.purchase(item)
        self.assertEqual(shop.pricing.get_items()[0][1], math.floor(price * math.exp(1.5 / 5)))

    def test_restock_between_shop_openings(self) -> None:
        for restock in (0, 7):
            with self.subTest(restock=restock):
                session = self.load_session(
                    3, initial_supply=50, restock=restock,
                    supply_sensitivity=1.0, supply_randomness=False,
                )
                server = SimpleNamespace(shop=None, players=[], session=session)
                for round_index in range(3):
                    BomberServerBase._update_shop(server)
                    shop = server.shop
                    market = shop.pricing.market
                    item, price = shop.items[0]
                    added = round_index * restock
                    self.assertEqual(market.supply[item], 50 + added)
                    expected = math.floor(market.orig_prices[item] * math.exp(-added / 50))
                    self.assertEqual(price, expected)

    def test_random_restock(self) -> None:
        session = self.load_session(3, initial_supply=20, restock=10, supply_randomness=True)
        server = SimpleNamespace(shop=None, players=[], session=session)
        BomberServerBase._update_shop(server)
        market = server.shop.pricing.market
        with patch("game_engine.shop_pricing.random.random", return_value=0.37) as draw:
            BomberServerBase._update_shop(server)
        self.assertEqual(draw.call_count, len(market.supply))
        self.assertEqual(set(market.supply.values()), {23})

    def test_popularity_parameters(self) -> None:
        session = self.load_session(4, softmax_sensitivity=0.4, price_sensitivity=0.6)
        shop = Shop([], session.floating_market, market_parameters=session.market_parameters)
        item, price = shop.items[0]
        for _ in range(3):
            shop.pricing.purchase(item)
        count = len(shop.items) - 1
        weight = 1 / (1 + (count - 1) * math.exp(-0.4 * 3))
        expected = math.floor(price * (count * weight) ** 0.6)
        self.assertEqual(shop.pricing.get_items()[0][1], expected)

    def test_invalid_market_parameters(self) -> None:
        for params in (
            {"supply_randomness": 1},
            {"restock": -1},
            {"restock": 1.5},
            {"restock": True},
            {"initial_supply": 0},
            {"initial_supply": 1.5},
            {"supply_sensitivity": -1},
            {"softmax_sensitivity": float("inf")},
            {"price_sensitivity": float("nan")},
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.load_session(3, **params)

    def test_shop_start_runs_once_before_each_opening_broadcast(self) -> None:
        server = SimpleNamespace(
            shop=None, players=[], session=self.load_session(3), server=Mock()
        )

        def change_price(market: SupplyMarket) -> None:
            market.item_prices[next(iter(market.item_prices))] += 1

        with patch.object(SupplyMarket, "on_shop_start", autospec=True, side_effect=change_price) as hook:
            for opening in (1, 2):
                BomberServerBase._update_shop(server)
                market = server.shop.pricing.market
                for _ in range(2):
                    BomberServerBase._send_shop(server)
                    message = server.server.broadcast.call_args.args[0]
                    item, price = ShopState.to_shop(message).items[0]
                    self.assertEqual(price, market.orig_prices[item] + opening)
                self.assertEqual(hook.call_count, opening)
