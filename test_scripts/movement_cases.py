"""Exhaustive single-step movement cases (test plan: Input space).

Each case is one actor in one state, with the tiles the movement code reads set
to one class each, and one input. ``build`` makes a real GameEngine world for
it; ``run_case`` performs the single step and returns the outcome in the same
label-based form that the reference model produces.

Labels name tiles by role: A (current tile), F (front tile), N (new front tile
after a reversal or turn), P (tile behind F), T2/D (teleport destination and
its front tile), T3 and T3x_* (other teleport for a pushed object and its
exits), T4 and T4x_* (other teleport for a placed bomb and its exits).
Every other tile is a don't-care tile and gets the case's fill class.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple
from uuid import uuid4

from common.player_constants import DIG_INTERVAL
from game_engine.agent_state import Action
from game_engine.clock import Clock
from game_engine.entities.bomb import Bomb, BombType
from game_engine.entities.dynamic_entity import (
    Direction,
    DynamicEntity,
    EntityState,
    EntityType,
)
from game_engine.entities.player import Player
from game_engine.entities.tile import Tile, TileType
from game_engine.entities.treasure import Treasure, TreasureType
from game_engine.events.event import MoveEvent, ResolveFlags
from game_engine.game_engine import GameEngine
from game_engine.input_queue import InputCommand

Vec = Tuple[int, int]

T0 = 10.0            # time of a command input
ENTERED_AT = 9.0     # entry time when the actor entered at a boundary event
SPEED = 1.0
DIG_POWER = {"player": 4, "monster": 1}
PUSH_POWER = 0.6     # DynamicEntity.push_power()

VEC: Dict[Direction, Vec] = {
    Direction.UP: (0, -1),
    Direction.DOWN: (0, 1),
    Direction.LEFT: (-1, 0),
    Direction.RIGHT: (1, 0),
}
REVERSE = {Direction.UP: Direction.DOWN, Direction.DOWN: Direction.UP,
           Direction.LEFT: Direction.RIGHT, Direction.RIGHT: Direction.LEFT}
TURN_LEFT = {Direction.UP: Direction.LEFT, Direction.LEFT: Direction.DOWN,
             Direction.DOWN: Direction.RIGHT, Direction.RIGHT: Direction.UP}
TURN_RIGHT = {v: k for k, v in TURN_LEFT.items()}
DIRECTION_ACTION = {Direction.UP: Action.UP, Direction.DOWN: Action.DOWN,
                    Direction.LEFT: Action.LEFT, Direction.RIGHT: Action.RIGHT}

ACTORS = ("player", "monster", "grenade")
POSITIONS = ("back_edge", "behind", "center", "ahead", "front_edge")
POS_U = {"back_edge": 0.0, "behind": 0.25, "center": 0.5, "ahead": 0.75, "front_edge": 1.0,
         "arriving": 0.5}
# MOVING only: at the tile center with the center event still pending (zero
# time left). This happens when a command at the center time is queued first.
MOVING_POSITIONS = POSITIONS + ("arriving",)
COMMANDS = ("stop", "same", "reverse", "left", "right")
NEIGHBOUR_CLASSES = ("empty", "occupied", "pickup", "landmine", "teleport", "diggable",
                     "boulder", "bomb", "switch", "hard", "edge")
CONTENTS = ("empty", "pickup", "landmine_old", "landmine_new", "tele_old", "tele_new",
            "bomb_under")
DIG_HEALTHS = ("above", "equal", "half")
PUSH_TARGETS = ("free", "occupied", "pickup", "landmine", "tele_exit_free", "tele_fallback",
                "tele_exit_occupied", "tele_no_exit", "tele_no_other", "diggable", "boulder", "bomb", "switch",
                "hard", "edge")
PLACE_EXITS = ("free", "fallback", "none", "no_other")
FILLS = ("hard", "empty")

STATE_TO_ENTITY = {"STOPPED": EntityState.IDLE, "MOVING": EntityState.WALK,
                   "DIGGING": EntityState.DIG, "PUSHING": EntityState.PUSH}
ENTITY_TO_STATE = {v: k for k, v in STATE_TO_ENTITY.items()}
ENTITY_TO_STATE[EntityState.DEAD] = "DEAD"


@dataclass(frozen=True)
class Case:
    actor: str
    facing: Direction
    state: str
    pos: str
    progress: Optional[float]
    input: str
    entered: bool
    content: str
    front: str
    new_front: str
    dig_health: Optional[str] = None
    push_target: Optional[str] = None
    tele_dest: Optional[str] = None
    place_exit: Optional[str] = None

    @property
    def new_facing(self) -> Direction:
        if self.input == "reverse":
            return REVERSE[self.facing]
        if self.input == "left":
            return TURN_LEFT[self.facing]
        if self.input == "right":
            return TURN_RIGHT[self.facing]
        return self.facing

    def line(self) -> str:
        """One-line fixture form."""
        return repr(self)


def actor_states(actor: str):
    if actor == "grenade":
        return [("MOVING", p, None) for p in MOVING_POSITIONS]
    states = [("STOPPED", p, None) for p in POSITIONS]
    states += [("MOVING", p, None) for p in MOVING_POSITIONS]
    states += [("DIGGING", "center", progress) for progress in (0.0, 0.5, 1.0)]
    states += [("PUSHING", "center", None)]
    return states


def inputs_for(state: str, progress: Optional[float]):
    if state == "DIGGING" and progress != 0.5:
        return COMMANDS  # dig progress only matters for commands
    extra = ("place",) if state == "STOPPED" else ("place", "fire")
    return COMMANDS + extra


def enumerate_cases() -> Iterator[Case]:
    """Every case of the input space table, in a fixed order."""
    for actor in ACTORS:
        for facing in Direction:
            for state, pos, progress in actor_states(actor):
                for inp in inputs_for(state, progress):
                    turns = inp in ("reverse", "left", "right")
                    for entered in (True, False):
                        for content in CONTENTS:
                            for front in NEIGHBOUR_CLASSES:
                                for new_front in (NEIGHBOUR_CLASSES if turns else (front,)):
                                    yield from _sub_cases(actor, facing, state, pos, progress,
                                                          inp, entered, content, front, new_front)


def _sub_cases(actor, facing, state, pos, progress, inp, entered, content, front, new_front):
    dig_healths = DIG_HEALTHS if state == "DIGGING" and front == "diggable" else (None,)
    push_targets = (PUSH_TARGETS if state == "PUSHING" and inp == "fire"
                    and front in ("boulder", "bomb") else (None,))
    teleport_fires = (inp == "fire" and state == "MOVING" and pos in ("back_edge", "behind", "arriving")
                      and content == "tele_old" and entered)
    dests = NEIGHBOUR_CLASSES + ("no_other",) if teleport_fires else (None,)
    on_teleport = content in ("tele_old", "tele_new")
    exits = PLACE_EXITS if inp == "place" and on_teleport else (None,)
    for dig_health in dig_healths:
        for push_target in push_targets:
            # With a teleport under the actor, "no other teleport" can't be built.
            if push_target == "tele_no_other" and on_teleport:
                continue
            for dest in dests:
                if dest == "no_other" and front == "teleport":
                    continue
                for place_exit in exits:
                    if place_exit == "no_other" and front == "teleport":
                        continue
                    yield Case(actor, facing, state, pos, progress, inp, entered, content,
                               front, new_front, dig_health, push_target, dest, place_exit)


# --------------------------------------------------------------------- building

class PreferRng:
    """Deterministic RNG: the preferred option if offered, else the first."""

    def __init__(self, preferred: List[Vec]):
        self.preferred = preferred

    def choice(self, options):
        for p in self.preferred:
            if p in options:
                return p
        return options[0]


@dataclass
class Built:
    case: Case
    fill: str
    engine: GameEngine
    actor: DynamicEntity
    labels: Dict[Vec, str] = field(default_factory=dict)


def _add(a: Vec, b: Vec, k: int = 1) -> Vec:
    return a[0] + k * b[0], a[1] + k * b[1]


def _neg(a: Vec) -> Vec:
    return -a[0], -a[1]


def _direction_of(offset: Vec) -> Tuple[Direction, int]:
    for d, (dx, dy) in VEC.items():
        for k in (1, 2, 3, 4, 5, 6, 7, 8):
            if (dx * k, dy * k) == offset:
                return d, k
    raise ValueError(f"edge offset {offset} is not on an axis")


def dig_health_value(case: Case) -> float:
    power = DIG_POWER.get(case.actor, 1)
    return {"above": 3 * power, "equal": power, "half": power / 2, None: 10}[case.dig_health]


def layout(case: Case) -> Tuple[Dict[str, Tuple[Vec, str]], Dict[Direction, int]]:
    """Tile specs as label -> (offset from A, class), and map extents from A."""
    fd = VEC[case.facing]
    perp = VEC[TURN_LEFT[case.facing]]
    back = _neg(fd)
    specs: Dict[str, Tuple[Vec, str]] = {"F": (fd, case.front)}
    if case.new_facing != case.facing:
        specs["N"] = (VEC[case.new_facing], case.new_front)
    ext = {d: 5 for d in Direction}

    pt = case.push_target
    if pt is not None:
        specs["P"] = (_add(fd, fd), "teleport" if pt.startswith("tele_") else
                      {"free": "empty"}.get(pt, pt))
        if pt.startswith("tele_") and pt != "tele_no_other":
            t3 = _add(_add(perp, perp, 3), back, 2)
            specs["T3"] = (t3, "teleport")
            exits = {"T3x_f": _add(t3, fd), "T3x_p": _add(t3, perp),
                     "T3x_q": _add(t3, _neg(perp)), "T3x_b": _add(t3, back)}
            if pt == "tele_exit_free":
                specs["T3x_f"] = (exits["T3x_f"], "empty")
            elif pt == "tele_exit_occupied":  # an actor stands on the only open exit
                for name, off in exits.items():
                    specs[name] = (off, "hard")
                specs["T3x_f"] = (exits["T3x_f"], "occupied")
            else:
                for name, off in exits.items():
                    specs[name] = (off, "hard")
                if pt == "tele_fallback":
                    specs["T3x_p"] = (exits["T3x_p"], "empty")

    if case.place_exit is not None and case.place_exit != "no_other":
        t4 = _add(_add(perp, perp, 3), back, 2)
        specs["T4"] = (t4, "teleport")
        for d in (Direction.UP, Direction.DOWN, Direction.LEFT, Direction.RIGHT):
            specs[f"T4x_{d.name}"] = (_add(t4, VEC[d]), "hard")
        if case.place_exit == "free":
            specs["T4x_UP"] = (_add(t4, VEC[Direction.UP]), "empty")
        elif case.place_exit == "fallback":
            specs["T4x_RIGHT"] = (_add(t4, VEC[Direction.RIGHT]), "empty")

    for label, (off, cls) in specs.items():
        if cls == "edge":
            d, k = _direction_of(off)
            ext[d] = min(ext[d], k - 1)

    dest = case.tele_dest
    if dest is not None and dest != "no_other":
        if dest == "edge":
            t2 = _add(_add(perp, perp, 3), fd, ext[case.facing])
        else:
            t2 = _add(_add(perp, perp, 3), back)
            specs["D"] = (_add(t2, fd), dest)
        specs["T2"] = (t2, "teleport")
    return specs, ext


def build(case: Case, fill: str) -> Built:
    specs, ext = layout(case)
    width = ext[Direction.LEFT] + ext[Direction.RIGHT] + 1
    height = ext[Direction.UP] + ext[Direction.DOWN] + 1
    ax, ay = ext[Direction.LEFT], ext[Direction.UP]
    engine = GameEngine(width=width, height=height)
    fill_factory = Tile.create_concrete if fill == "hard" else Tile.create_empty
    for y in range(height):
        for x in range(width):
            engine.tiles[y][x] = fill_factory()
    engine.tiles[ay][ax] = Tile.create_empty()

    labels: Dict[Vec, str] = {(ax, ay): "A"}
    coords: Dict[str, Vec] = {"A": (ax, ay)}
    for label, (off, cls) in specs.items():
        x, y = ax + off[0], ay + off[1]
        inside = 0 <= x < width and 0 <= y < height
        assert inside == (cls != "edge"), (case, label, off, cls)
        if not inside:
            continue
        labels[(x, y)] = label
        coords[label] = (x, y)
        health = dig_health_value(case) if label == "F" else None
        _put(engine, x, y, cls, health)

    # TEL-3 looks for an exit at every teleport. The exits under test are the
    # ones at T3 and T4, so close off the other teleports.
    if (case.push_target or "").startswith("tele_") or case.place_exit is not None:
        teleports = [coords[label] for label, (_, cls) in specs.items()
                     if cls == "teleport" and label != "T3" and label in coords]
        for teleport in teleports + [(ax, ay)]:
            for d in VEC.values():
                x, y = _add(teleport, d)
                if (x, y) not in labels and 0 <= x < width and 0 <= y < height:
                    engine.tiles[y][x] = Tile.create_concrete()

    actor = _make_actor(case, engine, (ax, ay))
    _put_content(case, engine, (ax, ay))
    engine.movement.rng = PreferRng([coords[k] for k in ("T2", "T3", "T4") if k in coords])
    _inject_movement_state(case, engine, actor, (ax, ay))
    return Built(case, fill, engine, actor, labels)


def _put(engine: GameEngine, x: int, y: int, cls: str, health: Optional[float]) -> None:
    tile = {
        "teleport": Tile.create_tunnel,
        "diggable": Tile.create_dirt,
        "boulder": Tile.create_boulder,
        "switch": Tile.create_switch,
        "hard": Tile.create_concrete,
    }.get(cls, Tile.create_empty)()
    if cls == "diggable" and health is not None:
        tile.health = health
    engine.tiles[y][x] = tile
    if cls == "teleport":
        engine.teleports.append((x, y))
    elif cls == "pickup":
        engine.pickups[y][x] = Treasure.create(x, y, TreasureType.GOLD_COINS)
    elif cls == "landmine":
        engine.bombs.append(Bomb(x=x, y=y, bomb_type=BombType.LANDMINE,
                                 placed_at=T0 - 5.0, owner_id=uuid4()))
    elif cls == "bomb":
        engine.bombs.append(Bomb(x=x, y=y, bomb_type=BombType.SMALL_BOMB,
                                 placed_at=T0 - 5.0, owner_id=uuid4()))
    elif cls == "occupied":
        other = Player(x=x + 0.5, y=y + 0.5, direction=Direction.UP,
                       state=EntityState.IDLE, speed=SPEED, name="Q")
        engine.players.append(other)


def _put_content(case: Case, engine: GameEngine, a: Vec) -> None:
    x, y = a
    c = case.content
    if c == "pickup":
        engine.pickups[y][x] = Treasure.create(x, y, TreasureType.GOLD_COINS)
    elif c in ("landmine_old", "landmine_new"):
        placed = ENTERED_AT - 1.0 if c == "landmine_old" else T0 - 0.5
        engine.bombs.append(Bomb(x=x, y=y, bomb_type=BombType.LANDMINE,
                                 placed_at=placed, owner_id=uuid4()))
    elif c in ("tele_old", "tele_new"):
        engine.tiles[y][x] = Tile.create_tunnel()
        engine.teleports.append((x, y))
        if c == "tele_new":
            engine.movement.on_teleport_created(x, y, T0 - 0.5)
    elif c == "bomb_under":
        engine.bombs.append(Bomb(x=x, y=y, bomb_type=BombType.SMALL_BOMB,
                                 placed_at=T0 - 0.5, owner_id=uuid4()))


def position_on_axis(tile: Vec, facing: Direction, u: float) -> Tuple[float, float]:
    """Position at fraction u along the facing direction through the tile."""
    (tx, ty), (dx, dy) = tile, VEC[facing]
    x, y = tx + 0.5, ty + 0.5
    if dx:
        x = tx + u if dx > 0 else tx + 1 - u
    else:
        y = ty + u if dy > 0 else ty + 1 - u
    return x, y


def axis_fraction(tile: Vec, facing: Direction, x: float, y: float) -> Tuple[float, float]:
    """(u along facing, offset of the cross axis from the center line)."""
    (tx, ty), (dx, dy) = tile, VEC[facing]
    if dx:
        u = x - tx if dx > 0 else tx + 1 - x
        return u, y - (ty + 0.5)
    u = y - ty if dy > 0 else ty + 1 - y
    return u, x - (tx + 0.5)


def _make_actor(case: Case, engine: GameEngine, a: Vec) -> DynamicEntity:
    x, y = position_on_axis(a, case.facing, POS_U[case.pos])
    state = STATE_TO_ENTITY[case.state]
    actor: DynamicEntity
    if case.actor == "player":
        actor = Player(x=x, y=y, direction=case.facing, state=state, speed=SPEED, name="P",
                       dig_power=DIG_POWER["player"], inventory=[(BombType.SMALL_BOMB, 1)])
        engine.players.append(actor)
    elif case.actor == "monster":
        actor = DynamicEntity.create_monster(EntityType.FURRYMAN, x, y, case.facing)
        actor.state, actor.speed = state, SPEED
        engine.monsters.append(actor)
    else:
        actor = DynamicEntity.create_grenade(x=x, y=y, direction=case.facing,
                                             owner_id=None, speed=SPEED)
        engine.monsters.append(actor)
    return actor


def _inject_movement_state(case: Case, engine: GameEngine, actor: DynamicEntity, a: Vec) -> None:
    ms = engine.movement
    ms._tiles[actor.id] = a
    ms._entered_at[actor.id] = ENTERED_AT if case.entered else None
    start = (actor.x, actor.y)
    if case.state == "MOVING":
        u = POS_U[case.pos]
        kind, end_u = ("center", 0.5) if u < 0.5 or case.pos == "arriving" else ("boundary", 1.0)
        created, trigger = T0, T0 + (end_u - u) / SPEED
        end = position_on_axis(a, case.facing, end_u)
    elif case.state == "DIGGING":
        assert case.progress is not None
        created = T0 - case.progress * DIG_INTERVAL
        kind, trigger, end = "dig", created + DIG_INTERVAL, start
    elif case.state == "PUSHING":
        kind, created = "push", T0
        trigger = T0 + 0.5 / (SPEED * PUSH_POWER)
        end = position_on_axis(a, case.facing, 1.0)
    else:
        return
    ms._set_event(actor, MoveEvent(
        trigger_at=trigger, target=actor, event_type=kind, created_at=created,
        created_by=actor.id, direction=case.facing, start=start, end=end))


# ------------------------------------------------------------------ running

class FakeClock:
    now = T0


def install_fake_clock() -> None:
    """Patch Clock.now for this process (exhaustive worker processes)."""
    Clock.now = staticmethod(lambda: FakeClock.now)  # type: ignore[method-assign]


@dataclass
class World:
    tiles: dict
    bombs: dict
    pickups: Dict[Vec, bool]
    explode_targets: set
    switch: object
    grenade_present: bool
    inventory: Optional[list]


def snapshot(built: Built) -> World:
    e = built.engine
    tiles = {(x, y): (e.tiles[y][x].tile_type, e.tiles[y][x].health)
             for y in range(e.height) for x in range(e.width)}
    bombs = {b.id: (b.x, b.y, b.bomb_type) for b in e.bombs}
    pickups = {(x, y): True for y in range(e.height) for x in range(e.width)
               if e.pickups[y][x] is not None}
    explode = {ev.target.id for ev in _live_events(e) if ev.event_type == "explode"}
    inventory = list(built.actor.inventory) if isinstance(built.actor, Player) else None
    return World(tiles, bombs, pickups, explode, e.switch_state,
                 built.actor in e.monsters, inventory)


def _live_events(engine: GameEngine):
    q = engine.event_resolver.queue
    return [ev for ev in q._events if ev.id in q._event_map]


def run_case(case: Case, fill: str) -> Tuple[dict, List[str]]:
    """Build the case and perform one step.

    Returns the outcome and the invariant violations of the step.
    """
    from test_scripts import movement_invariants as inv

    FakeClock.now = T0
    built = build(case, fill)
    before = snapshot(built)
    e, actor = built.engine, built.actor
    actor_before, world_before = inv.snap_actor(e, actor), inv.snap_world(e)
    step_time = T0
    planted = False
    if case.input == "fire":
        event = e.movement._events[actor.id]
        step = inv.Step("event", event.trigger_at, event_kind=event.event_type)
        step_time = FakeClock.now = event.trigger_at
        e.event_resolver.cancel_event(event.id)
        e.resolve(actor, event, ResolveFlags())
    elif case.input == "place":
        step = inv.Step("place", T0)
        bomb = Bomb(x=0, y=0, bomb_type=BombType.SMALL_BOMB, placed_at=T0, owner_id=actor.id)
        e.input_queue.submit(InputCommand(entity=actor, action=Action.FIRE, timestamp=T0, bomb=bomb))
        e.process_inputs()
        plants = [ev for ev in _live_events(e) if ev.event_type == "plant"]
        if plants:
            planted = True
            step_time = FakeClock.now = plants[0].trigger_at
            e.event_resolver.cancel_event(plants[0].id)
            e.resolve(plants[0].target, plants[0], ResolveFlags())
    else:
        if case.input == "stop":
            action, direction = Action.STOP, None
        else:
            direction = case.new_facing
            action = DIRECTION_ACTION[direction]
        step = inv.Step("command", T0, action=action, direction=direction)
        e.input_queue.submit(InputCommand(entity=actor, action=action, timestamp=T0,
                                          direction=direction))
        e.process_inputs()
        command = [ev for ev in _live_events(e) if ev.event_type == "command"][0]
        e.event_resolver.cancel_event(command.id)
        e.resolve(command.target, command, ResolveFlags())
    outcome = extract_outcome(built, before, step_time, planted)
    step.time = step_time
    violations = inv.all_violations(e, actor, actor_before, inv.snap_actor(e, actor), step,
                                    world_before)
    return outcome, violations


def label_of(built: Built, xy: Vec) -> str:
    return built.labels.get(xy, f"other{xy}")


def extract_outcome(built: Built, before: World, step_time: float, planted: bool) -> dict:
    e, actor = built.engine, built.actor
    after = snapshot(built)
    changes = set()

    # tiles: moved boulders, removed or damaged tiles
    gone_boulders = [xy for xy, (t, _) in before.tiles.items()
                     if t == TileType.BOULDER and after.tiles[xy][0] != TileType.BOULDER]
    new_boulders = [xy for xy, (t, _) in after.tiles.items()
                    if t == TileType.BOULDER and before.tiles[xy][0] != TileType.BOULDER]
    for src, dst in zip(gone_boulders, new_boulders):
        changes.add(("object", label_of(built, src), label_of(built, dst)))
    for xy, (t_before, h_before) in before.tiles.items():
        if xy in gone_boulders or xy in new_boulders:
            continue
        t_after, h_after = after.tiles[xy]
        if t_after != t_before:
            kind = "tile_removed" if t_after == TileType.EMPTY else f"tile_became_{t_after.value}"
            changes.add((kind, label_of(built, xy)))
        elif h_after != h_before:
            changes.add(("tile_health", label_of(built, xy), round(h_after, 9)))

    for bid, (x, y, btype) in after.bombs.items():
        if bid not in before.bombs:
            changes.add(("bomb_placed", label_of(built, (x, y))))
        elif before.bombs[bid][:2] != (x, y):
            bx, by, _ = before.bombs[bid]
            changes.add(("object", label_of(built, (bx, by)), label_of(built, (x, y))))
    for bid, (x, y, _) in before.bombs.items():
        if bid not in after.bombs:
            changes.add(("bomb_removed", label_of(built, (x, y))))
    if planted and not any(bid not in before.bombs for bid in after.bombs):
        changes.add(("bomb_cancelled",))

    for xy in before.pickups:
        if xy not in after.pickups:
            changes.add(("pickup_removed", label_of(built, xy)))

    for ev in _live_events(e):
        if ev.event_type != "explode" or ev.target.id in before.explode_targets:
            continue
        target = ev.target
        if target.bomb_type == BombType.LANDMINE:
            changes.add(("landmine", label_of(built, (target.x, target.y))))
        elif target.id not in after.bombs:  # grenade explosion bomb
            changes.add(("grenade_exploded", label_of(built, (target.x, target.y))))

    if after.switch != before.switch:
        changes.add(("switch",))
    if before.inventory is not None and after.inventory != before.inventory:
        changes.add(("inventory", tuple(after.inventory)))

    gone = actor.entity_type == EntityType.GRENADE and not after.grenade_present
    if gone:
        return {"state": "GONE", "facing": None, "tile": None, "pos": None,
                "event": None, "changes": frozenset(changes)}

    tile = e.movement.current_tile(actor)
    u, cross = axis_fraction(tile, actor.direction, actor.x, actor.y)
    pos = {0.0: "back_edge", 0.25: "behind", 0.5: "center", 0.75: "ahead", 1.0: "front_edge"}.get(
        round(u, 9), f"u={u}")
    if round(cross, 9) != 0:
        pos += f"|cross={cross}"
    event = e.movement._events.get(actor.id)
    return {
        "state": ENTITY_TO_STATE[actor.state],
        "facing": actor.direction,
        "tile": label_of(built, tile),
        "pos": pos,
        "event": None if event is None else (event.event_type, round(event.trigger_at - step_time, 9)),
        "changes": frozenset(changes),
    }
