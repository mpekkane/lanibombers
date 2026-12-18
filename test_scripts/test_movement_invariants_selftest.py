"""Checker self-test: every invariant catches at least one deliberately broken state.

(Test plan: Coverage and exit criteria, "Checker self-test".)
"""

from dataclasses import replace
from uuid import uuid4

from game_engine.agent_state import Action
from game_engine.entities.bomb import Bomb, BombType
from game_engine.entities.dynamic_entity import Direction, EntityState
from game_engine.entities.tile import Tile
from game_engine.entities.treasure import Treasure, TreasureType
from game_engine.events.event import Event, MoveEvent

from test_scripts import movement_cases as mc
from test_scripts import movement_invariants as inv


def world(state="STOPPED", pos="center", actor="player", content="empty", front="empty",
          entered=True):
    progress = 0.5 if state == "DIGGING" else None
    case = mc.Case(actor, Direction.RIGHT, state, pos, progress, "stop", entered, content,
                   front, front)
    return mc.build(case, "empty")


def ids(violations):
    return {v.split()[0] for v in violations}


def transition(b, mutate, step, world_before=None):
    """Snapshot, apply a broken change, and run the transition checks."""
    before = inv.snap_actor(b.engine, b.actor)
    world_before = world_before or inv.snap_world(b.engine)
    mutate()
    after = inv.snap_actor(b.engine, b.actor)
    return ids(inv.transition_violations(b.engine, b.actor, before, after, step, world_before))


# ------------------------------------------------------------- state checks

def test_inv1_invalid_state():
    b = world()
    b.actor.state = 7
    assert "INV-1" in ids(inv.state_violations(b.engine, b.actor))


def test_inv2_stopped_off_the_center_line():
    b = world()
    b.actor.y += 0.1
    assert "INV-2" in ids(inv.state_violations(b.engine, b.actor))


def test_inv3_digging_off_center():
    b = world(state="DIGGING", front="diggable")
    b.actor.x += 0.1
    assert "INV-3" in ids(inv.state_violations(b.engine, b.actor))


def test_inv4_position_outside_current_tile():
    b = world()
    b.actor.x += 1.0
    assert "INV-4" in ids(inv.state_violations(b.engine, b.actor))


def test_inv5_two_movement_events():
    b = world(state="MOVING", pos="behind")
    event = b.engine.movement._events[b.actor.id]
    b.engine.event_resolver.schedule_event(replace(event, id=uuid4()))
    assert "INV-5" in ids(inv.state_violations(b.engine, b.actor))


def test_inv5_stopped_with_an_event():
    b = world(state="MOVING", pos="behind")
    b.actor.state = EntityState.IDLE
    assert "INV-5" in ids(inv.state_violations(b.engine, b.actor))


def test_inv6_event_direction_differs_from_facing():
    b = world(state="MOVING", pos="behind")
    b.engine.movement._events[b.actor.id].direction = Direction.UP
    assert "INV-6" in ids(inv.state_violations(b.engine, b.actor))


def test_inv7_tile_blocked_before_entry():
    b = world(content="bomb_under")
    for bomb in b.engine.bombs:
        bomb.placed_at = mc.ENTERED_AT - 1
    assert "INV-7" in ids(inv.state_violations(b.engine, b.actor))


def test_inv8_teleport_with_pickup_landmine_or_bomb():
    for put in ("pickup", "landmine", "bomb"):
        b = world(front="teleport")
        x, y = b.engine.movement.front_tile(b.actor)
        if put == "pickup":
            b.engine.pickups[y][x] = Treasure.create(x, y, TreasureType.GOLD_COINS)
        else:
            kind = BombType.LANDMINE if put == "landmine" else BombType.SMALL_BOMB
            b.engine.bombs.append(Bomb(x=x, y=y, bomb_type=kind, placed_at=0, owner_id=uuid4()))
        assert "INV-8" in ids(inv.world_violations(b.engine)), put


def test_inv20_grenade_not_moving():
    b = world(state="MOVING", pos="behind", actor="grenade")
    b.actor.state = EntityState.IDLE
    assert "INV-20" in ids(inv.state_violations(b.engine, b.actor))


# -------------------------------------------------------- transition checks

def command(direction=Direction.RIGHT, action=Action.RIGHT):
    return inv.Step("command", mc.T0, action=action, direction=direction)


def test_inv9_tile_changed_by_a_command():
    b = world()
    found = transition(b, lambda: b.engine.movement._tiles.__setitem__(b.actor.id, (0, 0)),
                       command())
    assert "INV-9" in found


def test_inv10_turn_moves_off_center():
    b = world(state="MOVING", pos="behind")

    def mutate():
        b.actor.x += 0.1

    assert "INV-10" in transition(b, mutate, command(Direction.UP, Action.UP))


def test_inv11_digging_with_walkable_front():
    b = world()
    assert "INV-11" in transition(b, lambda: setattr(b.actor, "state", EntityState.DIG),
                                  command())


def test_inv12_move_event_at_wrong_time():
    b = world()

    def mutate():
        a = b.actor
        a.state = EntityState.WALK
        b.engine.movement._set_event(a, MoveEvent(
            trigger_at=mc.T0 + 9, target=a, event_type="boundary", created_at=mc.T0,
            created_by=a.id, direction=a.direction, start=(a.x, a.y), end=(a.x + 0.5, a.y)))

    assert "INV-12" in transition(b, mutate, command())


def test_inv13_repeated_command_changes_event():
    b = world(state="MOVING", pos="behind")

    def mutate():
        event = b.engine.movement._events[b.actor.id]
        b.engine.movement._set_event(b.actor, replace(event, id=uuid4(), trigger_at=99.0))

    assert "INV-13" in transition(b, mutate, command())


def test_inv14_boulder_pushed_into_occupied_tile():
    b = world(front="occupied")
    x, y = b.engine.movement.front_tile(b.actor)
    assert "INV-14" in transition(
        b, lambda: b.engine.set_tile(x, y, Tile.create_boulder()), inv.Step("event", mc.T0, event_kind="push"))


def test_inv15_dig_with_wrong_damage():
    b = world(state="DIGGING", front="diggable")
    x, y = b.engine.movement.front_tile(b.actor)

    def mutate():
        b.engine.tiles[y][x].health -= 1  # dig power is 4

    assert "INV-15" in transition(b, mutate, inv.Step("event", mc.T0, event_kind="dig"))


def test_inv16_teleport_changes_facing():
    b = world()

    def mutate():
        b.engine.movement._tiles[b.actor.id] = (0, 0)
        b.actor.direction = Direction.UP

    assert "INV-16" in transition(b, mutate, inv.Step("event", mc.T0, event_kind="center"))


def test_inv17_refused_placement_uses_a_bomb():
    b = world()
    assert "INV-17" in transition(
        b, lambda: setattr(b.actor, "inventory", [(BombType.SMALL_BOMB, 0)]), inv.Step("place", mc.T0))


def test_inv18_landmine_placed_after_entry_goes_off():
    b = world(content="landmine_new")
    mine = b.engine.bombs[0]
    assert "INV-18" in transition(
        b, lambda: b.engine.event_resolver.schedule_event(
            Event(trigger_at=mc.T0, target=mine, event_type="explode")),
        inv.Step("event", mc.T0, event_kind="center"))


def test_inv19_stopped_actor_starts_without_command():
    b = world()
    assert "INV-19" in transition(b, lambda: setattr(b.actor, "state", EntityState.WALK),
                                  inv.Step("other", mc.T0))
