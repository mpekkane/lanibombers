"""Flame propagation for the flame barrel, flamethrower and fire extinguisher.

The whole path is calculated at detonation as a list of rings. Each ring is a
boolean mask that burns as its own event.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import random
from typing import List, Optional, Set, Tuple
from uuid import UUID

import numpy as np

from game_engine.engine_utils import flood_fill
from game_engine.entities.bomb import Bomb
from game_engine.entities.dynamic_entity import Direction

DIRECTION_VECTORS = {
    Direction.UP: (0, -1),
    Direction.DOWN: (0, 1),
    Direction.LEFT: (-1, 0),
    Direction.RIGHT: (1, 0),
}


@dataclass
class Flame:
    """One flame, shared by all of its rings."""

    source: Bomb
    damage: int = 0
    extinguisher: bool = False
    # Players and monsters already burnt: a flame hits each of them only once
    hit: Set[UUID] = field(default_factory=set)


@dataclass
class FlameWave:
    """Event target: one ring of a flame."""

    flame: Flame
    mask: np.ndarray
    # Tile straight ahead of the shooter that this ring crosses on its way out.
    # It does not burn the shooter, so they can walk forward while firing.
    shooter_safe_tile: Optional[Tuple[int, int]] = None

    def spares(self, entity_id: UUID, tile: Tuple[int, int]) -> bool:
        return tile == self.shooter_safe_tile and entity_id == self.flame.source.owner_id


def cone_contains(direction: Optional[Direction], rx, ry):
    """Is an offset from the start tile inside the 90-degree cone?

    Works on numbers and numpy arrays. No direction means no limit.
    """
    if direction is None:
        return (rx == rx) & (ry == ry)
    dx, dy = DIRECTION_VECTORS[direction]
    forward = rx * dx + ry * dy
    sideways = abs(rx * dy) + abs(ry * dx)
    return sideways <= forward


def open_area_size(max_distance: int, direction: Optional[Direction] = None) -> int:
    """Number of tiles the flame fills when nothing is in the way."""
    ry, rx = np.mgrid[-max_distance:max_distance + 1, -max_distance:max_distance + 1]
    in_range = abs(rx) + abs(ry) <= max_distance
    return int(np.count_nonzero(in_range & cone_contains(direction, rx, ry)))


def calculate_flame_rings(
    walkable: np.ndarray,
    origin: Tuple[int, int],
    max_distance: int,
    direction: Optional[Direction] = None,
    rng=random,
) -> List[np.ndarray]:
    """Calculate the rings of a flame, in burning order.

    Every second tile that the flame cannot fill, compared to an open area,
    lets it fill one more tile further away.

    Args:
        walkable: Boolean array where True = not solid
        origin: (x, y) of the bomb or the shooter
        max_distance: Reach in an open area
        direction: None spreads from the origin to all directions. Otherwise
            the flame starts one tile ahead of the origin and keeps to a
            90-degree cone up to max_distance, or until it is stuck. After
            that its front spreads freely and can turn corners. It cannot step
            straight back into the origin, but can loop around to it.
        rng: Random source for picking the tiles of the last, partial ring
    """
    height, width = walkable.shape
    x0, y0 = origin
    if direction is not None:
        dx, dy = DIRECTION_VECTORS[direction]
        x0, y0 = x0 + dx, y0 + dy
    if not (0 <= x0 < width and 0 <= y0 < height) or not walkable[y0, x0]:
        return []

    ys, xs = np.ogrid[:height, :width]
    cone = cone_contains(direction, xs - x0, ys - y0)
    filled = int(np.count_nonzero(flood_fill(walkable & cone, (y0, x0), max_distance)))
    budget = filled + (open_area_size(max_distance, direction) - filled) // 2

    rings: List[np.ndarray] = []
    ring = [(x0, y0)]
    seen = {(x0, y0)}
    cone_active = direction is not None

    while ring and budget > 0:
        if len(ring) > budget:
            ring = rng.sample(ring, budget)
        budget -= len(ring)
        mask = np.zeros(walkable.shape, dtype=bool)
        for x, y in ring:
            mask[y, x] = True
        rings.append(mask)

        next_ring = []
        outside_cone = []
        for x, y in ring:
            for nx, ny in ((x, y - 1), (x, y + 1), (x - 1, y), (x + 1, y)):
                if not (0 <= nx < width and 0 <= ny < height):
                    continue
                if not walkable[ny, nx] or (nx, ny) in seen:
                    continue
                if (x, y) == (x0, y0) and (nx, ny) == origin:
                    continue
                if cone_active and not cone[ny, nx]:
                    outside_cone.append((nx, ny))
                else:
                    seen.add((nx, ny))
                    next_ring.append((nx, ny))
        # The cone ends at max_distance, or earlier if it leaves nothing to fill
        if cone_active and (len(rings) > max_distance or not next_ring):
            cone_active = False
            next_ring.extend(dict.fromkeys(outside_cone))
            seen.update(outside_cone)
        ring = next_ring

    return rings
