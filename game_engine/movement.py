"""Actor movement, following the Lanibombers movement specification.

Rule IDs in comments (GEN, EVT, FTC, CMD, DIG, PSH, TCE, TEL, BMB, GRN) refer to
the spec. Main points:

- Each actor has at most one movement event in the queue (EVT-1). It is kept
  in ``_events`` and replaced through ``_set_event``.
- A movement event knows its kind and its exact start and end points, so
  nothing is inferred from positions with tolerances.
- Commands reach this module as queue events (see ``GameEngine.process_inputs``),
  so every event due earlier has already run (EVT-3).
- The current tile is explicit state. Only a boundary event or a teleport
  changes it (GEN-7).
"""

from __future__ import annotations

import random
from enum import Enum, auto
from typing import TYPE_CHECKING, Dict, List, Optional, Set, Tuple
from uuid import UUID

from common.player_constants import DIG_INTERVAL
from game_engine.agent_state import Action
from game_engine.entities.bomb import Bomb, BombType
from game_engine.entities.dynamic_entity import (
    Direction,
    DynamicEntity,
    EntityState,
    EntityType,
)
from game_engine.entities.player import Player
from game_engine.entities.tile import Tile
from game_engine.entities.tool import Tool
from game_engine.entities.treasure import Treasure
from game_engine.events.event import MoveEvent
from game_engine.render_state import SoundType

if TYPE_CHECKING:
    from game_engine.game_engine import GameEngine
    from game_engine.input_queue import InputCommand

Tile2 = Tuple[int, int]

MOVEMENT_EVENT_TYPES = ("boundary", "center", "dig", "push")

DIRECTION_VECTORS: Dict[Direction, Tile2] = {
    Direction.UP: (0, -1),
    Direction.DOWN: (0, 1),
    Direction.LEFT: (-1, 0),
    Direction.RIGHT: (1, 0),
}


class TileClass(Enum):
    WALKABLE = auto()
    DIGGABLE = auto()
    PUSHABLE = auto()
    SWITCH = auto()
    BLOCKED = auto()


def _is_horizontal(direction: Direction) -> bool:
    return direction in (Direction.LEFT, Direction.RIGHT)


