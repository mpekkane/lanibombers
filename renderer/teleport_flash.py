"""Flashes at the exit when a player or a bomb is teleported.

The client is not told about teleports. It sees them as a player that jumps and
lands on a teleport tile, or a bomb that appears next to one from further away.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple
from uuid import UUID

import numpy as np

from common.bomb_dictionary import BombType
from common.tile_dictionary import TUNNEL_TILES
from game_engine.entities import Bomb, Player

WHITE = (255, 255, 255)

# Player: white, then a fade to the player's color and to transparent
WHITE_DURATION = 1 / 60
FADE_DURATION = 0.25
PLAYER_FLASH_SIZE = 2.0  # tiles: the exit tile and half of each tile around it

# Bomb: white, fading to transparent
BOMB_FLASH_DURATION = 1 / 6
BOMB_FLASH_SIZE = 1.0

# Longer than a player walks in one frame, shorter than any teleport (tiles)
MIN_JUMP = 0.75


@dataclass
class TeleportFlash:
    tile: Tuple[int, int]
    started_at: float
    color: Optional[Tuple[int, int, int]] = None  # None: a bomb

    @property
    def size(self) -> float:
        return BOMB_FLASH_SIZE if self.color is None else PLAYER_FLASH_SIZE

    def rgba(self, now: float) -> Optional[Tuple[int, int, int, int]]:
        """Current color, or None when the flash is over.

        A player's color is reached halfway through the fade.
        """
        elapsed = now - self.started_at
        if self.color is None:
            progress = elapsed / BOMB_FLASH_DURATION
        else:
            progress = max(0.0, elapsed - WHITE_DURATION) / FADE_DURATION
        if progress >= 1:
            return None
        tint = min(1.0, progress * 2)
        r, g, b = (round(w + (c - w) * tint) for w, c in zip(WHITE, self.color or WHITE))
        return r, g, b, round(255 * (1 - progress))


class TeleportFlashes:
    """Detects teleports from positions and keeps the active flashes."""

    def __init__(self) -> None:
        self.active: List[TeleportFlash] = []
        self._players: Dict[UUID, Tuple[float, float]] = {}
        self._bombs: Optional[Dict[UUID, Tuple[int, int]]] = None

    def update(
        self, players: Sequence[Player], bombs: Sequence[Bomb], tilemap: np.ndarray, now: float
    ) -> None:
        self.active = [flash for flash in self.active if flash.rgba(now) is not None]

        for player in players:
            previous = self._players.get(player.id)
            self._players[player.id] = (player.x, player.y)
            if previous is None or not player.is_alive():
                continue
            if max(abs(player.x - previous[0]), abs(player.y - previous[1])) < MIN_JUMP:
                continue
            tile = int(player.x), int(player.y)
            if _is_teleport(tilemap, *tile):
                self.active.append(TeleportFlash(tile, now, tuple(player.color[:3])))

        before = self._bombs
        self._bombs = {bomb.id: (bomb.x, bomb.y) for bomb in bombs}
        if before is None:
            return
        for bomb in bombs:
            if bomb.id in before:
                x, y = before[bomb.id]
                # A normal push moves a bomb by one tile
                teleported = abs(bomb.x - x) + abs(bomb.y - y) > 1
            else:
                teleported = self._placed_through_teleport(bomb)
            if teleported and any(
                _is_teleport(tilemap, bomb.x + dx, bomb.y + dy)
                for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0))
            ):
                self.active.append(TeleportFlash((bomb.x, bomb.y), now))

    def _placed_through_teleport(self, bomb: Bomb) -> bool:
        """A new bomb that is not where its owner is."""
        owner = self._players.get(bomb.owner_id)
        if owner is None or bomb.bomb_type == BombType.GRASSHOPPER_HOP:
            return False
        return max(abs(bomb.x + 0.5 - owner[0]), abs(bomb.y + 0.5 - owner[1])) > 1


def _is_teleport(tilemap: np.ndarray, x: int, y: int) -> bool:
    height, width = tilemap.shape
    return 0 <= x < width and 0 <= y < height and int(tilemap[y, x]) in TUNNEL_TILES
