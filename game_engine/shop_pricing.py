from __future__ import annotations
from typing import List, Tuple, Dict
from common.config_reader import ConfigReader
from dataclasses import dataclass
from enum import IntEnum
from cfg.value_limits import ValueLimitError
from common.bomb_dictionary import BOMB_TYPES, BombType
from common.item_dictionary import PowerupType, READY_ITEM, ItemType
from game_engine.entities.tool import ToolType
from abc import ABC, abstractmethod
import math
import random


SHOP_ITEMS: tuple[ItemType, ...] = (*BOMB_TYPES, *PowerupType)


def parse_banned_items(config: dict) -> frozenset[ItemType]:
    bans = config.get("banned_items", {})
    try:
        bombs = {BombType(value) for value in bans.get("bombs", [])}
        tools = {ToolType(value) for value in bans.get("tools", [])}
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueLimitError("Invalid banned items") from exc
    return frozenset(
        item for item in SHOP_ITEMS
        if (item in bombs if isinstance(item, BombType) else ToolType.from_powerup(item) in tools)
    )


def encode_banned_items(items: frozenset[ItemType] | set[ItemType]) -> dict[str, list[int]]:
    return {
        "bombs": sorted(int(item) for item in items if isinstance(item, BombType)),
        "tools": sorted(
            int(ToolType.from_powerup(item)) for item in items if isinstance(item, PowerupType)
        ),
    }


class MarketType(IntEnum):
    STATIC = 1
    DYNAMIC_CONSTANT = 2
    DYNAMIC_SUPPLY = 3
    DYNAMIC_POPULARITY = 4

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


@dataclass(frozen=True)
class MarketParameters:
    initial_supply: int = 50
    restock: int = 20
    supply_sensitivity: float = 0.5
    supply_randomness: bool = True
    softmax_sensitivity: float = 0.1
    price_sensitivity: float = 0.25

    @classmethod
    def from_config(cls, config: dict) -> MarketParameters:
        supply = config.get("initial_supply", cls.initial_supply)
        if (
            isinstance(supply, bool)
            or not isinstance(supply, (int, str))
            or int(supply) < 1
        ):
            raise ValueError("Initial supply must be a positive integer")

        restock = config.get("restock", cls.restock)
        if (
            isinstance(restock, bool)
            or not isinstance(restock, (int, str))
            or int(restock) < 0
        ):
            raise ValueError("Restock must be a non-negative integer")

        supply_randomness = config.get("supply_randomness", cls.supply_randomness)
        if not isinstance(supply_randomness, bool):
            raise ValueError("Supply randomness must be true or false")

        def sensitivity(key: str, default: float) -> float:
            value = config.get(key, default)
            if isinstance(value, bool) or not 0 <= float(value) <= 100:
                raise ValueError(f"{key} must be between 0 and 100")
            return float(value)

        return cls(
            initial_supply=int(supply),
            restock=int(restock),
            supply_randomness=supply_randomness,
            supply_sensitivity=sensitivity(
                "supply_sensitivity", cls.supply_sensitivity
            ),
            softmax_sensitivity=sensitivity(
                "softmax_sensitivity", cls.softmax_sensitivity
            ),
            price_sensitivity=sensitivity("price_sensitivity", cls.price_sensitivity),
        )


MARKET_FIELDS = {
    MarketType.DYNAMIC_CONSTANT: {"market_increment": "Market increment"},
    MarketType.DYNAMIC_SUPPLY: {
        "initial_supply": "Initial supply",
        "restock": "Restock per round",
        "supply_sensitivity": "Supply sensitivity",
        "supply_randomness": "Randomize restock",
    },
    MarketType.DYNAMIC_POPULARITY: {
        "softmax_sensitivity": "Softmax sensitivity",
        "price_sensitivity": "Price sensitivity",
    },
}


class MarketModel(ABC):
    def __init__(self, item_prices: Dict[ItemType, int]) -> None:
        self.item_prices = item_prices
        self.orig_prices = item_prices.copy()

    def on_shop_start(self) -> None:
        """Called once before the server broadcasts each shop, including the first."""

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
        market_type: MarketType,
        item_prices: Dict[ItemType, int],
        increment: int = 1,
        parameters: MarketParameters = MarketParameters(),
    ) -> MarketModel:
        if market_type == MarketType.STATIC:
            return StaticMarket(item_prices)
        elif market_type == MarketType.DYNAMIC_CONSTANT:
            return ConstantMarket(item_prices, increment)
        elif market_type == MarketType.DYNAMIC_SUPPLY:
            return SupplyMarket(
                item_prices,
                initial_supply=parameters.initial_supply,
                sensitivity=parameters.supply_sensitivity,
                restock=parameters.restock,
                supply_randomness=parameters.supply_randomness,
            )
        elif market_type == MarketType.DYNAMIC_POPULARITY:
            return PopularityMarket(
                item_prices,
                parameters.softmax_sensitivity,
                parameters.price_sensitivity,
            )
        else:
            raise ValueError("Unknown market type")


