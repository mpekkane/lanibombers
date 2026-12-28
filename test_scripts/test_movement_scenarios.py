"""Scenario tests (test plan: Scenario tests).

Readable tests for interactions across several rules. Each docstring names the
rule IDs the test covers; the traceability test reads them.
"""

import random
from uuid import uuid4

import numpy as np
import pytest

from game_engine.agent_state import Action
from game_engine.entities.bomb import Bomb, BombType
from game_engine.entities.dynamic_entity import Direction, DynamicEntity, EntityState
from game_engine.entities.tile import Tile
from game_engine.input_queue import InputCommand
from game_engine.movement import DIRECTION_VECTORS

from test_scripts.movement_harness import World
from test_scripts.movement_reference import PUSH_TIME

PUSHED = 1.0 + PUSH_TIME        # time of the push event when pushing starts at 1.0
MID_PUSH = 1.0 + PUSH_TIME / 2


class OrderedRng:
    """Deterministic RNG: always the first option."""

    def choice(self, options):
        return options[0]


class PickRng:
    """Deterministic RNG: always option number `pick`, wrapping around."""

    def __init__(self, pick):
        self.pick = pick

    def choice(self, options):
        return options[self.pick % len(options)]


def place(w: World, player, bomb_type: BombType, at: float) -> Bomb:
    player.inventory = [(bomb_type, 3)]
    bomb = Bomb(x=0, y=0, bomb_type=bomb_type, placed_at=at, owner_id=player.id,
                direction=player.direction)
    w.run_until(at)
    w.engine.input_queue.submit(InputCommand(entity=player, action=Action.FIRE, timestamp=at,
                                             bomb=bomb))
    w.engine.process_inputs()
    return bomb


def stand_on_teleport(w: World, x: int, y: int) -> None:
    w.engine.set_tile(x, y, Tile.create_tunnel())
    w.engine.teleports.append((x, y))


# -------------------------------------------------------------- multi-actor

