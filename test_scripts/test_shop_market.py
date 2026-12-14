from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from common.config_reader import resource_path
from game_engine.session_parser import Session, SessionPlayer
from game_engine.shop import Shop
from game_engine.shop_pricing import MarketType
from network_stack.messages.messages import ShopState


class ShopMarketTests(unittest.TestCase):
    def load_session(self, mode: int, increment: int = 1) -> Session:
        config = yaml.safe_load(resource_path("cfg/session.yaml").read_text())
        config.update(floating_market=mode, market_increment=increment)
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