class MovementSystem:
    def __init__(self, engine: GameEngine) -> None:
        self.engine = engine
        self.rng = random.Random()
        self._tiles: Dict[UUID, Tile2] = {}
        # Time the actor entered its current tile at a boundary event.
        # None: it arrived by teleport or spawned there (TCE-2).
        self._entered_at: Dict[UUID, Optional[float]] = {}
        self._events: Dict[UUID, MoveEvent] = {}
        # Teleports created during the round (TELEPORT bomb). Map teleports
        # are older than any entry.
        self._teleport_created_at: Dict[Tile2, float] = {}
        # Grenades that have not teleported yet. They only fly away from their
        # thrower, so they never hit the thrower.
        self._outbound_grenades: Set[UUID] = set()

    # ------------------------------------------------------------------ data

    def current_tile(self, actor: DynamicEntity) -> Tile2:
        tile = self._tiles.get(actor.id)
        if tile is None:
            tile = (int(actor.x // 1), int(actor.y // 1))
            self._tiles[actor.id] = tile
            self._entered_at.setdefault(actor.id, None)
        return tile

    def front_tile(self, actor: DynamicEntity) -> Tile2:
        tx, ty = self.current_tile(actor)
        dx, dy = DIRECTION_VECTORS[actor.direction]
        return tx + dx, ty + dy

    def forget(self, actor: DynamicEntity) -> None:
        """Remove a dead or removed actor's movement event and data."""
        self._set_event(actor, None)
        self._tiles.pop(actor.id, None)
        self._entered_at.pop(actor.id, None)
        self._outbound_grenades.discard(actor.id)

    def on_teleport_created(self, x: int, y: int, now: float) -> None:
        self._teleport_created_at[(x, y)] = now

    def classify(self, x: int, y: int) -> TileClass:
        """Tile class for the front tile check (tile class table)."""
        tile = self.engine.get_tile(x, y)
        if tile is None:
            return TileClass.BLOCKED  # map edge
        if self._blocking_bomb_at(x, y) is not None:
            return TileClass.PUSHABLE
        if tile.is_boulder():
            return TileClass.PUSHABLE
        if tile.is_switch():
            return TileClass.SWITCH
        if not tile.solid:
            return TileClass.WALKABLE
        if tile.diggable:
            return TileClass.DIGGABLE
        return TileClass.BLOCKED

    def is_occupied(self, x: int, y: int, grenade: Optional[DynamicEntity] = None) -> bool:
        """OCCUPIED TILE: the current tile of a living actor that is not a grenade.

        If a grenade is given, actors it cannot hit don't count.
        """
        for actor in self._actors():
            if actor.entity_type == EntityType.GRENADE or not actor.is_alive():
                continue
            if grenade is not None and not self._can_hit(grenade, actor):
                continue
            if self.current_tile(actor) == (x, y):
                return True
        return False

    # -------------------------------------------------------------- commands

    def handle_command(self, cmd: InputCommand, now: float) -> None:
        actor = cmd.entity
        if not actor.is_alive() or actor.entity_type == EntityType.GRENADE:
            return  # GRN-1
        stop = cmd.action == Action.STOP
        new_direction = cmd.direction
        if not stop and new_direction is None:
            return
        # CMD-1
        if (
            not stop
            and new_direction == actor.direction
            and actor.state != EntityState.IDLE
        ):
            return
        self._end_movement_event(actor, now)  # CMD-2
        if stop:  # CMD-3
            actor.state = EntityState.IDLE
            return
        # CMD-4
        assert new_direction is not None
        if _is_horizontal(new_direction) != _is_horizontal(actor.direction):
            if not self._position_set(actor, now):
                return
        actor.direction = new_direction
        if self._at_center(actor):
            self._front_tile_check(actor, now)
        else:
            actor.state = EntityState.WALK
            self._schedule_move(actor, now)

    def _end_movement_event(self, actor: DynamicEntity, now: float) -> None:
        """CMD-2: end the movement event at the command time."""
        event = self._events.get(actor.id)
        if event is None:
            return
        self._set_event(actor, None)
        if event.event_type in ("boundary", "center"):
            actor.x, actor.y = self._position_on(event, now)
        elif event.event_type == "dig":
            fx, fy = self.front_tile(actor)
            if self.classify(fx, fy) == TileClass.DIGGABLE:
                done = (now - event.created_at) / (event.trigger_at - event.created_at)
                self.engine.tiles[fy][fx].take_damage(self._dig_power(actor) * done)
        # "push": the push time is lost and the actor stays at the center.

    # ---------------------------------------------------------------- events

    def resolve(self, actor: DynamicEntity, event: MoveEvent, now: float) -> None:
        if self._events.get(actor.id) is event:
            del self._events[actor.id]
        if not actor.is_alive():
            return
        if event.event_type == "boundary":
            actor.x, actor.y = event.end
            self._boundary_event(actor, now)
        elif event.event_type == "center":
            actor.x, actor.y = event.end
            self._center_event(actor, now)
        elif event.event_type == "dig":
            self._dig_event(actor, now)
        elif event.event_type == "push":
            self._push_event(actor, event, now)
        if actor in self._actors() and actor.is_alive():
            self.engine.enter_flames(actor, now)
        if actor.is_alive() and actor.entity_type != EntityType.GRENADE:
            self.engine.fight(actor)

    def _boundary_event(self, actor: DynamicEntity, now: float) -> None:
        """EVT-4."""
        nx, ny = self.front_tile(actor)
        if self.classify(nx, ny) != TileClass.WALKABLE:
            if self._position_set(actor, now):
                self._front_tile_check(actor, now)
            return
        if actor.entity_type == EntityType.GRENADE and self.is_occupied(nx, ny, actor):
            self._explode_grenade(actor, nx, ny, now)
            return
        self._tiles[actor.id] = (nx, ny)
        self._entered_at[actor.id] = now
        actor.state = EntityState.WALK
        self._schedule_move(actor, now)
        self._meet_grenades(actor, now)

    def _center_event(self, actor: DynamicEntity, now: float) -> None:
        """EVT-5."""
        result = self._center_effects(actor, now, allow_teleport=True)
        if result == "continue":
            self._front_tile_check(actor, now)

    def _dig_event(self, actor: DynamicEntity, now: float) -> None:
        """EVT-6, DIG-1, DIG-2."""
        fx, fy = self.front_tile(actor)
        if self.classify(fx, fy) != TileClass.DIGGABLE:
            self._front_tile_check(actor, now)
            return
        tile = self.engine.tiles[fy][fx]
        tile.take_damage(self._dig_power(actor))
        if isinstance(actor, Player):
            self.engine.queue_sound(SoundType.DIG)
        if tile.health <= 0:
            actor.state = EntityState.WALK
            self._schedule_move(actor, now)
        else:
            self._schedule_dig(actor, now)

    def _push_event(self, actor: DynamicEntity, event: MoveEvent, now: float) -> None:
        """EVT-6, PSH-1 to PSH-4."""
        fx, fy = self.front_tile(actor)
        if self.classify(fx, fy) != TileClass.PUSHABLE:
            self._front_tile_check(actor, now)
            return
        dx, dy = DIRECTION_VECTORS[actor.direction]
        gx, gy = fx + dx, fy + dy
        if self.classify(gx, gy) != TileClass.WALKABLE or self.is_occupied(gx, gy):
            self._stop(actor)  # PSH-3
            return
        destination: Optional[Tile2] = (gx, gy)
        target_tile = self.engine.get_tile(gx, gy)
        if target_tile is not None and target_tile.is_teleport():
            destination = self.object_teleport_destination(
                (gx, gy), first_direction=actor.direction, pushed=True
            )
            if destination is None:
                self._stop(actor)  # TEL-3
                return
        self._move_object((fx, fy), destination, now)
        # PSH-2: the actor moves to the tile boundary; this is a boundary event.
        actor.x, actor.y = event.end
        self._boundary_event(actor, now)

    # ----------------------------------------------------- front tile check

    def _front_tile_check(self, actor: DynamicEntity, now: float) -> None:
        """FTC-1 (GRN-2 for grenades)."""
        fx, fy = self.front_tile(actor)
        tile_class = self.classify(fx, fy)
        if actor.entity_type == EntityType.GRENADE and tile_class != TileClass.WALKABLE:
            tx, ty = self.current_tile(actor)
            self._explode_grenade(actor, tx, ty, now)
            return
        if tile_class == TileClass.WALKABLE:
            actor.state = EntityState.WALK
            self._schedule_move(actor, now)
        elif tile_class == TileClass.DIGGABLE:
            actor.state = EntityState.DIG
            self._schedule_dig(actor, now)
        elif tile_class == TileClass.PUSHABLE:
            actor.state = EntityState.PUSH
            self._schedule_push(actor, now)
        elif tile_class == TileClass.SWITCH:
            self.engine.use_switch()
            self._stop(actor)
        else:
            self._stop(actor)

    def _stop(self, actor: DynamicEntity) -> None:
        actor.state = EntityState.IDLE
        self._set_event(actor, None)

    # ------------------------------------------------ tile center effects

    def _position_set(self, actor: DynamicEntity, now: float) -> bool:
        """Move the actor to the center of its current tile.

        TCE-1: effects apply only if the actor moved, and never a teleport.
        Returns False if the actor is gone after the effects (grenade exploded).
        """
        tx, ty = self.current_tile(actor)
        center = (tx + 0.5, ty + 0.5)
        if (actor.x, actor.y) == center:
            return True
        actor.x, actor.y = center
        return self._center_effects(actor, now, allow_teleport=False) != "gone"

    def _center_effects(self, actor: DynamicEntity, now: float, allow_teleport: bool) -> str:
        """TCE-1, TCE-2. Returns "continue", "teleported" or "gone"."""
        entered_at = self._entered_at.get(actor.id)
        if entered_at is None:
            return "continue"  # arrived by teleport or spawned here (TCE-2)
        tx, ty = self.current_tile(actor)
        is_grenade = actor.entity_type == EntityType.GRENADE

        pickup = self.engine.pickups[ty][tx]
        if pickup is not None:
            if is_grenade:  # GRN-4
                self._explode_grenade(actor, tx, ty, now)
                return "gone"
            if self._collect(actor, pickup):
                self.engine.pickups[ty][tx] = None

        if not is_grenade:  # GRN-4: landmines don't explode for grenades
            for bomb in self.engine.bombs:
                if (
                    bomb.bomb_type == BombType.LANDMINE
                    and (bomb.x, bomb.y) == (tx, ty)
                    and bomb.placed_at <= entered_at
                ):
                    self.engine.event_resolver.reschedule_events_by_target(
                        bomb, "explode", 0.0, now
                    )

        tile = self.engine.tiles[ty][tx]
        if (
            allow_teleport
            and tile.is_teleport()
            and self._teleport_created_at.get((tx, ty), float("-inf")) <= entered_at
        ):
            if self._teleport(actor, now):
                return "gone" if actor not in self._actors() else "teleported"
        return "continue"

    def _collect(self, actor: DynamicEntity, pickup) -> bool:
        if not isinstance(actor, Player):
            return True  # monsters take the pickup without using it
        if isinstance(pickup, Tool):
            return actor.pickup_tool(pickup)
        elif isinstance(pickup, Treasure):
            if not actor.pickup_treasure(pickup):
                return False
            self.engine.queue_sound(SoundType.TREASURE)
        return True

    def _teleport(self, actor: DynamicEntity, now: float) -> bool:
        """TEL-1."""
        here = self.current_tile(actor)
        others = [t for t in self.engine.teleports if t != here]
        if not others:
            return False
        dx, dy = self.rng.choice(others)
        actor.x, actor.y = dx + 0.5, dy + 0.5
        self._tiles[actor.id] = (dx, dy)
        self._entered_at[actor.id] = None
        if actor.entity_type == EntityType.GRENADE:
            self._outbound_grenades.discard(actor.id)
            if self.is_occupied(dx, dy, actor):
                self._explode_grenade(actor, dx, dy, now)
                return True
        self._front_tile_check(actor, now)
        self._meet_grenades(actor, now)
        return True

    # ------------------------------------------------------- objects

    def object_teleport_destination(
        self, teleport: Tile2, first_direction: Optional[Direction], pushed: bool
    ) -> Optional[Tile2]:
        """TEL-3: random free tile next to any other teleport, or None.

        Tiles on the first_direction side of a teleport are preferred: the
        others are used only if no teleport has a free tile on that side.
        """
        others = [t for t in self.engine.teleports if t != teleport]
        rest = [d for d in DIRECTION_VECTORS if d != first_direction]
        for directions in ([first_direction] if first_direction is not None else [], rest):
            free = [
                (tx + dx, ty + dy)
                for tx, ty in others
                for dx, dy in (DIRECTION_VECTORS[d] for d in directions)
                if self._is_free_exit(tx + dx, ty + dy, pushed)
            ]
            if free:
                return self.rng.choice(free)
        return None

    def _is_free_exit(self, x: int, y: int, pushed: bool) -> bool:
        tile = self.engine.get_tile(x, y)
        if tile is None or tile.is_teleport():
            return False  # TEL-2: teleport tiles stay free
        if self.classify(x, y) != TileClass.WALKABLE:
            return False
        return not (pushed and self.is_occupied(x, y))

    def _move_object(self, source: Tile2, destination: Tile2, now: float) -> None:
        """Move the pushed object (bomb or boulder) and apply PSH-4."""
        sx, sy = source
        x, y = destination
        bomb = self._blocking_bomb_at(sx, sy)
        if bomb is not None:
            bomb.x, bomb.y = x, y
        else:
            self.engine.tiles[y][x] = self.engine.tiles[sy][sx]
            self.engine.tiles[sy][sx] = Tile.create_empty()
        self.engine.pickups[y][x] = None
        for other in self.engine.bombs:
            if other.bomb_type == BombType.LANDMINE and (other.x, other.y) == (x, y):
                self.engine.event_resolver.reschedule_events_by_target(
                    other, "explode", 0.0, now
                )

    def _blocking_bomb_at(self, x: int, y: int) -> Optional[Bomb]:
        for bomb in self.engine.bombs:
            if (bomb.x, bomb.y) == (x, y) and bomb.bomb_type != BombType.LANDMINE:
                return bomb
        return None

    # ------------------------------------------------------- grenades

    def start_grenade(self, grenade: DynamicEntity, now: float) -> None:
        """A thrown grenade starts at the center of its tile (GRN-1)."""
        self.current_tile(grenade)
        self._outbound_grenades.add(grenade.id)
        self._front_tile_check(grenade, now)

    def _can_hit(self, grenade: DynamicEntity, actor: DynamicEntity) -> bool:
        is_thrower = actor.id == getattr(grenade, "owner_id", None)
        return not (is_thrower and grenade.id in self._outbound_grenades)

    def _meet_grenades(self, actor: DynamicEntity, now: float) -> None:
        """An actor that entered a tile sets off the grenades in it.

        Otherwise an actor and a grenade moving towards each other could swap
        tiles without ever being in the same one at a grenade event.
        """
        if actor.entity_type == EntityType.GRENADE:
            return
        x, y = self.current_tile(actor)
        for grenade in list(self.engine.monsters):
            if (
                grenade.entity_type == EntityType.GRENADE
                and grenade.is_alive()
                and self.current_tile(grenade) == (x, y)
                and self._can_hit(grenade, actor)
            ):
                self._explode_grenade(grenade, x, y, now)

    def _explode_grenade(self, grenade: DynamicEntity, x: int, y: int, now: float) -> None:
        self.forget(grenade)
        self.engine._explode_grenade(grenade, x, y, now=now)

    # ------------------------------------------------------- scheduling

    def _set_event(self, actor: DynamicEntity, event: Optional[MoveEvent]) -> None:
        """EVT-1: the new movement event replaces the one in the queue."""
        old = self._events.pop(actor.id, None)
        if old is not None:
            self.engine.event_resolver.cancel_event(old.id)
        if event is not None:
            self._events[actor.id] = event
            self.engine.event_resolver.schedule_event(event)

    def _new_event(
        self, actor: DynamicEntity, kind: str, now: float, duration: float,
        end: Tuple[float, float],
    ) -> None:
        self._set_event(
            actor,
            MoveEvent(
                trigger_at=now + duration,
                target=actor,
                event_type=kind,
                created_at=now,
                created_by=actor.id,
                direction=actor.direction,
                start=(actor.x, actor.y),
                end=end,
            ),
        )

    def _schedule_move(self, actor: DynamicEntity, now: float) -> None:
        """EVT-2, MOVING: next tile center ahead, or else the tile boundary."""
        tx, ty = self.current_tile(actor)
        dx, dy = DIRECTION_VECTORS[actor.direction]
        position, tile_index, sign = (actor.x, tx, dx) if dx else (actor.y, ty, dy)
        center = tile_index + 0.5
        to_center = (center - position) * sign
        if to_center > 0:
            kind, point, distance = "center", center, to_center
        else:
            edge = tile_index + 1 if sign > 0 else tile_index
            kind, point, distance = "boundary", float(edge), (edge - position) * sign
        end = (point, actor.y) if dx else (actor.x, point)
        self._new_event(actor, kind, now, distance / actor.speed, end)

    def _schedule_dig(self, actor: DynamicEntity, now: float) -> None:
        self._new_event(actor, "dig", now, DIG_INTERVAL, (actor.x, actor.y))

    def _schedule_push(self, actor: DynamicEntity, now: float) -> None:
        """EVT-2, PUSHING: half a tile at (speed x push power)."""
        dx, dy = DIRECTION_VECTORS[actor.direction]
        end = (actor.x + 0.5 * dx, actor.y + 0.5 * dy)
        self._new_event(actor, "push", now, 0.5 / (actor.speed * actor.push_power()), end)

    # ------------------------------------------------------- helpers

    def _actors(self) -> List[DynamicEntity]:
        return [*self.engine.players, *self.engine.monsters]

    def _at_center(self, actor: DynamicEntity) -> bool:
        tx, ty = self.current_tile(actor)
        return (actor.x, actor.y) == (tx + 0.5, ty + 0.5)

    @staticmethod
    def _dig_power(actor: DynamicEntity) -> float:
        return actor.get_dig_power() if isinstance(actor, Player) else 1

    @staticmethod
    def _position_on(event: MoveEvent, now: float) -> Tuple[float, float]:
        duration = event.trigger_at - event.created_at
        progress = 1.0 if duration <= 0 else min(max((now - event.created_at) / duration, 0.0), 1.0)
        (sx, sy), (ex, ey) = event.start, event.end
        return sx + (ex - sx) * progress, sy + (ey - sy) * progress

    def render_motion(
        self, actor: DynamicEntity, now: float
    ) -> Optional[Tuple[float, float, float]]:
        """Position and speed to show between events, or None if not moving."""
        event = self._events.get(actor.id)
        if event is None or event.event_type == "dig":
            return None
        x, y = self._position_on(event, now)
        duration = event.trigger_at - event.created_at
        (sx, sy), (ex, ey) = event.start, event.end
        distance = abs(ex - sx) + abs(ey - sy)
        speed = distance / duration if duration > 0 else 0.0
        return x, y, speed
