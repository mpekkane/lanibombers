from dataclasses import dataclass, field
from enum import IntEnum
from typing import List, Tuple, Union
from uuid import UUID
import numpy as np
from common.item_dictionary import ItemType
from game_engine.entities import DynamicEntity, Pickup, Bomb, Player
from common.bomb_dictionary import BombType
from common.item_dictionary import PowerupType


class ExplosionVisual(IntEnum):
    NONE = 0
    EXPLOSION = 1
    SMOKE1 = 2
    SMOKE2 = 3
    EXTINGUISHER = 4
    NUKE = 5


class SoundType(IntEnum):
    EXPLOSION = 1
    SMALL_EXPLOSION = 2
    URETHANE = 3
    DIG = 4
    TREASURE = 5
    DIE = 6
    MONSTER = 7


@dataclass
class RenderState:
    """State data exported for the renderer"""

    width: int
    height: int
    tilemap: np.ndarray  # uint8, shape (height, width)
    explosions: np.ndarray  # uint8, shape (height, width), see ExplosionVisual enum
    players: List[Player] = field(default_factory=list)
    monsters: List[DynamicEntity] = field(default_factory=list)
    pickups: List[Pickup] = field(default_factory=list)
    bombs: List[Bomb] = field(default_factory=list)
    server_time: float = 0.0  # Server clock at interpolation time
    sounds: List[int] = field(default_factory=list)
    running: bool = True
    round_time_left: float = 0.0


@dataclass
class ShopRenderState:
    renderState: RenderState
    completed: bool
    cursor_positions: List[Tuple[UUID, ItemType | str]] = field(default_factory=list)
    items: List[Tuple[Union[BombType, PowerupType, str], int]] = field(
        default_factory=list
    )
    ready: List[Tuple[str, bool]] = field(default_factory=list)  # (name, ready)
