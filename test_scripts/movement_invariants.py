"""Invariant checker for the movement spec (test plan: Invariant checker).

State invariants look at one snapshot. Transition invariants compare the
snapshots before and after one step (a command, a movement event, or any other
event). Each check returns a list of violation strings, prefixed by the
invariant ID; an empty list means the step is fine.

INV-10 is checked for turns only: from outside the engine, a position set is
only visible when the input that causes it is known.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from game_engine.agent_state import Action
from game_engine.entities.bomb import BombType
from game_engine.entities.dynamic_entity import (
    Direction,
    DynamicEntity,
    EntityState,
    EntityType,
)
from game_engine.entities.player import Player
from game_engine.entities.tile import TileType
from game_engine.movement import MOVEMENT_EVENT_TYPES, TileClass

Vec = Tuple[int, int]
VEC = {Direction.UP: (0, -1), Direction.DOWN: (0, 1),
       Direction.LEFT: (-1, 0), Direction.RIGHT: (1, 0)}
STATE_EVENTS = {
    EntityState.IDLE: (),
    EntityState.WALK: ("boundary", "center"),
    EntityState.DIG: ("dig",),
    EntityState.PUSH: ("push",),
}
EPS = 1e-9

# Spec rules each invariant checks (test plan: Invariant checker table).
INVARIANT_RULES = {
    "INV-1": (), "INV-2": ("GEN-6",), "INV-3": ("GEN-6", "GEN-8"), "INV-4": ("GEN-7",),
    "INV-5": ("EVT-1", "EVT-2"), "INV-6": ("GEN-2",), "INV-7": ("GEN-3",),
    "INV-8": ("TEL-2",), "INV-9": ("GEN-3", "EVT-4", "TEL-1"), "INV-10": ("GEN-7", "TCE-1"),
    "INV-11": ("GEN-8", "FTC-1"), "INV-12": ("EVT-2",), "INV-13": ("CMD-1",),
    "INV-14": ("PSH-2", "TEL-3", "GRN-3"), "INV-15": ("DIG-1", "DIG-2", "CMD-2"),
    "INV-16": ("TEL-1",), "INV-17": ("TEL-3",), "INV-18": ("TCE-2",), "INV-19": ("FTC-2",),
    "INV-20": ("GRN-2", "GRN-4"),
}


@dataclass(frozen=True)
class ActorSnap:
    present: bool
    state: EntityState
    facing: Direction
    x: float
    y: float
    tile: Vec
    front: Vec
    entered_at: Optional[float]
    event_id: object
    event_kind: Optional[str]
    event_trigger: Optional[float]
    inventory: Optional[tuple]


@dataclass(frozen=True)
class WorldSnap:
    tile_types: Dict[Vec, TileType]
    tile_health: Dict[Vec, float]
    bombs: Dict[object, Tuple[int, int, BombType, float]]
    explode_targets: frozenset


@dataclass
class Step:
    """What happened in one step, as the driver knows it."""
    kind: str                       # "command", "event", "place", "other"
    time: float
    action: Optional[Action] = None
    direction: Optional[Direction] = None
    event_kind: Optional[str] = None


def _live_events(engine):
    q = engine.event_resolver.queue
    return [ev for ev in q._events if ev.id in q._event_map]


def snap_actor(engine, actor: DynamicEntity) -> ActorSnap:
    ms = engine.movement
    tile = ms.current_tile(actor)
    dx, dy = VEC[actor.direction]
    event = ms._events.get(actor.id)
    present = actor in engine.players or actor in engine.monsters
    return ActorSnap(
        present=present, state=actor.state, facing=actor.direction,
        x=actor.x, y=actor.y, tile=tile, front=(tile[0] + dx, tile[1] + dy),
        entered_at=ms._entered_at.get(actor.id),
        event_id=None if event is None else event.id,
        event_kind=None if event is None else event.event_type,
        event_trigger=None if event is None else event.trigger_at,
        inventory=tuple(actor.inventory) if isinstance(actor, Player) else None,
    )


def snap_world(engine) -> WorldSnap:
    types, health = {}, {}
    for y in range(engine.height):
        for x in range(engine.width):
            types[(x, y)] = engine.tiles[y][x].tile_type
            health[(x, y)] = engine.tiles[y][x].health
    bombs = {b.id: (b.x, b.y, b.bomb_type, b.placed_at) for b in engine.bombs}
    explode = frozenset(ev.target.id for ev in _live_events(engine)
                        if ev.event_type == "explode")
    return WorldSnap(types, health, bombs, explode)


def _actors(engine) -> List[DynamicEntity]:
    return [*engine.players, *engine.monsters]


def _occupied(engine, xy: Vec, ignore: Optional[DynamicEntity] = None) -> bool:
    """OCCUPIED TILE; grenades do not occupy a tile (GRN-3)."""
    for a in _actors(engine):
        if a is ignore or not a.is_alive() or a.entity_type == EntityType.GRENADE:
            continue
        if engine.movement.current_tile(a) == xy:
            return True
    return False


# ------------------------------------------------------------- state checks

def state_violations(engine, actor: DynamicEntity,
                     block_times: Optional[Dict[Vec, float]] = None) -> List[str]:
    out: List[str] = []
    if not (actor in engine.players or actor in engine.monsters):
        return out  # a grenade that exploded
    s = snap_actor(engine, actor)
    if s.state not in (*STATE_EVENTS, EntityState.DEAD):
        out.append(f"INV-1 invalid state {s.state!r}")
        return out
    if s.state == EntityState.DEAD:
        return out
    tx, ty = s.tile
    cx, cy = tx + 0.5, ty + 0.5
    horizontal = s.facing in (Direction.LEFT, Direction.RIGHT)
    if s.state in (EntityState.IDLE, EntityState.WALK):
        cross = s.y - cy if horizontal else s.x - cx
        if abs(cross) > EPS:
            out.append(f"INV-2 off the center line across the facing axis by {cross}")
    else:
        if abs(s.x - cx) > EPS or abs(s.y - cy) > EPS:
            out.append(f"INV-3 {s.state.name} away from the tile center ({s.x}, {s.y})")
    if not (tx - EPS <= s.x <= tx + 1 + EPS and ty - EPS <= s.y <= ty + 1 + EPS):
        out.append(f"INV-4 position ({s.x}, {s.y}) outside current tile {s.tile}")

    queued = [ev for ev in _live_events(engine)
              if ev.target is actor and ev.event_type in MOVEMENT_EVENT_TYPES]
    if len(queued) > 1:
        out.append(f"INV-5 {len(queued)} movement events queued")
    if queued and queued[0].id != s.event_id or (not queued and s.event_id is not None):
        out.append("INV-5 queued event and the actor's movement event differ")
    kinds = STATE_EVENTS[s.state]
    if (s.event_kind is None) != (not kinds) or (s.event_kind and s.event_kind not in kinds):
        out.append(f"INV-5 {s.state.name} with event {s.event_kind}")
    event = engine.movement._events.get(actor.id)
    if event is not None and event.direction != s.facing:
        out.append(f"INV-6 event direction {event.direction!r} != facing {s.facing!r}")

    if engine.movement.classify(tx, ty) != TileClass.WALKABLE and s.entered_at is not None:
        became_blocked = max(
            [b.placed_at for b in engine.bombs
             if (b.x, b.y) == s.tile and b.bomb_type != BombType.LANDMINE]
            + [(block_times or {}).get(s.tile, float("-inf"))]
        )
        # Equal times are fine: the entry's boundary check found the tile
        # walkable, so the block came after it in queue order.
        if became_blocked < s.entered_at:
            out.append(f"INV-7 current tile {s.tile} blocked before the actor entered it")

    if actor.entity_type == EntityType.GRENADE and s.state != EntityState.WALK:
        out.append(f"INV-20 grenade in state {s.state.name}")
    return out


def world_violations(engine) -> List[str]:
    out = []
    for x, y in engine.teleports:
        if engine.movement.classify(x, y) != TileClass.WALKABLE:
            out.append(f"INV-8 teleport {(x, y)} is blocked")
        if engine.pickups[y][x] is not None:
            out.append(f"INV-8 teleport {(x, y)} holds a pickup")
        if any((b.x, b.y) == (x, y) for b in engine.bombs if b.bomb_type == BombType.LANDMINE):
            out.append(f"INV-8 teleport {(x, y)} holds a landmine")
    return out


# --------------------------------------------------------- transition checks

def transition_violations(engine, actor: DynamicEntity, before: ActorSnap, after: ActorSnap,
                          step: Step, world_before: WorldSnap) -> List[str]:
    out: List[str] = []
    if not after.present or after.state == EntityState.DEAD or before.state == EntityState.DEAD:
        return out
    moved_tile = after.tile != before.tile
    teleported = moved_tile and after.tile != before.front

    # INV-9
    if moved_tile:
        by_boundary = (step.kind == "event" and step.event_kind in ("boundary", "push")
                       and after.tile == before.front
                       and engine.movement.classify(*after.tile) == TileClass.WALKABLE)
        by_teleport = (step.kind == "event" and step.event_kind == "center"
                       and after.tile in engine.teleports and after.entered_at is None
                       and (after.x, after.y) == (after.tile[0] + 0.5, after.tile[1] + 0.5))
        if not (by_boundary or by_teleport):
            out.append(f"INV-9 current tile changed {before.tile} -> {after.tile} by {step.kind}"
                       f"/{step.event_kind}")
    # INV-10
    if step.kind == "command" and step.direction is not None and _is_turn(before.facing, step.direction):
        if moved_tile or after.entered_at != before.entered_at:
            out.append("INV-10 a turn changed the current tile or teleported")
        if (after.x, after.y) != (before.x, before.y):
            cx, cy = before.tile[0] + 0.5, before.tile[1] + 0.5
            if (after.x, after.y) != (cx, cy):
                out.append("INV-10 a turn moved the actor somewhere other than the tile center")
    # INV-11
    for state, needed in ((EntityState.DIG, TileClass.DIGGABLE), (EntityState.PUSH, TileClass.PUSHABLE)):
        if after.state == state and (before.state != state or after.event_id != before.event_id
                                     and step.kind == "command"):
            if engine.movement.classify(*after.front) != needed:
                out.append(f"INV-11 entered {state.name} with front tile not {needed.name}")
    # INV-12
    if after.state == EntityState.WALK and after.event_id != before.event_id:
        event = engine.movement._events.get(actor.id)
        if event is not None:
            expected = _next_point(after, actor.speed, step.time)
            if expected is not None:
                kind, end, trigger = expected
                if (event.event_type, ) != (kind,) or _far(event.end, end) or abs(event.trigger_at - trigger) > 1e-7:
                    out.append(f"INV-12 move event {event.event_type} {event.end} @{event.trigger_at}"
                               f" != {kind} {end} @{trigger}")
    # INV-13
    if (step.kind == "command" and step.direction == before.facing
            and before.state != EntityState.IDLE
            and (after.event_id != before.event_id or after.event_trigger != before.event_trigger)):
        out.append("INV-13 a repeated command changed the queued event")
    # INV-14
    world_after = snap_world(engine)
    for bid, (x, y, _t, _p) in world_after.bombs.items():
        if bid in world_before.bombs and world_before.bombs[bid][:2] != (x, y):
            if _occupied(engine, (x, y)):
                out.append(f"INV-14 pushed bomb landed in occupied tile {(x, y)}")
    for xy, t in world_after.tile_types.items():
        if t == TileType.BOULDER and world_before.tile_types[xy] != TileType.BOULDER:
            if _occupied(engine, xy):
                out.append(f"INV-14 pushed boulder landed in occupied tile {xy}")
    # INV-15
    if step.kind == "event" and step.event_kind == "dig":
        f = before.front
        if world_before.tile_types.get(f) is not None:
            h0 = world_before.tile_health[f]
            h1 = world_after.tile_health[f]
            power = actor.get_dig_power() if isinstance(actor, Player) else 1
            dug = world_before.tile_types[f] != world_after.tile_types[f] or h1 != h0
            if dug:
                removed = world_after.tile_types[f] == TileType.EMPTY
                if removed != (h0 - power <= 0) or (not removed and abs((h0 - h1) - power) > EPS):
                    out.append(f"INV-15 dig took {h0} -> {h1} (removed={removed}) with power {power}")
    # INV-16
    if teleported and after.facing != before.facing:
        out.append("INV-16 a teleport changed the facing")
    # INV-17
    if step.kind == "place" and not any(bid not in world_before.bombs for bid in world_after.bombs):
        if _bomb_count(after.inventory) < _bomb_count(before.inventory):
            out.append("INV-17 a cancelled or refused placement used up a bomb")
    # INV-18: only the actor's own command or movement event applies tile
    # center effects; a chain reaction from an explosion is not one.
    for ev in (_live_events(engine) if step.kind in ("command", "event") else ()):
        if ev.event_type != "explode" or ev.target.id in world_before.explode_targets:
            continue
        mine = ev.target
        if mine.bomb_type == BombType.LANDMINE and (mine.x, mine.y) == before.tile:
            if before.entered_at is None or mine.placed_at > before.entered_at:
                out.append(f"INV-18 landmine placed at {mine.placed_at} went off for an actor"
                           f" that entered at {before.entered_at}")
    # INV-19
    if before.state == EntityState.IDLE and after.state != EntityState.IDLE:
        if not (step.kind == "command" and step.direction is not None):
            out.append(f"INV-19 STOPPED actor started {after.state.name} without a move command")
    return out


def _bomb_count(inventory: Optional[tuple]) -> int:
    return sum(count for _, count in inventory or ())


def _is_turn(facing: Direction, new: Direction) -> bool:
    horizontal = (Direction.LEFT, Direction.RIGHT)
    return (facing in horizontal) != (new in horizontal)


def _far(a, b) -> bool:
    return abs(a[0] - b[0]) > EPS or abs(a[1] - b[1]) > EPS


def _next_point(s: ActorSnap, speed: float, now: float):
    """EVT-2 from a snapshot: (kind, end, trigger) for a MOVING actor."""
    if speed <= 0:
        return None
    tx, ty = s.tile
    dx, dy = VEC[s.facing]
    p, k, sign = (s.x, tx, dx) if dx else (s.y, ty, dy)
    to_center = (k + 0.5 - p) * sign
    if to_center > EPS:
        kind, point, dist = "center", k + 0.5, to_center
    else:
        edge = k + 1 if sign > 0 else k
        kind, point, dist = "boundary", float(edge), (edge - p) * sign
    end = (point, s.y) if dx else (s.x, point)
    return kind, end, now + dist / speed


def all_violations(engine, actor, before, after, step, world_before,
                   block_times=None) -> List[str]:
    return (state_violations(engine, actor, block_times) + world_violations(engine)
            + transition_violations(engine, actor, before, after, step, world_before))
