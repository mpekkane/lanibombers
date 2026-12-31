"""Movement spec: digging, pushing and tile center effects (DIG, PSH, TCE)."""

from uuid import uuid4

import pytest

from game_engine.agent_state import Action
from game_engine.entities.bomb import Bomb, BombType
from game_engine.entities.dynamic_entity import Direction, EntityState
from game_engine.entities.tile import Tile

from test_scripts.movement_harness import World
from test_scripts.movement_reference import PUSH_TIME

PUSHED = 1.0 + PUSH_TIME        # time of the push event when pushing starts at 1.0
MID_PUSH = 1.0 + PUSH_TIME / 2


# ---------------------------------------------------------------- digging

def test_dig_removes_tile_then_actor_moves_on(monkeypatch):
    """DIG-1, DIG-2, GEN-8: digging starts at the tile center."""
    w = World(monkeypatch, ["#######", "#P.d..#", "#######"], dig_power=5)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.3)
    assert p.state == EntityState.DIG
    assert w.tile(3, 1).health == 5
    w.run_until(1.4)
    assert not w.tile(3, 1).solid
    assert p.state == EntityState.WALK
    w.run_until(1.9)
    assert w.current_tile(p) == (3, 1)


def test_dig_interrupt_applies_completed_part_of_interval(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.d..#", "#######"], dig_power=5)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.STOP, at=1.1)
    assert w.tile(3, 1).health == pytest.approx(7.5)
    assert p.state == EntityState.IDLE
    assert w.movement_event(p) is None


def test_dig_event_rechecks_front_tile(monkeypatch):
    """EVT-6: the dig event re-checks the front tile."""
    w = World(monkeypatch, ["#######", "#P.d..#", "#######"], dig_power=5)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.1)
    w.engine.set_tile(3, 1, Tile.create_empty())
    w.run_until(1.2)
    assert p.state == EntityState.WALK
    assert w.movement_event(p).event_type == "boundary"


def test_two_actors_digging_same_tile_both_damage_it(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.d.Q#", "#######"], dig_power=5)
    p, q = w.actors["P"], w.actors["Q"]
    q.direction = Direction.LEFT
    w.command(p, Action.RIGHT, at=0.0)
    w.command(q, Action.LEFT, at=0.0)
    w.run_until(1.2)
    assert not w.tile(3, 1).solid


# ---------------------------------------------------------------- pushing

def test_push_moves_boulder_and_actor_crosses_boundary(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.B..#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(MID_PUSH)
    assert p.state == EntityState.PUSH
    assert (p.x, p.y) == (2.5, 1.5)
    w.run_until(PUSHED)
    assert w.tile(4, 1).is_boulder()
    assert not w.tile(3, 1).solid
    assert (p.x, p.y) == (3.0, 1.5)
    assert w.current_tile(p) == (3, 1)
    assert p.state == EntityState.WALK


def test_push_into_wall_stops_actor(monkeypatch):
    w = World(monkeypatch, ["#####", "#P.B#", "#####"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert p.state == EntityState.IDLE
    assert (p.x, p.y) == (2.5, 1.5)
    assert w.tile(3, 1).is_boulder()


def test_push_into_occupied_tile_stops_actor(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.BQ.#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert p.state == EntityState.IDLE
    assert w.tile(3, 1).is_boulder()


def test_opposite_pushes_on_same_boulder_both_fail(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.B.Q#", "#######"])
    p, q = w.actors["P"], w.actors["Q"]
    q.direction = Direction.LEFT
    w.command(p, Action.RIGHT, at=0.0)
    w.command(q, Action.LEFT, at=0.0)
    w.run_until(3.0)
    assert p.state == EntityState.IDLE
    assert q.state == EntityState.IDLE
    assert w.tile(3, 1).is_boulder()


def test_bomb_is_pushed_like_a_boulder(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.o..#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(PUSHED)
    assert w.bomb_at(4, 1) is not None
    assert w.bomb_at(3, 1) is None


def test_cracker_barrel_blocks_and_is_pushed(monkeypatch):
    w = World(monkeypatch, ["#######", "#P....#", "#######"])
    w.engine.bombs.append(Bomb(x=3, y=1, bomb_type=BombType.CRACKER_BARREL,
                               placed_at=-1.0, owner_id=uuid4()))
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(MID_PUSH)
    assert p.state == EntityState.PUSH


def test_push_interrupt_loses_progress(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.B..#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.STOP, at=MID_PUSH)
    assert (p.x, p.y) == (2.5, 1.5)
    assert p.state == EntityState.IDLE
    assert w.tile(3, 1).is_boulder()
    assert w.movement_event(p) is None


def test_push_event_rechecks_front_tile(monkeypatch):
    """EVT-6: the push event re-checks the front tile."""
    w = World(monkeypatch, ["#######", "#P.B..#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(MID_PUSH)
    w.engine.set_tile(3, 1, Tile.create_empty())
    w.run_until(PUSHED)
    assert p.state == EntityState.WALK
    assert (p.x, p.y) == (2.5, 1.5)


def test_pushed_object_removes_pickup_in_target(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.B$.#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert w.engine.pickups[1][4] is None


def test_pushed_object_sets_off_landmine_in_target(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.BL.#", "#######"])
    p = w.actors["P"]
    landmine = w.bomb_at(4, 1)
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert landmine not in w.engine.bombs


# ------------------------------------------------------ tile center effects

def test_pickup_collected_at_center_not_at_boundary(monkeypatch):
    w = World(monkeypatch, ["#####", "#P$.#", "#####"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(0.5)
    assert w.engine.pickups[1][2] is not None
    w.run_until(1.0)
    assert w.engine.pickups[1][2] is None
    assert p.money > 0


def test_monster_takes_pickup(monkeypatch):
    w = World(monkeypatch, ["#####", "#M$.#", "#####"])
    m = w.actors["M"]
    w.command(m, Action.RIGHT, at=0.0)
    w.run_until(1.0)
    assert w.engine.pickups[1][2] is None


def test_landmine_is_walkable_and_explodes_at_center(monkeypatch):
    w = World(monkeypatch, ["######", "#PL..#", "######"])
    p = w.actors["P"]
    landmine = w.bomb_at(2, 1)
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(0.75)
    assert landmine in w.engine.bombs
    assert w.current_tile(p) == (2, 1)
    w.run_until(1.0)
    assert landmine not in w.engine.bombs


def test_turn_snap_onto_pickup_collects_it(monkeypatch):
    w = World(monkeypatch, ["#####", "#...#", "#P$.#", "#...#", "#####"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.DOWN, at=0.6)
    assert (p.x, p.y) == (2.5, 2.5)
    assert w.engine.pickups[2][2] is None


def test_landmine_placed_inside_tile_does_not_explode_on_turn(monkeypatch):
    w = World(monkeypatch, ["#####", "#...#", "#P..#", "#...#", "#####"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(0.6)
    landmine = Bomb(x=2, y=2, bomb_type=BombType.LANDMINE, placed_at=0.6, owner_id=p.id)
    w.engine.bombs.append(landmine)
    w.command(p, Action.DOWN, at=0.7)
    w.run_until(0.8)
    assert landmine in w.engine.bombs
