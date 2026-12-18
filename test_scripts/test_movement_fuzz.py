"""Sequence fuzzing (test plan: Sequence fuzzing).

Hypothesis generates random maps, actors and timed inputs, with the world
changing underneath. The invariant checker runs after every step (the harness
asserts it), and Hypothesis shrinks any failure to the shortest input log. Its
example database keeps every failure and replays it first on later runs.

Properties: no invariant fails; a replay gives the same state hash at every
step; a run on a map rotated 90 degrees gives the rotated result; and an actor
told to move toward a walkable neighbour reaches it within a bounded time.
"""

import random
from typing import List, Tuple

import pytest
from hypothesis import given, strategies as st

from game_engine.agent_state import Action
from game_engine.entities.bomb import Bomb, BombType
from game_engine.entities.dynamic_entity import Direction, EntityType
from game_engine.entities.player import Player
from game_engine.entities.tile import Tile
from game_engine.input_queue import InputCommand
from game_engine.movement import TileClass

from test_scripts.movement_harness import World

UNIT = 0.001
TICK = 1 / 64  # dyadic times keep positions exact for the rotation property
DIRECTION_ACTION = {Direction.UP: Action.UP, Direction.DOWN: Action.DOWN,
                    Direction.LEFT: Action.LEFT, Direction.RIGHT: Action.RIGHT}
CLOCKWISE = {Direction.UP: Direction.RIGHT, Direction.RIGHT: Direction.DOWN,
             Direction.DOWN: Direction.LEFT, Direction.LEFT: Direction.UP}
# Weighted tile mix. "T" teleports are placed in pairs separately.
TILE_MIX = "......." + "##" + "dd" + "B" + "$" + "L" + "S"
STATIC_MIX = "......." + "##" + "dd" + "B" + "$"


@st.composite
def maps(draw, mix=TILE_MIX, teleport_pairs=(0, 3), players=(1, 4), monsters=(0, 3)):
    width, height = draw(st.integers(7, 15)), draw(st.integers(7, 15))
    rows = [[draw(st.sampled_from(mix)) for _ in range(width)] for _ in range(height)]
    cells = [(x, y) for y in range(height) for x in range(width)]
    n_tele = 2 * draw(st.integers(*teleport_pairs))
    n_players, n_monsters = draw(st.integers(*players)), draw(st.integers(*monsters))
    chosen = draw(st.lists(st.sampled_from(cells), min_size=n_tele + n_players + n_monsters,
                           max_size=n_tele + n_players + n_monsters, unique=True))
    for i, (x, y) in enumerate(chosen):
        rows[y][x] = "T" if i < n_tele else ("P" if i < n_tele + n_players else "M")
    return ["".join(r) for r in rows]


action = st.tuples(
    st.one_of(st.integers(0, 96).map(lambda k: ("delay", k * TICK)),
              st.sampled_from([("snap", -UNIT), ("snap", 0.0), ("snap", UNIT)])),
    st.sampled_from(["move", "move", "move", "stop", "place", "throw", "clear", "block", "bomb"]),
    st.integers(0, 1000),
    st.sampled_from(list(Direction)),
)

DELAY = st.integers(0, 96).map(lambda k: ("delay", k * TICK))
static_action = st.tuples(DELAY, st.sampled_from(["move", "move", "stop", "clear", "block"]),
                          st.integers(0, 1000), st.sampled_from(list(Direction)))
move_action = st.tuples(DELAY, st.sampled_from(["move", "move", "stop"]),
                        st.integers(0, 1000), st.sampled_from(list(Direction)))


def actors_of(w: World):
    return [a for a in [*w.engine.players, *w.engine.monsters]
            if a.is_alive() and a.entity_type != EntityType.GRENADE]


def next_event_time(w: World):
    times = [ev.trigger_at for ev in w.queue._events
             if ev.id in w.queue._event_map and ev.trigger_at >= w.now]
    return min(times) if times else None


