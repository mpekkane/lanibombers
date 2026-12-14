"""Movement spec: events, front tile check and commands (EVT, FTC, CMD)."""

from game_engine.agent_state import Action
from game_engine.entities.dynamic_entity import Direction, EntityState
from game_engine.entities.tile import Tile

from test_scripts.movement_harness import World

CORRIDOR = [
    "#######",
    "#P....#",
    "#######",
]

ROOM = [
    "#####",
    "#...#",
    "#.P.#",
    "#...#",
    "#####",
]


def test_boundary_event_changes_current_tile_at_half_tile(monkeypatch):
    """EVT-4, GEN-7: the boundary event changes the current tile."""
    w = World(monkeypatch, CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(0.5)
    assert (p.x, p.y) == (2.0, 1.5)
    assert w.current_tile(p) == (2, 1)


def test_actor_reaches_next_center_and_keeps_moving(monkeypatch):
    """GEN-2, EVT-2, EVT-5: moves only in its facing direction, center to center."""
    w = World(monkeypatch, CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.0)
    assert (p.x, p.y) == (2.5, 1.5)
    assert p.state == EntityState.WALK
    assert w.movement_event(p).event_type == "boundary"


def test_wall_stops_actor_at_tile_center(monkeypatch):
    w = World(monkeypatch, ["####", "#P.#", "####"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(5.0)
    assert (p.x, p.y) == (2.5, 1.5)
    assert p.state == EntityState.IDLE
    assert w.movement_event(p) is None


def test_stop_keeps_position_between_centers(monkeypatch):
    """CMD-2, CMD-3: a stop keeps the position, also between centers."""
    w = World(monkeypatch, CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.STOP, at=0.25)
    assert (p.x, p.y) == (1.75, 1.5)
    assert p.state == EntityState.IDLE
    assert w.movement_event(p) is None


def test_reversal_keeps_position_without_snap(monkeypatch):
    w = World(monkeypatch, CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.LEFT, at=0.25)
    assert (p.x, p.y) == (1.75, 1.5)
    assert p.direction == Direction.LEFT
    event = w.movement_event(p)
    assert event.event_type == "center"
    assert event.trigger_at == 0.5


def test_turn_snaps_to_center_then_moves(monkeypatch):
    """CMD-4, GEN-6: a turn snaps to the center line, then moves on the new axis."""
    w = World(monkeypatch, ROOM)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.DOWN, at=0.25)
    assert (p.x, p.y) == (2.5, 2.5)
    assert p.direction == Direction.DOWN
    w.run_until(0.75)
    assert (p.x, p.y) == (2.5, 3.0)
    assert w.current_tile(p) == (2, 3)


def test_reversal_at_center_runs_front_tile_check(monkeypatch):
    w = World(monkeypatch, CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.LEFT, at=0.0)
    assert (p.x, p.y) == (1.5, 1.5)
    assert p.state == EntityState.IDLE
    assert w.movement_event(p) is None


def test_repeat_move_in_facing_direction_is_ignored(monkeypatch):
    w = World(monkeypatch, CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    before = w.movement_event(p)
    w.command(p, Action.RIGHT, at=0.2)
    after = w.movement_event(p)
    assert after is before
    assert after.trigger_at == 0.5


def test_stopped_actor_off_center_moves_on_same_direction(monkeypatch):
    w = World(monkeypatch, CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.STOP, at=0.25)
    w.command(p, Action.RIGHT, at=1.0)
    assert p.state == EntityState.WALK
    assert w.movement_event(p).trigger_at == 1.25


def test_only_one_movement_event_after_many_commands(monkeypatch):
    """EVT-1: at most one movement event per actor."""
    w = World(monkeypatch, ROOM)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.LEFT, at=0.1)
    w.command(p, Action.UP, at=0.2)
    w.command(p, Action.DOWN, at=0.3)
    assert len(w.movement_events(p)) == 1


def test_stopped_actor_does_not_resume_when_front_clears(monkeypatch):
    w = World(monkeypatch, ["#####", "#P.##", "#####"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(2.0)
    w.engine.set_tile(3, 1, Tile.create_empty())
    w.run_until(5.0)
    assert (p.x, p.y) == (2.5, 1.5)
    assert p.state == EntityState.IDLE


def test_late_block_refuses_boundary_and_snaps_back(monkeypatch):
    w = World(monkeypatch, CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.2)
    w.engine.set_tile(3, 1, Tile.create_concrete())
    w.run_until(1.5)
    assert (p.x, p.y) == (2.5, 1.5)
    assert w.current_tile(p) == (2, 1)
    assert p.state == EntityState.IDLE


def test_map_edge_is_blocked(monkeypatch):
    w = World(monkeypatch, ["P."])
    p = w.actors["P"]
    w.command(p, Action.LEFT, at=0.0)
    assert (p.x, p.y) == (0.5, 0.5)
    assert p.state == EntityState.IDLE
