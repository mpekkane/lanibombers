"""Movement as the clients see it: interpolated render positions and start state."""

import pytest

from game_engine.agent_state import Action
from game_engine.entities.dynamic_entity import EntityState

from test_scripts.movement_harness import World
from test_scripts.movement_reference import PUSH_TIME

MID_PUSH = 1.0 + PUSH_TIME / 2


def test_render_position_follows_the_movement_event(monkeypatch):
    w = World(monkeypatch, ["#######", "#P....#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    shown = w.engine.get_render_state(0.25).players[0]
    assert (shown.x, shown.y) == (1.75, 1.5)
    assert shown.speed == 1.0
    assert (p.x, p.y) == (1.5, 1.5)  # the logical position is not changed


def test_render_speed_is_slower_while_pushing(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.B..#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.0)
    shown = w.engine.get_render_state(MID_PUSH).players[0]
    assert shown.x == pytest.approx(2.75)
    assert shown.speed == pytest.approx(0.6)


def test_render_position_does_not_move_while_digging(monkeypatch):
    w = World(monkeypatch, ["#######", "#P.d..#", "#######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.1)
    shown = w.engine.get_render_state(1.1).players[0]
    assert (shown.x, shown.y) == (2.5, 1.5)


def test_actors_start_stopped(monkeypatch):
    """GEN-1: every actor starts STOPPED."""
    w = World(monkeypatch, ["#####", "#M..#", "#####"])
    m = w.actors["M"]
    m.state = EntityState.WALK  # as the map loader creates monsters
    w.engine.start()
    w.engine.stop()
    assert m.state == EntityState.IDLE
