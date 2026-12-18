"""Reference model of the movement specification, on abstract tile classes.

Written straight from the spec and kept apart from game_engine/movement.py: it
shares no code with it. It is slow and obvious on purpose: one function per
rule, named by its rule ID. ``predict(case)`` returns the outcome of one step
in the same form as ``movement_cases.run_case``.

The RNG is modelled as the test stub does it: the designated teleport (T2, T3
or T4) is always chosen, and directions are tried in the order up, down, left,
right after the preferred one.
"""

from __future__ import annotations

from typing import Optional

from common.player_constants import DIG_INTERVAL
from game_engine.entities.bomb import BombType
from game_engine.game_engine import BOMB_PLACEMENT_DELAY

from test_scripts.movement_cases import (
    DIG_POWER,
    POS_U,
    POSITIONS,
    PUSH_POWER,
    REVERSE,
    SPEED,
    T0,
    Case,
    dig_health_value,
)

# GEN-4: actors do not block, so a tile with an actor is walkable.
CLASS_OF = {
    "empty": "WALKABLE", "occupied": "WALKABLE", "pickup": "WALKABLE",
    "landmine": "WALKABLE", "teleport": "WALKABLE", "diggable": "DIGGABLE",
    "boulder": "PUSHABLE", "bomb": "PUSHABLE", "switch": "SWITCH",
    "hard": "BLOCKED", "edge": "BLOCKED",
}
U_POS = {POS_U[name]: name for name in POSITIONS}
PUSH_TIME = 0.5 / (SPEED * PUSH_POWER)


class Model:
    def __init__(self, case: Case):
        self.case = case
        self.grenade = case.actor == "grenade"
        self.state = case.state
        self.facing = case.facing
        self.tile = "A"
        self.u = POS_U[case.pos]
        self.entered = case.entered
        self.content = case.content
        self.world = {"F": case.front}
        if case.new_facing != case.facing:
            self.world["N"] = case.new_front
        if case.tele_dest is not None:
            self.world["D"] = case.tele_dest
        self.health_f: Optional[float] = (
            dig_health_value(case) if case.front == "diggable" else None)
        self.changes: set = set()
        self.gone = False
        self.step_time = T0
        self.event: Optional[tuple] = self.initial_event()

    # --------------------------------------------------------------- helpers

    def initial_event(self):
        """The queued movement event of the start state, relative to T0."""
        if self.state == "MOVING":
            if self.case.pos == "arriving":
                return ("center", 0.0)
            return self.next_moving_event()
        if self.state == "DIGGING":
            return ("dig", (1 - self.case.progress) * DIG_INTERVAL)
        if self.state == "PUSHING":
            return ("push", PUSH_TIME)
        return None

    def front_label(self) -> str:
        if self.tile == "T2":
            return "D"
        return "F" if self.facing == self.case.facing else "N"

    def front_class(self) -> str:
        return CLASS_OF[self.world[self.front_label()]]

    def next_moving_event(self):
        return EVT_2(self)

    def dig_power(self) -> float:
        return DIG_POWER[self.case.actor]

    def damage_front(self, amount: float) -> bool:
        """Damage the diggable F. Returns True if it was removed."""
        assert self.health_f is not None
        if amount == 0:
            return False
        self.health_f -= amount
        if self.health_f <= 0:
            self.changes.add(("tile_removed", "F"))
            self.world["F"] = "empty"
            return True
        self.changes.add(("tile_health", "F", round(self.health_f, 9)))
        return False

    def outcome(self) -> dict:
        changes = frozenset(self.changes)
        if self.gone:
            return {"state": "GONE", "facing": None, "tile": None, "pos": None,
                    "event": None, "changes": changes}
        event = None
        if self.event is not None:
            kind, duration = self.event
            event = (kind, round(duration, 9))
        return {"state": self.state, "facing": self.facing, "tile": self.tile,
                "pos": U_POS[self.u], "event": event, "changes": changes}


# ------------------------------------------------------------------ events

def EVT_2(m: Model):
    """MOVING: the next tile center ahead, else the tile boundary."""
    if m.u < 0.5:
        return ("center", (0.5 - m.u) / SPEED)
    return ("boundary", (1.0 - m.u) / SPEED)


def EVT_4(m: Model) -> None:
    """Boundary event: enter a walkable new tile, else snap back and check."""
    m.u = 1.0
    front = m.front_label()
    if CLASS_OF[m.world[front]] == "WALKABLE":
        if m.grenade and m.world[front] == "occupied":
            GRN_explode(m, front)
            return
        m.tile, m.u, m.entered = front, 0.0, True
        m.state = "MOVING"
        m.event = EVT_2(m)
        return
    m.u = 0.5  # POSITION SET: it moved, so tile center effects apply
    if TCE_1(m, by_position_set=True) == "gone":
        return
    FTC_1(m)


def EVT_5(m: Model) -> None:
    """Center event: tile center effects, then the front tile check."""
    m.u = 0.5
    if TCE_1(m, by_position_set=False) == "continue":
        FTC_1(m)


def EVT_6(m: Model) -> bool:
    """Dig or push event: re-check the front tile. True if the event goes on."""
    needed = "DIGGABLE" if m.state == "DIGGING" else "PUSHABLE"
    if m.front_class() != needed:
        FTC_1(m)
        return False
    return True


# -------------------------------------------------------- front tile check

def FTC_1(m: Model) -> None:
    cls = m.front_class()
    if m.grenade and cls != "WALKABLE":
        GRN_explode(m, m.tile)
        return
    if cls == "WALKABLE":
        m.state, m.event = "MOVING", EVT_2(m)
    elif cls == "DIGGABLE":
        m.state, m.event = "DIGGING", ("dig", DIG_INTERVAL)
    elif cls == "PUSHABLE":
        m.state, m.event = "PUSHING", ("push", PUSH_TIME)
    elif cls == "SWITCH":
        m.changes.add(("switch",))
        m.state, m.event = "STOPPED", None
    else:
        m.state, m.event = "STOPPED", None


