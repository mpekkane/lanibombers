from __future__ import annotations

import random
from typing import List, Tuple, Dict
from game_engine.clock import Clock
from game_engine.entities import DynamicEntity
from game_engine.entities import Bomb, BombType
from game_engine.entities import Tool, ToolType, Treasure
from common.bomb_dictionary import BOMB_TYPES
from dataclasses import dataclass, field
from game_engine.utils import xy_to_tile
from common.logger import get_logger
from common.player_constants import BASE_DIGGING_POWER
from cfg import value_limits as limits
import struct


def add_bomb_to_inventory(inventory: List[Tuple[BombType, int]], bomb_type: BombType) -> bool:
    for i, (kind, count) in enumerate(inventory):
        if kind == bomb_type:
            if count >= limits.BOMB_COUNT_MAX:
                return False
            inventory[i] = (kind, count + 1)
            return True
    if len(inventory) >= limits.INVENTORY_ENTRIES_MAX:
        return False
    inventory.append((bomb_type, 1))
    return True


@dataclass
class Player(DynamicEntity):
    inventory: List[Tuple[BombType, int]] = field(default_factory=lambda: [])
    tools: Dict[ToolType, int] = field(default_factory=lambda: {})
    selected: int = 0
    dig_power: int = BASE_DIGGING_POWER
    selected_type: BombType = BombType.SMALL_BOMB

    byte_size = None
    _player_format = struct.Struct("!BBBBIBBB")

    def to_bytes(self) -> bytes:
        name = self.name.encode("utf-8")
        if len(self.name) > limits.PLAYER_NAME_CHARS_MAX or len(name) > limits.PLAYER_NAME_BYTES_MAX:
            raise ValueError("Player name exceeds its character or UTF-8 byte limit")
        for label, value, maximum in (
            ("money", self.money, limits.MONEY_MAX),
            ("dig power", self.dig_power, limits.DIG_POWER_MAX),
            ("selected inventory index", self.selected, limits.SELECTED_MAX),
        ):
            if not 0 <= value <= maximum:
                raise ValueError(f"Player {label} must be between 0 and {maximum}")
        if len(self.inventory) > limits.INVENTORY_ENTRIES_MAX:
            raise ValueError(f"Player inventory cannot exceed {limits.INVENTORY_ENTRIES_MAX} entries")
        stats = (self.money | self.dig_power << 14 | self.selected << 21
                 | int(BombType(self.selected_type)) << 26)
        inventory = bytearray()
        for bomb_type, count in self.inventory:
            inventory.extend(bytes((int(BombType(bomb_type)), count)))
        tools = bytearray()
        for tool_type, count in self.tools.items():
            if not 0 <= count <= limits.TOOL_COUNT_MAX:
                raise ValueError(f"Tool count must be between 0 and {limits.TOOL_COUNT_MAX}")
            tools.append(int(ToolType(tool_type)) << 5 | count)
        header = self._player_format.pack(
            self.sprite_id, *self.color, stats, len(name), len(self.inventory), len(tools)
        )
        return DynamicEntity.to_bytes(self) + header + name + inventory + tools

    @staticmethod
    def from_bytes(buffer: bytes) -> Player:
        base_size = DynamicEntity.byte_size
        base = DynamicEntity.from_bytes(buffer[:base_size])
        start = base_size + Player._player_format.size
        sprite, r, g, b, stats, name_size, inventory_size, tools_size = (
            Player._player_format.unpack(buffer[base_size:start])
        )
        if (inventory_size > limits.INVENTORY_ENTRIES_MAX
                or name_size > limits.PLAYER_NAME_BYTES_MAX or tools_size > len(ToolType)):
            raise ValueError("Invalid player record counts")
        if len(buffer) != start + name_size + inventory_size * 2 + tools_size:
            raise ValueError("Invalid player record size")
        name = buffer[start:start + name_size].decode("utf-8")
        if len(name) > limits.PLAYER_NAME_CHARS_MAX or stats >> 31:
            raise ValueError("Invalid player name or reserved stats bits")
        start += name_size
        inventory = []
        for _ in range(inventory_size):
            inventory.append((BombType(buffer[start]), buffer[start + 1]))
            start += 2
        tools = {}
        for packed in buffer[start:]:
            tools[ToolType(packed >> 5)] = packed & 31
        return Player(
            id=base.id, x=base.x, y=base.y, speed=base.speed, health=base.health,
            direction=base.direction, entity_type=base.entity_type, state=base.state,
            name=name, sprite_id=sprite, color=(r, g, b), money=stats & 16383,
            dig_power=(stats >> 14) & 127, selected=(stats >> 21) & 31,
            selected_type=BombType((stats >> 26) & 31),
            inventory=inventory, tools=tools,
        )

    def test_inventory(self) -> None:
        self.inventory.append((BombType.SMALL_BOMB, 50))
        self.inventory.append((BombType.BIG_BOMB, 50))
        self.inventory.append((BombType.C4, 10))
        self.inventory.append((BombType.URETHANE, 10))
        self.inventory.append((BombType.LANDMINE, 20))
        self.inventory.append((BombType.SMALL_REMOTE, 20))
        self.inventory.append((BombType.BIG_REMOTE, 20))
        self.inventory.append((BombType.DYNAMITE, 20))
        self.inventory.append((BombType.NUKE, 5))
        self.inventory.append((BombType.SMALL_CROSS_BOMB, 10))
        self.inventory.append((BombType.BIG_CROSS_BOMB, 5))
        self.inventory.append((BombType.GRASSHOPPER, 10))
        self.inventory.append((BombType.FLAME_BARREL, 10))
        self.inventory.append((BombType.CRACKER_BARREL, 10))
        self.inventory.append((BombType.DIGGER_BOMB, 10))
        self.inventory.append((BombType.BIOSLIME, 20))
        self.inventory.append((BombType.METAL_PLATE, 20))
        self.inventory.append((BombType.FLAMETHROWER, 30))
        self.inventory.append((BombType.FIRE_EXTINGUISHER, 30))
        self.inventory.append((BombType.CLONE, 10))
        self.inventory.append((BombType.TELEPORT, 10))
        self.inventory.append((BombType.GRENADE, 15))

    def initialize_player(self, money: int) -> None:
        pass

    def select(self, target_type: BombType) -> bool:
        previous_type = (
            self.inventory[self.selected][0]
            if 0 <= self.selected < len(self.inventory) else None
        )
        self.remove_empty_weapons()
        for i, (bomb_type, _) in enumerate(self.inventory):
            if bomb_type == target_type:
                self.set_selected(i)
                return bomb_type != previous_type
        return False

    def remove_empty_weapons(self) -> None:
        for i in reversed(range(len(self.inventory))):
            if self.inventory[i][1] <= 0:
                del self.inventory[i]
                if self.selected > i:
                    self.selected -= 1
        if self.inventory:
            self.set_selected(min(self.selected, len(self.inventory) - 1))
        else:
            self.selected = 0

    def update_selected(self, change: int) -> None:
        self.set_selected(self.selected + change)

    def set_selected(self, val: int) -> None:
        if not 0 <= val < min(len(self.inventory), limits.SELECTED_MAX + 1):
            return
        self.selected = val
        self.set_selected_bomb_type()

    def set_selected_bomb_type(self) -> None:
        selected_bomb_type, bomb_count = self.inventory[self.selected]
        self.selected_type = selected_bomb_type

    def plant_bomb(self, placed_at: float | None = None) -> Bomb | None:
        if not self.inventory:
            return None

        # Ensure selected index is valid
        if self.selected >= len(self.inventory):
            self.set_selected(len(self.inventory) - 1)

        selected_bomb_type, bomb_count = self.inventory[self.selected]
        vx, vy = xy_to_tile(self.x, self.y)

        if bomb_count <= 0:
            return None

        bomb = Bomb(
            x=vx,
            y=vy,
            bomb_type=selected_bomb_type,
            placed_at=Clock.now() if placed_at is None else placed_at,
            owner_id=self.id,
            direction=self.direction,  # Pass player's direction for directed weapons
        )
        # Inventory is decremented on the engine thread after the placement
        # has been accepted (tile-occupancy check passes) — see
        # GameEngine.process_inputs.
        return bomb

    def pickup_tool(self, tool: Tool) -> bool:
        count = self.tools.get(tool.tool_type, 0)
        log = get_logger()
        if count >= limits.TOOL_COUNT_MAX or self.dig_power + tool.dig_power > limits.DIG_POWER_MAX:
            log.warning("Skipped %s pickup for %s: tool count or digging power limit", tool.tool_type.name, self.name)
            return False
        if tool.tool_type == ToolType.CRATE and len(self.inventory) >= limits.INVENTORY_ENTRIES_MAX:
            log.warning("Skipped crate pickup for %s: inventory is full", self.name)
            return False

        self.tools[tool.tool_type] = count + 1

        # update dig power
        self.dig_power += tool.dig_power

        # heal with medpack
        if tool.tool_type == ToolType.MEDPACK:
            self.health = max(min(100, limits.HEALTH_MAX), self.health)

        # random weapons from a crate
        if tool.tool_type == ToolType.CRATE:
            got_type = random.choice(BOMB_TYPES)
            got_amount = random.randint(0, min(10, limits.BOMB_COUNT_MAX))
            self.inventory.append((got_type, got_amount))
            log.info(f"Picked up {got_amount} {got_type}")

        log.info(f"Picked up {tool.tool_type}")
        log.info(f"Tools: {self.tools}")
        log.info(f"Health: {self.health}")
        return True

    def pickup_treasure(self, treasure: Treasure) -> bool:
        if not self.add_money(treasure.value):
            return False

        log = get_logger()
        log.info(f"Picked up {treasure.treasure_type}")
        log.info(f"Money: {self.money}")
        return True

    def get_dig_power(self) -> int:
        return self.dig_power