class ShopPricing:
    def __init__(
        self,
        market_type: MarketType,
        increment: int = 1,
        parameters: MarketParameters = MarketParameters(),
        banned_items: frozenset[ItemType] = frozenset(),
    ) -> None:
        self.market_type = market_type

        self.banned_items = banned_items

        self.init_prices()
        self.market = MarketFactory.get_market(
            market_type, self.item_prices, increment, parameters
        )

    def init_prices(self) -> None:
        price_config = ConfigReader("cfg/shop_prices.yaml")

        self.item_prices: Dict[ItemType, int] = {
            item: price_config.get_config_mandatory(item.name, int)
            for item in SHOP_ITEMS
            if item not in self.banned_items
        }

    def get_items(self) -> List[Tuple[ItemType | str, int | None]]:
        items: List[Tuple[ItemType | str, int | None]] = [
            (item, self.market.item_prices.get(item)) for item in SHOP_ITEMS
        ]
        items.append((READY_ITEM, 0))
        return items

    def on_shop_start(self) -> None:
        self.market.on_shop_start()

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


class SupplyMarket(MarketModel):
    """
    This market prices the items with relative scarcity.
    When items become more scarce, i.e., are purchased, the price increases.
    When items are abundant, their price drops.
    After each round the stock of items increase, and the prices are changed accordingly.
    """

    def __init__(
        self,
        item_prices: Dict[ItemType, int],
        initial_supply: int = MarketParameters.initial_supply,
        sensitivity: float = MarketParameters.supply_sensitivity,
        restock: int = MarketParameters.restock,
        supply_randomness: bool = MarketParameters.supply_randomness
    ) -> None:
        super().__init__(item_prices)
        self.initial_supply = initial_supply
        self.restock = restock
        self.sensitivity = sensitivity
        self.supply_randomness = supply_randomness
        self.first = True
        self.supply = dict.fromkeys(item_prices, initial_supply)

    def purchase(self, item: ItemType) -> None:
        self.supply[item] = self.supply[item] - 1
        self.update_price(item)

    def sell(self, item: ItemType) -> None:
        self.supply[item] = self.supply[item] + 1
        self.update_price(item)

    def update_price(self, item: ItemType) -> None:
        orig_price = self.orig_prices[item]
        supply = self.supply[item]
        price = orig_price * math.exp(
            self.sensitivity * (self.initial_supply - supply) / self.initial_supply
        )
        self.item_prices[item] = max(math.floor(price), 1)

    def on_shop_start(self) -> None:
        if self.first:
            self.first = False
        else:
            for item, _ in self.supply.items():
                if self.supply_randomness:
                    r = random.random()
                else:
                    r = 1
                self.supply[item] += math.floor(r * self.restock)
                self.update_price(item)


class PopularityMarket(MarketModel):
    """
    This market prices the items with relative popularity.
    When items are purchased, their popularity grows, and when they are sold, the
    popularity decreases. The relative popularity is softmax over the popularities.
    Currently the nominal popularity of all items is the same, this is a design choice.
    It could be altered, which changes the price update step a bit.
    """

    def __init__(
        self,
        item_prices: Dict[ItemType, int],
        softmax_sensitivity: float = MarketParameters.softmax_sensitivity,
        price_sensitivity: float = MarketParameters.price_sensitivity,
    ) -> None:
        super().__init__(item_prices)

        self.popularity = dict.fromkeys(item_prices, 0)
        self.softmax_sens = softmax_sensitivity
        self.price_sensitivity = price_sensitivity
        self.num_items = len(item_prices)

    def purchase(self, item: ItemType) -> None:
        self.popularity[item] += 1
        self.update_prices()

    def sell(self, item: ItemType) -> None:
        self.popularity[item] -= 1
        self.update_prices()

    def update_prices(self) -> None:
        max_popularity = max(self.popularity.values())

        weights = {
            item: math.exp(self.softmax_sens * (popularity - max_popularity))
            for item, popularity in self.popularity.items()
        }

        total_popularity = sum(weights.values())

        for item, weight in weights.items():
            relative_popularity = weight / total_popularity

            self.item_prices[item] = math.floor(
                self.orig_prices[item]
                * (self.num_items * relative_popularity) ** self.price_sensitivity
            )
