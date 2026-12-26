from __future__ import annotations
from game_engine.shop_pricing import MarketParameters, MarketType, parse_banned_items, parse_market_increment
from enum import IntEnum
from math import isfinite
from typing import List, Tuple, Dict
from common.config_reader import ConfigReader
from common.item_dictionary import ItemType
from game_engine.entities import Player
from uuid import UUID, uuid4
from game_engine.entities import BombType, ToolType
from game_engine.spawn_points import SpawnType
from common.player_constants import BASE_DIGGING_POWER, DEFAULT_DEATH_PENALTY
from cfg import value_limits as limits


class SessionMapType(IntEnum):
    RANDOM = 0
    LOAD = 1


class ScoringType(IntEnum):
    SURVIVAL = 0
    DEATHMATCH = 1
    TREASURE_HUNT = 2
    COMBO = 3

    def to_string(self) -> str:
        return self.name.replace("_", " ").capitalize()


COMBO_WEIGHT_LABELS = {
    "weight_survival": "Survival weight",
    "weight_kill": "Kill weight",
    "weight_money": "Treasure weight",
}


def parse_death_penalty(value: float | str | None) -> float | None:
    if value is None or isinstance(value, str) and value.strip().lower() in ("", "none", "null"):
        return None
    message = "Money kept on death (death_penalty) must be between 0 and 1, or null"
    if isinstance(value, bool):
        raise limits.ValueLimitError(message)
    try:
        fraction = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise limits.ValueLimitError(message) from exc
    if not 0 <= fraction <= 1:
        raise limits.ValueLimitError(message)
    return fraction


def parse_plant_cooldown(value: float | str) -> float:
    message = "Plant cooldown (plant_cooldown) must be a finite, non-negative number of seconds"
    if isinstance(value, bool):
        raise limits.ValueLimitError(message)
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise limits.ValueLimitError(message) from exc
    if not isfinite(seconds) or seconds < 0:
        raise limits.ValueLimitError(message)
    return seconds


def parse_reset_plant_cooldown_on_switch(value: bool) -> bool:
    if not isinstance(value, bool):
        raise limits.ValueLimitError("Reset plant cooldown on weapon switch must be true or false")
    return value


class SessionPlayer:

    def __init__(
        self,
        name: str,
        color: Tuple[int, int, int],
        appearance: int,
        money: int,
        base_dig_power: int,
        score: int = 0
    ) -> None:
        if not 0 <= money <= limits.MONEY_MAX:
            raise limits.ValueLimitError(f"Starting money must be between 0 and {limits.MONEY_MAX}")
        if not 0 <= base_dig_power <= limits.DIG_POWER_MAX:
            raise limits.ValueLimitError(f"Base digging power must be between 0 and {limits.DIG_POWER_MAX}")
        self.id: UUID = uuid4()
        self.name = name
        self.color = color
        self.appearance = appearance
        self.created = False
        self.money = money
        self.inventory: List[Tuple[BombType, int]] = []
        self.tools: Dict[ToolType, int] = {}
        self.dig_power = base_dig_power
        self.max_health = min(100, limits.HEALTH_MAX)
        self.score = score

    def to_player(self) -> Player:
        return Player(
            id=self.id,
            name=self.name,
            color=self.color,
            sprite_id=self.appearance,
            money=self.money,
            inventory=self.inventory,
            tools=self.tools,
            dig_power=self.dig_power,
        )


class SessionMap:
    def __init__(
        self,
        maptype: SessionMapType,
        map_path: str = "",
        width: int = 64,
        height: int = 45,
        feature_sizes: List[int] = [20, 5],
        threshold: float = 0.3,
        min_treasure: int = 10,
        max_treasure: int = 40,
        min_tools: int = 5,
        max_tools: int = 20,
        max_rooms: int = 5,
        room_chance: float = 0.1,
    ) -> None:
        if not limits.map_dimensions_fit(width, height):
            raise limits.ValueLimitError(f"Map dimensions must be between 0 and {limits.MAP_DIMENSION_MAX}")
        self.type = maptype
        self.map_path = map_path
        self.width = width
        self.height = height
        self.feature_sizes = feature_sizes
        self.threshold = threshold
        self.min_treasure = min_treasure
        self.max_treasure = max_treasure
        self.min_tools = min_tools
        self.max_tools = max_tools
        self.max_rooms = max_rooms
        self.room_chance = room_chance


