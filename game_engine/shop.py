from __future__ import annotations

from copy import deepcopy
from typing import List, Optional, Union, Tuple
from cfg import value_limits as limits
from common.bomb_dictionary import BombType
from common.item_dictionary import PowerupType, READY_ITEM, ItemType
from game_engine.session_parser import (
    SessionPlayer,
)
from game_engine.render_state import RenderState, ShopRenderState
from common.tile_dictionary import EMPTY_TILE_ID, DIRT_TILE_ID, ROCK1_TILE_ID
import random
from game_engine.entities.pickup import Pickup, PickupType
from game_engine.entities.player import add_bomb_to_inventory
import numpy as np
from game_engine.entities.tool import TOOL_DIG_POWER, ToolType, KEVLAR_HEALTH_BOOST
from uuid import UUID
from game_engine.agent_state import Action
from common.logger import get_logger
from game_engine.shop_pricing import MarketParameters, ShopPricing, MarketType


class Shop:
    def __init__(
        self,
        players: List[SessionPlayer],
        market_type: MarketType,
        market_increment: int = 1,
        market_parameters: MarketParameters = MarketParameters(),
        banned_items: frozenset[ItemType] = frozenset(),
    ) -> None:
        self.players = players
        self.log = get_logger()
        self.market_type = market_type

        self.pricing = ShopPricing(market_type, market_increment, market_parameters, banned_items)
        self.items = self.pricing.get_items()

        self.COLS = 4

        self.tilemap = self.make_mock_tilemap()
        self.pickups = self.make_mock_pickups()

        self.cursor_positions: List[Tuple[UUID, ItemType | str]] = []
        self.cursor_visual_positions: List[Tuple[UUID, int]] = []
        self.state: List[Tuple[str, bool]] = []
        self.reset_shop()

    @property
    def all_done(self) -> bool:
        all_done = True
        for _, state in self.state:
            if not state:
                all_done = False
                break

        return all_done

    def remove_player(self, name: str) -> None:
        player = self.get_player(name)
        if player is None:
            return
        self.players.remove(player)
        self.state = [(name_, ready) for name_, ready in self.state if name_ != name]
        self.cursor_positions = [
            (pid, pos) for pid, pos in self.cursor_positions if pid != player.id
        ]
        self.cursor_visual_positions = [
            (pid, pos) for pid, pos in self.cursor_visual_positions if pid != player.id
        ]

    def update_state(self, items, state, cursor_positions, players=None):
        self.items = items
        self.state = state
        self.cursor_positions = cursor_positions
        if players is not None:
            self.players = players

    def on_shop_start(self) -> None:
        self.pricing.on_shop_start()
        self.items = self.pricing.get_items()

    def reset_shop(self):
        self.state = []
        self.cursor_positions: List[Tuple[UUID, ItemType | str]] = []
        self.cursor_visual_positions: List[Tuple[UUID, int]] = []
        for player in self.players:
            self._init_player(player)

    def add_player(self, player: SessionPlayer) -> None:
        self.players.append(player)
        self._init_player(player)

    def _init_player(self, player: SessionPlayer) -> None:
        self.state.append((player.name, False))
        self.cursor_positions.append((player.id, self.items[0][0]))
        self.cursor_visual_positions.append((player.id, 0))

    def get_state(self) -> ShopRenderState:
        width, height = 64, 45

        gps = [p.to_player() for p in self.players]
        renderState = RenderState(
            width=width,
            height=height,
            tilemap=self.tilemap,
            explosions=np.zeros((height, width), dtype=np.uint8),
            players=gps,
            pickups=self.pickups,
        )

        return ShopRenderState(
            renderState=renderState,
            completed=self.all_done,
            cursor_positions=self.cursor_positions,
            items=self.items,
            ready=list(self.state),
        )

    def get_player(self, player_name: str) -> Optional[SessionPlayer]:
        for p in self.players:
            if p.name == player_name:
                return p
        else:
            return None

    def get_player_state(self, player_name: str) -> bool:
        for i, (name, state) in enumerate(self.state):
            if name == player_name:
                return state
        else:
            return False

    def get_player_state_by_id(self, id: UUID) -> bool:
        player = self.get_player_by_id(id)
        if player is None:
            return False
        return self.get_player_state(player.name)

    def get_player_by_id(self, id: UUID) -> Optional[SessionPlayer]:
        for p in self.players:
            if p.id == id:
                return p
        else:
            return None

    def move_player(self, id: UUID, action: Action):
        state = self.get_player_state_by_id(id)
        if state:
            return
        old = None
        for pid, vp in self.cursor_visual_positions:
            if pid == id:
                old = vp
        assert old is not None, "Player id not found in shop"
        num_items = len(self.items)

        row = old // self.COLS
        col = old % self.COLS
        max_row = (num_items - 1) // self.COLS

        new_pos = old
        if action == Action.UP:
            if row > 0:
                new_pos = (row - 1) * self.COLS + col
        elif action == Action.DOWN:
            new = (row + 1) * self.COLS + col
            if row < max_row and new < num_items:
                new_pos = new
        elif action == Action.LEFT:
            if col > 0:
                new_pos = row * self.COLS + (col - 1)
        elif action == Action.RIGHT:
            new = row * self.COLS + (col + 1)
            if col < self.COLS - 1 and new < num_items:
                new_pos = new

        new_item = self.items[new_pos][0]
        self.move(id, new_item)
        for idx, (p_id, p_pos) in enumerate(self.cursor_visual_positions):
            if p_id == id:
                self.cursor_visual_positions[idx] = (p_id, new_pos)

    def move(self, id: UUID, pos: Union[ItemType, str]):
        for idx, (p_id, p_pos) in enumerate(self.cursor_positions):
            if p_id == id:
                self.cursor_positions[idx] = (p_id, pos)

    def get_player_cursor(self, id: UUID) -> Tuple[UUID, ItemType | str]:
        for idx, (p_id, p_pos) in enumerate(self.cursor_positions):
            if p_id == id:
                return self.cursor_positions[idx]

        raise ValueError("Unknown player")

    def get_player_cursor_index(self, id: UUID) -> Tuple[UUID, int]:
        for idx, (p_id, p_pos) in enumerate(self.cursor_visual_positions):
            if p_id == id:
                return self.cursor_visual_positions[idx]

        raise ValueError("Unknown player")

    def purchase_current(self, id: UUID) -> bool:
        uid, idx = self.get_player_cursor_index(id)
        player = self.get_player_by_id(id)
        if player is None:
            return False
        return self.purchase(idx, player.name)

    def sell_current(self, id: UUID) -> bool:
        uid, idx = self.get_player_cursor_index(id)
        player = self.get_player_by_id(id)
        if player is None:
            return False
        return self.sell(idx, player.name)

    def purchase(self, item_index: int, player_name: str) -> bool:
        item, price = self.items[item_index]
        client_player = self.get_player(player_name)
        if client_player is None or price is None:
            return False

        # Ready button is special
        if item == READY_ITEM:
            for i, (name, state) in enumerate(self.state):
                if name == player_name:
                    self.state[i] = (name, True)

            all_ready = True
            for _, state in self.state:
                if not state:
                    all_ready = False
                    break
            if all_ready:
                self.log.info("INFO: All ready on shop.")
            return True

        balance = client_player.money - price
        if balance < 0:
            return False
        if balance > limits.MONEY_MAX:
            self.log.warning("Skipped purchase for %s: balance out of range", player_name)
            return False

        if isinstance(item, PowerupType):
            if not self.apply_powerup(client_player, item):
                return False
        elif not add_bomb_to_inventory(client_player.inventory, item):
            self.log.warning("Skipped purchase for %s: bomb inventory limit", player_name)
            return False

        # purchase successful
        client_player.money = balance
        self.pricing.purchase(item)
        self.items = self.pricing.get_items()
        return True

    def sell(self, item_index: int, player_name: str) -> bool:
        item, price = self.items[item_index]
        client_player = self.get_player(player_name)
        if client_player is None or price is None:
            return False

        # Ready button is special
        if item == READY_ITEM:
            for i, (name, state) in enumerate(self.state):
                if name == player_name:
                    self.state[i] = (name, False)
            return True
        if isinstance(item, BombType):
            if not any(bt == item and count > 0 for bt, count in client_player.inventory):
                return False
        elif isinstance(item, PowerupType):
            if client_player.tools.get(ToolType.from_powerup(item), 0) == 0:
                return False
        else:
            return False

        # A sale pays the post-sale price, which can be lower than the current price.
        if client_player.money + price > limits.MONEY_MAX:
            preview = deepcopy(self.pricing.market)
            preview.sell(item)
            sale_price = preview.item_prices[item]
            if client_player.money + sale_price > limits.MONEY_MAX:
                self.log.warning("Skipped sale for %s: balance out of range", player_name)
                return False

        if isinstance(item, BombType):
            for i, (bt, count) in enumerate(client_player.inventory):
                if bt == item and count > 0:
                    client_player.inventory[i] = (bt, count - 1)
        else:
            self.remove_powerup(client_player, item)

        self.pricing.sell(item)
        self.items = self.pricing.get_items()
        client_player.money += self.pricing.market.item_prices[item]
        return True

    def apply_powerup(self, player: SessionPlayer, item: PowerupType) -> bool:
        """Apply a powerup to a player."""
        # Count the purchase in player.tools so the shop renderer can show a
        # cumulative bar per powerup type (matches how bomb counts are shown).
        tool_type = ToolType.from_powerup(item)
        count = player.tools.get(tool_type, 0)
        dig_power = player.dig_power + TOOL_DIG_POWER[tool_type]
        health = player.max_health
        if item == PowerupType.KEVLAR_VEST:
            health += KEVLAR_HEALTH_BOOST

        if (count >= limits.TOOL_COUNT_MAX or dig_power > limits.DIG_POWER_MAX
                or health > limits.HEALTH_MAX):
            self.log.warning("Skipped powerup for %s: tool count, digging power, or health limit", player.name)
            return False
        player.tools[tool_type] = count + 1
        player.dig_power = dig_power
        player.max_health = health
        return True

    def remove_powerup(self, player: SessionPlayer, item: PowerupType) -> None:
        tool_type = ToolType.from_powerup(item)
        player.tools[tool_type] = player.tools.get(tool_type, 0) - 1

        if item == PowerupType.KEVLAR_VEST:
            player.max_health -= KEVLAR_HEALTH_BOOST
            return
        dp = TOOL_DIG_POWER.get(tool_type)
        if dp is not None:
            player.dig_power -= dp

    # ███╗   ███╗ ██████╗  ██████╗██╗  ██╗███████╗
    # ████╗ ████║██╔═══██╗██╔════╝██║ ██╔╝██╔════╝
    # ██╔████╔██║██║   ██║██║     █████╔╝ ███████╗
    # ██║╚██╔╝██║██║   ██║██║     ██╔═██╗ ╚════██║
    # ██║ ╚═╝ ██║╚██████╔╝╚██████╗██║  ██╗███████║
    # ╚═╝     ╚═╝ ╚═════╝  ╚═════╝╚═╝  ╚═╝╚══════╝

    def make_mock_tilemap(self, width: int = 64, height: int = 45) -> np.ndarray:
        """Generate a random tilemap for map preview."""
        tiles = np.full((height, width), EMPTY_TILE_ID, dtype=np.uint8)

        # Fill borders with bedrock
        tiles[0, :] = ROCK1_TILE_ID
        tiles[-1, :] = ROCK1_TILE_ID
        tiles[:, 0] = ROCK1_TILE_ID
        tiles[:, -1] = ROCK1_TILE_ID

        # Scatter dirt and bedrock randomly
        for y in range(1, height - 1):
            for x in range(1, width - 1):
                r = random.random()
                if r < 0.5:
                    tiles[y, x] = DIRT_TILE_ID
                elif r < 0.6:
                    tiles[y, x] = ROCK1_TILE_ID

        return tiles

    def make_mock_pickups(self) -> list[Pickup]:
        """Create some mock treasure pickups for map preview."""
        pickups = []
        for _ in range(15):
            pickups.append(
                Pickup(
                    x=random.randint(2, 61),
                    y=random.randint(2, 42),
                    pickup_type=PickupType.TREASURE,
                    value=100,
                )
            )
        return pickups