def test_actors_pass_through_each_other(monkeypatch):
    """GEN-4: two actors move into the same tile from opposite sides and pass."""
    w = World(monkeypatch, ["#######", "#P...Q#", "#######"])
    p, q = w.actors["P"], w.actors["Q"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(q, Action.LEFT, at=0.0)
    w.run_until(3.0)
    assert w.current_tile(p) == (4, 1)
    assert w.current_tile(q) == (2, 1)


def test_boulder_can_be_pushed_onto_a_grenade(monkeypatch):
    """GRN-3, PSH-2: a grenade does not block a pushed object."""
    w = World(monkeypatch, ["#########", "#P.B....#", "#########"])
    p = w.actors["P"]
    grenade = DynamicEntity.create_grenade(x=4.5, y=1.5, direction=Direction.LEFT,
                                           owner_id=None, speed=0.01)
    w.engine.monsters.append(grenade)
    w.engine.movement.start_grenade(grenade, 0.0)
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(PUSHED)
    assert w.tile(4, 1).is_boulder()


def test_actor_walks_off_a_teleported_bomb_and_cannot_walk_back(monkeypatch):
    """GEN-3, BMB-1, TEL-3: a bomb teleported onto an actor; it walks off, then
    the bomb blocks the way back (the actor pushes it instead)."""
    w = World(monkeypatch, ["########", "#P##TQ.#", "########"])
    p, q = w.actors["P"], w.actors["Q"]
    w.engine.movement.rng = OrderedRng()
    stand_on_teleport(w, 1, 1)
    bomb = place(w, p, BombType.SMALL_BOMB, at=0.0)
    w.run_until(0.05)
    assert (bomb.x, bomb.y) == (5, 1)  # on Q: actors don't block placement
    w.command(q, Action.RIGHT, at=0.1)
    w.run_until(1.15)
    assert w.current_tile(q) == (6, 1)
    w.command(q, Action.LEFT, at=1.2)
    w.run_until(1.3)
    assert w.current_tile(q) == (6, 1)
    assert q.state == EntityState.PUSH


def test_damage_applies_to_the_current_tile(monkeypatch):
    """GEN-5: on a boundary, damage follows the current tile, not the position."""
    w = World(monkeypatch, ["#####", "#P..#", "#####"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.STOP, at=0.5, first=True)  # stopped exactly on the boundary
    assert (p.x, w.current_tile(p)) == (2.0, (1, 1))
    damage = np.zeros((3, 5))
    damage[1, 2] = 50
    w.engine._damage_entities_in_area(damage, uuid4())
    assert p.health == 100
    damage[1, 1] = 50
    w.engine._damage_entities_in_area(damage, uuid4())
    assert p.health < 100


# ---------------------------------------------------------------- teleports

def test_arrival_facing_a_wall_stops_on_the_pad(monkeypatch):
    """TEL-1, FTC-1: the front tile check at the arrival pad."""
    w = World(monkeypatch, ["#####.##", "#PT..T##", "########"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.0)
    assert w.current_tile(p) == (5, 1)
    assert p.state == EntityState.IDLE


def test_turn_on_the_arrival_pad_does_not_teleport_back(monkeypatch):
    """TCE-1, TCE-2: a zero-distance snap on the pad; the pad is locked anyway."""
    w = World(monkeypatch, ["#####.##", "#PT..T##", "########"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.UP, at=1.5)
    assert w.current_tile(p) == (5, 1)
    assert p.state == EntityState.WALK
    w.run_until(2.0)
    assert w.current_tile(p) == (5, 0)


def test_boulder_through_teleport_onto_landmine(monkeypatch):
    """PSH-4, TEL-3: the exit tile holds a landmine; the boulder sets it off."""
    w = World(monkeypatch, ["#########", "#P.BT##T#", "#######L#", "#########"])
    w.engine.movement.rng = OrderedRng()
    p = w.actors["P"]
    mine = w.bomb_at(7, 2)
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert w.tile(7, 2).is_boulder()
    assert mine not in w.engine.bombs


ALL_DIRECTIONS = list(DIRECTION_VECTORS)


@pytest.mark.parametrize("pick", range(4))
@pytest.mark.parametrize("mask", range(16))
def test_bomb_placed_on_teleport_exit_choice(monkeypatch, pick, mask):
    """TEL-3, BMB-1: every free exit can be chosen, for all 16 blocked-exit masks."""
    rows = [list("#######") for _ in range(7)]
    rows[1][1] = "P"
    rows[3][3] = "T"
    for i, d in enumerate(ALL_DIRECTIONS):
        dx, dy = DIRECTION_VECTORS[d]
        rows[3 + dy][3 + dx] = "#" if mask & (1 << i) else "."
    w = World(monkeypatch, ["".join(r) for r in rows])
    w.engine.movement.rng = PickRng(pick)
    p = w.actors["P"]
    stand_on_teleport(w, 1, 1)
    bomb = place(w, p, BombType.SMALL_BOMB, at=0.0)
    w.run_until(0.05)
    free = [d for i, d in enumerate(ALL_DIRECTIONS) if not mask & (1 << i)]
    if free:
        dx, dy = DIRECTION_VECTORS[free[pick % len(free)]]
        assert (bomb.x, bomb.y) == (3 + dx, 3 + dy)
        assert p.inventory == [(BombType.SMALL_BOMB, 2)]
    else:
        assert bomb not in w.engine.bombs
        assert p.inventory == [(BombType.SMALL_BOMB, 3)]


# ------------------------------------------------------ bombs and landmines

def test_own_landmine_explodes_only_on_return(monkeypatch):
    """TCE-2: place a landmine, turn, reverse, leave, return: it goes off on return."""
    w = World(monkeypatch, ["#######", "#.....#", "#..P..#", "#.....#", "#######"])
    p = w.actors["P"]
    mine = place(w, p, BombType.LANDMINE, at=0.0)
    w.run_until(0.1)
    w.command(p, Action.RIGHT, at=0.1)   # leaves towards (4, 2)
    w.command(p, Action.LEFT, at=0.3)    # reverses over its own tile center
    w.run_until(0.5)
    assert mine in w.engine.bombs        # placed while inside: no effect
    w.command(p, Action.UP, at=0.6)      # snap to center: still no effect
    assert mine in w.engine.bombs
    w.run_until(1.1)                     # leaves upwards to (3, 1)
    w.command(p, Action.DOWN, at=1.6)    # comes back
    w.run_until(2.6)
    assert mine not in w.engine.bombs


def test_monster_sets_off_landmine(monkeypatch):
    """TCE-1: monsters set off landmines."""
    w = World(monkeypatch, ["######", "#ML..#", "######"])
    m = w.actors["M"]
    mine = w.bomb_at(2, 1)
    w.command(m, Action.RIGHT, at=0.0)
    w.run_until(1.0)
    assert mine not in w.engine.bombs


# --------------------------------------------------- commands and interrupts

def test_dig_stop_and_dig_again_adds_up(monkeypatch):
    """CMD-2, DIG-1, DIG-2: damage from an interrupted dig is kept."""
    w = World(monkeypatch, ["#######", "#P.d..#", "#######"], dig_power=5)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.STOP, at=1.1)
    assert w.tile(3, 1).health == pytest.approx(7.5)
    w.command(p, Action.RIGHT, at=1.5)
    w.run_until(1.75)
    assert w.tile(3, 1).health == pytest.approx(2.5)
    w.run_until(1.9)
    assert not w.tile(3, 1).solid


def test_push_turn_and_turn_back_restarts_push_time(monkeypatch):
    """CMD-2, PSH-1: the push time used before a turn is lost."""
    w = World(monkeypatch, ["#######", "#P.B..#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.UP, at=MID_PUSH)
    assert p.state == EntityState.IDLE
    w.command(p, Action.RIGHT, at=2.5)
    assert w.movement_event(p).trigger_at == 2.5 + PUSH_TIME


@pytest.mark.parametrize("rows,state", [
    (["#######", "#P.d..#", "#######"], EntityState.DIG),
    (["#######", "#P.B..#", "#######"], EntityState.PUSH),
])
def test_repeat_move_while_digging_or_pushing_is_ignored(monkeypatch, rows, state):
    """CMD-1: the queued dig or push event stays as it is."""
    w = World(monkeypatch, rows)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.05)
    before = w.movement_event(p)
    w.command(p, Action.RIGHT, at=1.1)
    assert p.state == state
    assert w.movement_event(p) is before


def test_switch_toggles_once_per_press(monkeypatch):
    """FTC-1: running into a switch uses it once and stops; pressing again uses it again."""
    w = World(monkeypatch, ["#####", "#P.S#", "#####"])
    p = w.actors["P"]
    state0 = w.engine.switch_state
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert p.state == EntityState.IDLE
    assert w.engine.switch_state != state0
    w.command(p, Action.RIGHT, at=3.5)
    assert w.engine.switch_state == state0


# ----------------------------------------------------------------- grenades

@pytest.mark.parametrize("row", ["#..B#", "#..S#"])
def test_grenade_explodes_at_boulder_and_switch(monkeypatch, row):
    """GRN-1, GRN-2: no push and no switch use; the grenade explodes."""
    w = World(monkeypatch, ["#####", row, "#####"])
    state0 = w.engine.switch_state
    grenade = DynamicEntity.create_grenade(x=1.5, y=1.5, direction=Direction.RIGHT,
                                           owner_id=None, speed=1.0)
    w.engine.monsters.append(grenade)
    w.engine.movement.start_grenade(grenade, 0.0)
    w.run_until(1.0)
    assert grenade not in w.engine.monsters
    assert w.engine.switch_state == state0
    assert w.tile(3, 1).is_boulder() or w.tile(3, 1).is_switch()


def test_player_collects_a_tool(monkeypatch):
    """TCE-1: a tool pickup is used by the player that collects it."""
    from game_engine.entities.tool import Tool, ToolType
    w = World(monkeypatch, ["#####", "#P..#", "#####"])
    p = w.actors["P"]
    w.engine.pickups[1][2] = Tool.create(2, 1, ToolType.SMALL_PICK)
    power = p.dig_power
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.0)
    assert w.engine.pickups[1][2] is None
    assert p.dig_power > power


def test_move_command_without_direction_is_ignored(monkeypatch):
    """CMD-4: a move command needs a direction; without one nothing happens."""
    w = World(monkeypatch, ["#####", "#P..#", "#####"])
    p = w.actors["P"]
    w.engine.input_queue.submit(InputCommand(entity=p, action=Action.RIGHT, timestamp=0.0,
                                             direction=None))
    w.engine.process_inputs()
    w.run_until(1.0)
    assert p.state == EntityState.IDLE
    assert (p.x, p.y) == (1.5, 1.5)


def test_pushed_object_skips_an_occupied_teleport_exit(monkeypatch):
    """TEL-3: for a pushed object an exit with an actor is not free."""
    w = World(monkeypatch, ["#########", "#P.BT#TQ#", "######.##", "#########"])
    w.engine.movement.rng = OrderedRng()
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert w.tile(6, 2).is_boulder()  # the push-direction exit (7, 1) holds Q


def push_exits(monkeypatch, rows) -> set:
    """Push a boulder into the teleport at (4, 1) with many seeds; where does it end up?"""
    exits = set()
    for seed in range(60):
        w = World(monkeypatch, rows)
        w.engine.movement.rng = random.Random(seed)
        w.command(w.actors["P"], Action.RIGHT, at=0.0)
        w.run_until(3.0)
        exits |= {(x, y) for y in range(len(rows)) for x in range(len(rows[0]))
                  if w.tile(x, y).is_boulder()}
    return exits


def test_pushed_object_prefers_the_push_direction_at_any_teleport(monkeypatch):
    """TEL-3: all teleports with a free tile in the push direction are possible,
    and no other tile is, even next to a teleport whose push side is blocked."""
    assert push_exits(monkeypatch, [
        "#########",
        "#P.BT##.#",
        "####.T.##",   # right side (6, 2) free, left side free
        "#.T.#####",   # right side (3, 3) free, left side free
        "#####.T##",   # right side blocked, left side free
        "#########",
    ]) == {(6, 2), (3, 3)}


def test_pushed_object_falls_back_to_any_side_of_any_teleport(monkeypatch):
    """TEL-3: without a free push side anywhere, every free side is possible."""
    assert push_exits(monkeypatch, [
        "#########",
        "#P.BT####",
        "#####.T##",
        "##T######",
        "##.######",
        "######T##",   # no free side
        "#########",
    ]) == {(5, 2), (2, 4)}


def test_push_into_teleport_fails_only_without_any_exit(monkeypatch):
    """TEL-3, PSH-3."""
    assert push_exits(monkeypatch, [
        "#########", "#P.BT####", "######T##", "##T######", "#########",
    ]) == {(3, 1)}


def test_dead_monster_leaves_no_movement_event(monkeypatch):
    """EVT-1: a monster killed mid-move keeps no movement event in the queue."""
    w = World(monkeypatch, ["#######", "#M....#", "#######"])
    m = w.actors["M"]
    w.command(m, Action.RIGHT, at=0.0)
    assert w.movement_event(m) is not None
    damage = np.full((w.engine.height, w.engine.width), 255, dtype=np.uint8)
    w.change_at(0.25, lambda: w.engine._damage_entities_in_area(damage, None))
    assert not m.is_alive()
    assert w.movement_events(m) == []
    at_death = (m.x, m.y)
    w.run_until(5.0)
    assert (m.x, m.y) == at_death