def execute(mp, rows, actions, seed=0, world_events=True) -> List[Tuple]:
    """Run one fuzz scenario; return a state hash after every action."""
    random.seed(seed)
    w = World(mp, rows)
    w.engine.movement.rng = random.Random(seed)
    hashes = []
    for (timing, kind, pick, direction) in actions:
        if timing[0] == "snap":
            t = next_event_time(w)
            t = w.now if t is None else max(w.now, t + timing[1])
        else:
            t = w.now + timing[1]
        actors = actors_of(w)
        if kind in ("move", "stop", "place", "throw") and actors:
            actor = actors[pick % len(actors)]
            if kind == "move":
                w.command(actor, DIRECTION_ACTION[direction], at=t, first=pick % 3 == 0)
            elif kind == "stop":
                w.command(actor, Action.STOP, at=t, first=pick % 3 == 0)
            elif isinstance(actor, Player):
                bomb_type = (BombType.GRENADE if kind == "throw"
                             else [BombType.SMALL_BOMB, BombType.LANDMINE,
                                   BombType.CRACKER_BARREL][pick % 3])
                place(w, actor, bomb_type, t)
        elif world_events and kind in ("clear", "block", "bomb"):
            w.run_until(t)
            x, y = pick % w.engine.width, (pick // w.engine.width) % w.engine.height
            if (x, y) in w.engine.teleports:
                pass  # teleport tiles stay free (TEL-2)
            elif kind == "clear":
                w.set_tile(x, y, Tile.create_empty())
            elif kind == "block":
                w.set_tile(x, y, Tile.create_concrete() if pick % 2 else Tile.create_dirt())
            elif w.engine.movement.classify(x, y) == TileClass.WALKABLE:
                w.engine.plant_bomb(Bomb(x=x, y=y, bomb_type=BombType.SMALL_BOMB,
                                         placed_at=t, owner_id=None))
        hashes.append(state_hash(w))
    w.run_until(w.now + 5.0)
    hashes.append(state_hash(w))
    return hashes


def place(w: World, actor: Player, bomb_type: BombType, t: float) -> None:
    w.run_until(t)
    actor.inventory = [(bomb_type, 3)]
    bomb = Bomb(x=0, y=0, bomb_type=bomb_type, placed_at=t, owner_id=actor.id,
                direction=actor.direction)
    w.engine.input_queue.submit(InputCommand(entity=actor, action=Action.FIRE, timestamp=t,
                                             bomb=bomb))
    w.engine.process_inputs()
    w.run_until(t)


def state_hash(w: World) -> Tuple:
    e = w.engine
    actors = tuple((round(a.x, 9), round(a.y, 9), a.state, a.direction,
                    e.movement.current_tile(a)) for a in [*e.players, *e.monsters])
    tiles = tuple(t.tile_type for row in e.tiles for t in row)
    bombs = tuple(sorted((b.x, b.y, b.bomb_type.value) for b in e.bombs))
    return round(w.now, 9), actors, tiles, bombs


# ------------------------------------------------------------- properties

@given(rows=maps(), actions=st.lists(action, min_size=10, max_size=80))
def test_no_invariant_fails(rows, actions):
    """Property 1: the harness asserts every invariant after every step."""
    with pytest.MonkeyPatch.context() as mp:
        execute(mp, rows, actions)


@given(rows=maps(), actions=st.lists(action, min_size=10, max_size=60),
       seed=st.integers(0, 2**16))
def test_replay_is_deterministic(rows, actions, seed):
    """Property 2: the same seed and input log give the same hash at every step."""
    with pytest.MonkeyPatch.context() as mp:
        first = execute(mp, rows, actions, seed)
    with pytest.MonkeyPatch.context() as mp:
        second = execute(mp, rows, actions, seed)
    assert first == second


def rotate_rows(rows: List[str]) -> List[str]:
    """Rotate a map 90 degrees clockwise: (x, y) -> (height - 1 - y, x)."""
    height = len(rows)
    return ["".join(rows[height - 1 - i][x] for i in range(height)) for x in range(len(rows[0]))]


@given(rows=maps(mix=STATIC_MIX, teleport_pairs=(0, 0), monsters=(0, 0)),
       actions=st.lists(static_action, min_size=5, max_size=40))
def test_rotated_map_gives_rotated_result(rows, actions):
    """Property 3: symmetry. No teleports or bombs: their random choices are not symmetric."""
    height = len(rows)
    with pytest.MonkeyPatch.context() as mp:
        plain = World(mp, rows)
        plain_players = run_static(plain, actions, rotate=False, height=height)
    with pytest.MonkeyPatch.context() as mp:
        turned = World(mp, rotate_rows(rows))
        turned_players = run_static(turned, actions, rotate=True, height=height)
    for a, b in zip(plain_players, turned_players):
        assert abs(b.x - (height - a.y)) < 1e-9 and abs(b.y - a.x) < 1e-9
        assert b.state == a.state
        assert b.direction == CLOCKWISE[a.direction]


def run_static(w: World, actions, rotate: bool, height: int):
    """Run move/stop/clear/block actions. With rotate=True the world is the
    rotated one, and every coordinate and direction is rotated to match.
    Returns the players ordered by their unrotated start tile."""
    def unrotated(xy):
        return (xy[1], height - 1 - xy[0]) if rotate else xy

    starts = {id(a): unrotated(w.engine.movement.current_tile(a)) for a in w.engine.players}
    if rotate:  # the harness creates players facing right; rotate that too
        for a in w.engine.players:
            a.direction = CLOCKWISE[a.direction]
    players = sorted(w.engine.players, key=lambda a: starts[id(a)])
    width = w.engine.height if rotate else w.engine.width  # width of the unrotated map
    for (timing, kind, pick, direction) in actions:
        t = w.now + timing[1]
        if kind in ("move", "stop"):
            actor = players[pick % len(players)]
            d = CLOCKWISE[direction] if rotate else direction
            w.command(actor, Action.STOP if kind == "stop" else DIRECTION_ACTION[d], at=t)
            continue
        w.run_until(t)
        x, y = pick % width, (pick // width) % height
        if rotate:
            x, y = height - 1 - y, x
        w.set_tile(x, y, Tile.create_empty() if kind == "clear" else Tile.create_concrete())
    w.run_until(w.now + 3.0)
    return players


@given(rows=maps(mix=STATIC_MIX, teleport_pairs=(0, 0), players=(1, 1), monsters=(0, 0)),
       actions=st.lists(move_action, max_size=20),
       direction=st.sampled_from(list(Direction)), delay=st.integers(0, 64))
def test_move_command_reaches_walkable_neighbour(rows, actions, direction, delay):
    """Property 4: no soft-lock. After a move toward a walkable neighbour, the
    actor reaches it within one tile of travel time (FTC-2 aside)."""
    with pytest.MonkeyPatch.context() as mp:
        w = World(mp, rows)
        p = w.engine.players[0]
        for (timing, kind, _pick, d) in actions:
            t = w.now + (timing[1] if timing[0] == "delay" else 0.0)
            w.command(p, Action.STOP if kind == "stop" else DIRECTION_ACTION[d], at=t)
        t = w.now + delay * TICK
        w.run_until(t)
        tx, ty = w.engine.movement.current_tile(p)
        dx, dy = {Direction.UP: (0, -1), Direction.DOWN: (0, 1),
                  Direction.LEFT: (-1, 0), Direction.RIGHT: (1, 0)}[direction]
        target = (tx + dx, ty + dy)
        if w.engine.movement.classify(*target) != TileClass.WALKABLE:
            return
        w.command(p, DIRECTION_ACTION[direction], at=t)
        visited = {w.engine.movement.current_tile(p)}
        while True:
            nxt = next_event_time(w)
            if nxt is None or nxt > t + 1.0 / p.speed + UNIT:
                break
            w.step()
            visited.add(w.engine.movement.current_tile(p))
        assert target in visited
