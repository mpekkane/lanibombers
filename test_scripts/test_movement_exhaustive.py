"""Exhaustive single-step tests (test plan: Input space, Exhaustive single-step tests).

Every case of the input space runs on the game code in both locality fills and
on the reference model, with the invariant checker on. The full run takes about
two minutes on 16 cores. Set MOVEMENT_EXHAUSTIVE_FRACTION (for example 0.02) to
run a seeded sample instead, as mutation testing does.
"""

import os

from game_engine.clock import Clock
from game_engine.entities.dynamic_entity import Direction
from game_engine.events.event import MoveEvent

from test_scripts import movement_cases as mc
from test_scripts import movement_exhaustive as mx
from test_scripts import movement_invariants as inv

EXPECTED_CASES = 857_360

COMMAND_ROWS = {"same": "move same", "reverse": "move reversal", "left": "move turn",
                "right": "move turn", "stop": "stop", "place": "place bomb"}
STATES = ("STOPPED", "MOVING", "DIGGING", "PUSHING")
EVENT_CELLS = {("boundary event", "MOVING"), ("center event", "MOVING"),
               ("dig event", "DIGGING"), ("push event", "PUSHING")}
EVENT_KIND = {"boundary event": "boundary", "center event": "center",
              "dig event": "dig", "push event": "push"}


def table_cell(case: mc.Case):
    if case.input != "fire":
        return COMMAND_ROWS[case.input], case.state
    if case.state == "MOVING":
        row = ("center event" if mc.POS_U[case.pos] < 0.5 or case.pos == "arriving"
               else "boundary event")
        return row, "MOVING"
    return ("dig event" if case.state == "DIGGING" else "push event"), case.state


def test_input_space_size():
    assert sum(1 for _ in mc.enumerate_cases()) == EXPECTED_CASES


def test_every_possible_table_cell_is_enumerated():
    """Command and state table: the 24 possible cells all have cases."""
    cells = {table_cell(c) for c in mc.enumerate_cases()}
    commands = {(row, state) for row in set(COMMAND_ROWS.values()) for state in STATES}
    assert cells == commands | EVENT_CELLS


def test_impossible_table_cells_fail_an_invariant():
    """The 12 "not possible" cells: such an event in that state breaks INV-5."""
    for row, kind in EVENT_KIND.items():
        for state in STATES:
            if (row, state) in EVENT_CELLS:
                continue
            progress = 0.5 if state == "DIGGING" else None
            built = mc.build(mc.Case("player", Direction.RIGHT, state, "center", progress,
                                     "stop", True, "empty", "empty", "empty"), "empty")
            actor = built.actor
            built.engine.movement._set_event(actor, MoveEvent(
                trigger_at=mc.T0 + 1, target=actor, event_type=kind, created_at=mc.T0,
                created_by=actor.id, direction=actor.direction,
                start=(actor.x, actor.y), end=(actor.x, actor.y)))
            violations = inv.state_violations(built.engine, actor)
            assert any(v.startswith("INV-5") for v in violations), (row, state)


def test_every_case_matches_reference_model():
    fraction = float(os.environ.get("MOVEMENT_EXHAUSTIVE_FRACTION", "1.0"))
    cases = mx.select_cases(fraction)
    total, failures = mx.run(cases)
    assert total == len(cases)
    if failures:
        mx.save_regressions(failures)
    assert not failures, mx.report(failures)


def test_regression_fixtures(monkeypatch):
    """Every case that ever failed, kept as a one-line fixture."""
    monkeypatch.setattr(Clock, "now", staticmethod(lambda: mc.FakeClock.now))
    failures = [f for case in mx.load_regressions() for f in mx.check_case(case)]
    assert not failures, mx.report(failures)
