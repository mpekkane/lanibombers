"""Timing edge cases (test plan: Timing edge cases).

Each command is tested one unit before, exactly at, and one unit after the next
event. Where the queue order decides (EVT-3), the case runs in both orders:
"event first" (the default) and "command first". The invariant checker runs
after every step in both orders.
"""

from uuid import uuid4

import pytest

from game_engine.agent_state import Action
from game_engine.entities.bomb import Bomb, BombType
from game_engine.entities.dynamic_entity import Direction, EntityState
from game_engine.entities.tile import Tile

from test_scripts.movement_harness import World
from test_scripts.movement_reference import PUSH_TIME

PUSHED = 1.0 + PUSH_TIME        # time of the push event when pushing starts at 1.0

UNIT = 0.001
ROOM = ["#######", "#.....#", "#.P...#", "#.....#", "#######"]
A, F = (2, 2), (3, 2)


@pytest.mark.parametrize("action", [Action.STOP, Action.RIGHT, Action.LEFT, Action.UP, Action.DOWN])
@pytest.mark.parametrize("when", ["before", "event_first", "command_first", "after"])
def test_command_around_boundary_time(monkeypatch, action, when):
    """CMD-2, CMD-4, EVT-3, EVT-4: a command one unit before, at, or after the boundary."""
    w = World(monkeypatch, ROOM)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)  # boundary event at 0.5
    t = {"before": 0.5 - UNIT, "after": 0.5 + UNIT}.get(when, 0.5)
    w.command(p, action, at=t, first=(when == "command_first"))
    if when == "before":
        expected = A
    elif when == "command_first":
        expected = F if action == Action.RIGHT else A  # the repeat is ignored (CMD-1)
    elif when == "event_first" and action == Action.LEFT:
        # Reversed exactly on the boundary: the next boundary is zero distance
        # away (EVT-2), so the actor crosses straight back into A.
        expected = A
    else:
        expected = F
    assert w.current_tile(p) == expected


@pytest.mark.parametrize("action", [Action.STOP, Action.UP])
@pytest.mark.parametrize("first", [False, True])
def test_stop_or_turn_at_center_time(monkeypatch, action, first):
    """EVT-3, EVT-5, CMD-2, TCE-1: effects apply once if the center event goes first.

    If the command goes first, the center event is removed and the actor is
    already at the center, so there is no event and no position set: the
    tile center effects do not apply at all.
    """
    w = World(monkeypatch, ["#######", "#.....#", "#P$...#", "#.....#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)  # center of the pickup tile at 1.0
    w.command(p, action, at=1.0, first=first)
    assert (p.x, p.y) == (2.5, 2.5)
    collected = w.engine.pickups[2][2] is None
    assert collected == (not first)
    assert (p.money > 0) == (not first)


def test_reverse_exactly_at_center_after_center_event(monkeypatch):
    """CMD-4, TCE-2: no second effect; the front tile check runs on the new front tile."""
    w = World(monkeypatch, ["#######", "#P$...#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.LEFT, at=1.0)
    assert p.money > 0
    assert p.state == EntityState.WALK  # front tile (1, 1) is empty
    money = p.money
    w.run_until(1.5)
    assert p.money == money


def test_late_block_one_unit_before_boundary(monkeypatch):
    """EVT-4: the boundary check refuses; position set, then front tile check."""
    w = World(monkeypatch, ROOM)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.change_at(0.5 - UNIT, lambda: w.set_tile(3, 2, Tile.create_concrete()))
    w.run_until(0.5)
    assert w.current_tile(p) == A
    assert (p.x, p.y) == (2.5, 2.5)
    assert p.state == EntityState.IDLE


@pytest.mark.parametrize("first", [False, True])
def test_late_block_at_boundary_time(monkeypatch, first):
    """EVT-3, EVT-4, GEN-3: either way the actor is never inside the bomb tile
    without having been there first."""
    w = World(monkeypatch, ROOM)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)

    def bomb_lands():
        w.engine.bombs.append(Bomb(x=3, y=2, bomb_type=BombType.SMALL_BOMB,
                                   placed_at=0.5, owner_id=uuid4()))

    w.change_at(0.5, bomb_lands, first=first)
    w.run_until(0.5)
    if first:  # refused at the boundary, then pushes the bomb
        assert w.current_tile(p) == A
        assert p.state == EntityState.PUSH
    else:  # entered first; the bomb then appears in its tile
        assert w.current_tile(p) == F
        assert p.state == EntityState.WALK


@pytest.mark.parametrize("stop_at,first,health", [
    (1.0, False, 10.0),     # 0 %
    (1.1, False, 7.5),      # 50 %
    (1.2, False, 5.0),      # 100 %, dig event first
    (1.2, True, 5.0),       # 100 %, command first
])
def test_dig_interrupt(monkeypatch, stop_at, first, health):
    """CMD-2, DIG-1: the damage of an interrupt is the completed part of the interval."""
    w = World(monkeypatch, ["#######", "#P.d..#", "#######"], dig_power=5)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)  # digging from 1.0, dig events every 0.2
    w.command(p, Action.STOP, at=stop_at, first=first)
    assert w.tile(3, 1).health == pytest.approx(health)


@pytest.mark.parametrize("first", [False, True])
def test_push_interrupt_at_resolve_time(monkeypatch, first):
    """EVT-3, CMD-2, PSH-2: either the push completes, or none of its time counts."""
    w = World(monkeypatch, ["#######", "#P.B..#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)  # pushing from 1.0, push event at PUSHED
    w.command(p, Action.STOP, at=PUSHED, first=first)
    if first:
        assert w.tile(3, 1).is_boulder()
        assert (p.x, p.y) == (2.5, 1.5)
    else:
        assert w.tile(4, 1).is_boulder()
        assert (p.x, p.y) == (3.0, 1.5)
    assert p.state == EntityState.IDLE


def test_push_target_fills_mid_push(monkeypatch):
    """PSH-1, PSH-3: an actor walks into the target tile during the push time."""
    w = World(monkeypatch, ["#######", "#P.B.Q#", "#######"])
    p, q = w.actors["P"], w.actors["Q"]
    w.command(p, Action.RIGHT, at=0.0)  # push event at PUSHED
    w.command(q, Action.LEFT, at=1.0)   # Q enters (4, 1) at 1.5
    assert 1.5 < PUSHED
    w.run_until(PUSHED)
    assert p.state == EntityState.IDLE
    assert w.tile(3, 1).is_boulder()


def test_zero_distance_snap_has_no_effects(monkeypatch):
    """TCE-1: a stop queued before the center event, then a turn: no effects at all."""
    w = World(monkeypatch, ["#######", "#.....#", "#PL...#", "#.....#", "#######"])
    p = w.actors["P"]
    mine = w.bomb_at(2, 2)
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.STOP, at=1.0, first=True)
    w.command(p, Action.UP, at=1.5)
    assert mine in w.engine.bombs
    assert p.direction == Direction.UP


def test_several_events_in_one_frame(monkeypatch):
    """EVT-2, EVT-3: a long frame resolves a boundary, a center and a boundary in order."""
    w = World(monkeypatch, ["#######", "#P....#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.6)
    assert w.current_tile(p) == (3, 1)
    assert (p.x, p.y) == (3.0, 1.5)