class Session:
    def __init__(
        self,
        starting_money: int,
        floating_market: MarketType,
        damage_multiplier: float,
        speed_multiplier: float,
        spawn_type: SpawnType,
        maps: List[SessionMap],
        round_time: int,
        money_inject: int,
        base_dig_power: int,
        scoring_type: ScoringType = ScoringType.SURVIVAL,
        weight_survival: float = 1.0,
        weight_kill: float = 1.0,
        weight_money: float = 1.0,
        count_monster_kills: bool = True,
        market_increment: int = 1,
        market_parameters: MarketParameters = MarketParameters(),
        death_penalty: float | None = DEFAULT_DEATH_PENALTY,
        banned_items: frozenset[ItemType] = frozenset(),
        plant_cooldown: float | str = 0.0,
        reset_plant_cooldown_on_switch: bool = False,
    ) -> None:
        if len(maps) > limits.ROUNDS_MAX:
            raise limits.ValueLimitError(f"A session cannot exceed {limits.ROUNDS_MAX} rounds")
        if not 0 <= starting_money <= limits.MONEY_MAX:
            raise limits.ValueLimitError(f"Starting money must be between 0 and {limits.MONEY_MAX}")
        if not 0 <= base_dig_power <= limits.DIG_POWER_MAX:
            raise limits.ValueLimitError(f"Base digging power must be between 0 and {limits.DIG_POWER_MAX}")
        self.valid = True
        self.starting_money = starting_money
        self.floating_market = floating_market
        self.market_increment = market_increment
        self.market_parameters = market_parameters
        self.banned_items = banned_items
        self.damage_multiplier = damage_multiplier
        self.speed_multiplier = speed_multiplier
        self.spawn_type = spawn_type
        self.round_time = round_time
        self.maps = maps
        self.money_inject = money_inject
        self.death_penalty = parse_death_penalty(death_penalty)
        self.plant_cooldown = parse_plant_cooldown(plant_cooldown)
        self.reset_plant_cooldown_on_switch = parse_reset_plant_cooldown_on_switch(
            reset_plant_cooldown_on_switch
        )
        self.base_dig_power = base_dig_power
        self.scoring_type = scoring_type
        self.weight_survival = weight_survival
        self.weight_kill = weight_kill
        self.weight_money = weight_money
        self.count_monster_kills = count_monster_kills
        self._current_map = 0

    def get_next_map(self) -> SessionMap:
        next_map = self.maps[self._current_map]
        self._current_map += 1
        return next_map

    def session_complete(self) -> bool:
        return self._current_map >= len(self.maps)

    def rounds_left(self) -> int:
        return len(self.maps) - self._current_map

    def reset(self) -> None:
        self._current_map = 0

    @staticmethod
    def get_dummy() -> Session:
        session = Session(
            0, MarketType.STATIC, 0, 0, SpawnType.EDGES, [], 60, 0, 0
        )
        session.valid = False
        return session

    @staticmethod
    def parse_session(config_path: str) -> Session:
        config = ConfigReader(config_path)
        if not config.config:
            return Session.get_dummy()
        starting_money = config.get_config_mandatory("starting_money", int)
        floating_market = config.get_config_def(
            "floating_market", MarketType.from_config, MarketType.STATIC
        )
        damage_multiplier = config.get_config_mandatory("damage_multiplier", float)
        speed_multiplier = config.get_config_mandatory("speed_multiplier", float)
        spawn_type = config.get_config_mandatory("spawn_type", int)
        round_time = config.get_config_mandatory("round_time", int)
        money_inject = config.get_config_mandatory("money_inject", int)
        base_dig_power = config.get_config_def(
            "base_dig_power", int, BASE_DIGGING_POWER
        )

        scoring_type = config.get_config_def(
            "scoring_type", ScoringType, ScoringType.SURVIVAL
        )

        maps = []
        raw_maps = config.get_config_mandatory("maps", list)
        for raw in raw_maps:
            if isinstance(raw, str):
                if "assets/maps" not in raw:
                    map_path = f"assets/maps/{raw}"
                else:
                    map_path = raw
                maps.append(SessionMap(SessionMapType.LOAD, map_path=map_path))
            else:
                width = raw["width"]
                height = raw["height"]
                feature_sizes = raw["feature_sizes"]
                threshold = raw["threshold"]
                min_treasure = raw["min_treasure"]
                max_treasure = raw["max_treasure"]
                min_tools = raw["min_tools"]
                max_tools = raw["max_tools"]
                max_rooms = raw["max_rooms"]
                room_chance = raw["room_chance"]
                maps.append(
                    SessionMap(
                        SessionMapType.RANDOM,
                        width=width,
                        height=height,
                        feature_sizes=feature_sizes,
                        threshold=threshold,
                        min_treasure=min_treasure,
                        max_treasure=max_treasure,
                        min_tools=min_tools,
                        max_tools=max_tools,
                        max_rooms=max_rooms,
                        room_chance=room_chance,
                    )
                )

        return Session(
            starting_money,
            floating_market,
            damage_multiplier,
            speed_multiplier,
            SpawnType(spawn_type),
            maps,
            round_time,
            money_inject,
            base_dig_power,
            market_parameters=MarketParameters.from_config(config.config),
            market_increment=config.get_config_def("market_increment", parse_market_increment, 1),
            banned_items=parse_banned_items(config.config),
            scoring_type=scoring_type,
            weight_survival=config.get_config_def("weight_survival", float, 1.0),
            weight_kill=config.get_config_def("weight_kill", float, 1.0),
            weight_money=config.get_config_def("weight_money", float, 1.0),
            count_monster_kills=config.get_config_def("count_monster_kills", bool, True),
            death_penalty=config.config.get("death_penalty", DEFAULT_DEATH_PENALTY),
            plant_cooldown=config.config.get("plant_cooldown", 0.0),
            reset_plant_cooldown_on_switch=config.config.get("reset_plant_cooldown_on_switch", False),
        )

    @staticmethod
    def get_single_map_session(map_path: str) -> Session:
        maps = []
        if map_path:
            maps.append(SessionMap(SessionMapType.LOAD, map_path=map_path))
        else:
            maps.append(SessionMap(SessionMapType.RANDOM))
        session = Session(
            starting_money=min(500, limits.MONEY_MAX),
            floating_market=MarketType.STATIC,
            damage_multiplier=1.0,
            speed_multiplier=1.0,
            spawn_type=SpawnType.EDGES,
            maps=maps,
            round_time=60,
            money_inject=0,
            base_dig_power=min(BASE_DIGGING_POWER, limits.DIG_POWER_MAX),
        )
        return session
