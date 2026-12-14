from __future__ import annotations
from typing import List, Tuple, Dict
from common.config_reader import ConfigReader
from enum import IntEnum
from common.bomb_dictionary import BombType
from common.item_dictionary import PowerupType, READY_ITEM, ItemType
from abc import ABC, abstractmethod


class MarketType(IntEnum):
    STATIC = 1
    DYNAMIC_CONSTANT = 2
    DYNAMIC_MODEL = 3

    def to_string(self) -> str:
        return self.name.replace("_", " ").capitalize()

    @classmethod
    def from_config(cls, value: int) -> MarketType:
        if isinstance(value, bool):
            return cls.DYNAMIC_CONSTANT if value else cls.STATIC
        return cls(value)


def parse_market_increment(value: int | str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)) or int(value) < 1:
        raise ValueError("Market increment must be a positive integer")
    return int(value)


class MarketModel(ABC):
    def __init__(self, item_prices: Dict[ItemType, int]) -> None:
        self.item_prices = item_prices
        self.orig_prices = item_prices.copy()

    @abstractmethod
    def purchase(self, item: ItemType) -> None:
        pass

    @abstractmethod
    def sell(self, item: ItemType) -> None:
        pass

    def get_items(self) -> List[Tuple[ItemType | str, int]]:
        items = [*self.item_prices.items(), (READY_ITEM, 0)]
        return items


class MarketFactory:
    @staticmethod
    def get_market(
        market_type: MarketType, item_prices: Dict[ItemType, int], increment: int = 1
    ) -> MarketModel:
        if market_type == MarketType.STATIC:
            return StaticMarket(item_prices)
        elif market_type == MarketType.DYNAMIC_CONSTANT:
            return ConstantMarket(item_prices, increment)
        elif market_type == MarketType.DYNAMIC_MODEL:
            return ModelMarket(item_prices)
        else:
            raise ValueError("Unknown market type")


class ShopPricing:
    def __init__(self, market_type: MarketType, increment: int = 1) -> None:
        self.market_type = market_type

        self.shop_items = [
            BombType.SMALL_BOMB,
            BombType.BIG_BOMB,
            BombType.DYNAMITE,
            BombType.C4,
            BombType.LANDMINE,
            BombType.SMALL_REMOTE,
            BombType.BIG_REMOTE,
            BombType.URETHANE,
            BombType.SMALL_CROSS_BOMB,
            BombType.BIG_CROSS_BOMB,
            BombType.NUKE,
            BombType.GRASSHOPPER,
            BombType.FLAME_BARREL,
            BombType.CRACKER_BARREL,
            BombType.DIGGER_BOMB,
            BombType.BIOSLIME,
            BombType.METAL_PLATE,
            BombType.FLAMETHROWER,
            BombType.FIRE_EXTINGUISHER,
            BombType.CLONE,
            BombType.TELEPORT,
            BombType.GRENADE,
            PowerupType.KEVLAR_VEST,
            PowerupType.SUPER_DRILL,
            PowerupType.SMALL_PICK,
            PowerupType.BIG_PICK,
            PowerupType.DRILL,
        ]

        self.init_prices()
        self.market = MarketFactory.get_market(market_type, self.item_prices, increment)

    def init_prices(self) -> None:
        price_config = ConfigReader("cfg/shop_prices.yaml")

        self.item_prices: Dict[ItemType, int] = {
            item: price_config.get_config_mandatory(item.name, int)
            for item in self.shop_items
        }

    def get_items(self) -> List[Tuple[ItemType | str, int]]:
        return self.market.get_items()

    def purchase(self, item: ItemType) -> None:
        self.market.purchase(item)

    def sell(self, item: ItemType) -> None:
        self.market.sell(item)


class StaticMarket(MarketModel):
    def purchase(self, item: ItemType) -> None:
        # No nothing - the prices are static
        pass

    def sell(self, item: ItemType) -> None:
        # No nothing - the prices are static
        pass


class ConstantMarket(MarketModel):
    def __init__(
        self, item_prices: Dict[BombType | PowerupType, int], increment: int = 1
    ) -> None:
        super().__init__(item_prices)
        self.increment = parse_market_increment(increment)

    def purchase(self, item: ItemType) -> None:
        price = self.item_prices[item]
        self.item_prices[item] = price + self.increment

    def sell(self, item: ItemType) -> None:
        self.item_prices[item] = max(
            self.item_prices[item] - self.increment, self.orig_prices[item]
        )


class ModelMarket(MarketModel):
    def purchase(self, item: ItemType) -> None:
        pass

    def sell(self, item: ItemType) -> None:
        pass