# ---------------------------------------------------------------- commands

def CMD_1(m: Model, new_facing) -> bool:
    """True if the move command is ignored."""
    return new_facing == m.facing and m.state != "STOPPED"


def CMD_2(m: Model) -> None:
    """End the movement event at the command time (no time has passed)."""
    if m.state == "DIGGING" and CLASS_OF[m.world["F"]] == "DIGGABLE":
        m.damage_front(m.dig_power() * m.case.progress)
    m.event = None


def CMD_3(m: Model) -> None:
    m.state = "STOPPED"


def CMD_4(m: Model, new_facing) -> None:
    turn = new_facing not in (m.facing, REVERSE[m.facing])
    if turn and m.u != 0.5:
        m.u = 0.5  # POSITION SET that moves the actor
        if TCE_1(m, by_position_set=True) == "gone":
            return
    if new_facing == REVERSE[m.facing]:
        m.u = 1.0 - m.u
    m.facing = new_facing
    if m.u == 0.5:
        FTC_1(m)
    else:
        m.state, m.event = "MOVING", EVT_2(m)


# ------------------------------------------------------- digging, pushing

def DIG_1_and_2(m: Model) -> None:
    if m.damage_front(m.dig_power()):
        m.state, m.event = "MOVING", EVT_2(m)
    else:
        m.event = ("dig", DIG_INTERVAL)


PUSH_DESTINATION = {
    "free": "P", "pickup": "P", "landmine": "P",
    "tele_exit_free": "T3x_f", "tele_fallback": "T3x_p",
}


def PSH_1_to_4(m: Model) -> None:
    target = m.case.push_target
    destination = PUSH_DESTINATION.get(target)  # PSH-2 and TEL-3; None: PSH-3
    if destination is None:
        m.state, m.event = "STOPPED", None
        return
    m.changes.add(("object", "F", destination))
    if target == "pickup":
        m.changes.add(("pickup_removed", "P"))
    elif target == "landmine":
        m.changes.add(("landmine", "P"))
    m.world["F"] = "empty"
    EVT_4(m)


# --------------------------------------------------- tile center effects

def TCE_1(m: Model, by_position_set: bool) -> str:
    """Effects at the tile center. Returns "continue", "teleported" or "gone"."""
    if not m.entered or m.tile != "A":  # TCE-2: only content present at entry
        return "continue"
    if m.content == "pickup":
        if m.grenade:
            GRN_explode(m, "A")
            return "gone"
        m.changes.add(("pickup_removed", "A"))
        m.content = "empty"
    elif m.content == "landmine_old" and not m.grenade:
        m.changes.add(("landmine", "A"))
    elif m.content == "tele_old" and not by_position_set:
        return TEL_1(m)
    return "continue"


def TEL_1(m: Model) -> str:
    others = []
    if m.case.tele_dest not in (None, "no_other"):
        others.append("T2")
    if m.case.front == "teleport":
        others.append("F")
    if not others:
        return "continue"
    m.tile, m.u, m.entered = others[0], 0.5, False
    FTC_1(m)
    return "gone" if m.gone else "teleported"


# --------------------------------------------------------- bombs, grenades

def BMB_1(m: Model) -> None:
    """BMB-1 and CMD-5: the bomb goes into the current tile (GEN-5); the state
    does not change."""
    if m.case.actor != "player":
        return  # only players place bombs
    if m.content in ("bomb_under", "landmine_old", "landmine_new"):
        return  # engine rule outside the spec: one bomb per tile
    m.step_time = T0 + BOMB_PLACEMENT_DELAY
    if m.content in ("tele_old", "tele_new"):  # TEL-3
        exit_label = {"free": "T4x_UP", "fallback": "T4x_RIGHT"}.get(m.case.place_exit)
        if exit_label is None:
            m.changes.add(("bomb_cancelled",))  # the owner keeps the bomb
            return
        m.changes.add(("bomb_placed", exit_label))
    else:
        m.changes.add(("bomb_placed", "A"))
    m.changes.add(("inventory", ((BombType.SMALL_BOMB, 0),)))


def GRN_explode(m: Model, label: str) -> None:
    """GRN-2 (and GRN-4 at a pickup): the grenade explodes instead."""
    m.changes.add(("grenade_exploded", label))
    m.gone = True


# ------------------------------------------------------------------- step

def predict(case: Case) -> dict:
    m = Model(case)
    if case.input == "fire":
        m.step_time = T0 + m.event[1]
        if m.state == "MOVING":
            # "arriving": a command at the center time was queued first (EVT-3).
            if m.u < 0.5 or case.pos == "arriving":
                EVT_5(m)
            else:
                EVT_4(m)
        elif EVT_6(m):
            if m.state == "DIGGING":
                DIG_1_and_2(m)
            else:
                PSH_1_to_4(m)
    elif case.input == "place":
        BMB_1(m)
    elif not m.grenade:  # GRN-1: grenades get no commands
        new_facing = None if case.input == "stop" else case.new_facing
        if new_facing is None or not CMD_1(m, new_facing):
            CMD_2(m)
            if new_facing is None:
                CMD_3(m)
            else:
                CMD_4(m, new_facing)
    if case.input == "place" and m.event is not None:
        # The event is unchanged: express its remaining time from the step time.
        kind, duration = m.event
        m.event = (kind, duration - (m.step_time - T0))
    return m.outcome()
