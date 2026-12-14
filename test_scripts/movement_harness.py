"""Deterministic harness for movement tests.

- Fake clock: ``Clock.now`` is patched to the world's ``now``.
- ASCII maps build the engine's tiles, actors, pickups and bombs.
- Events are stepped manually in queue order; no resolver thread runs.

Map characters:
    .  empty            #  concrete (hard)     d  dirt (10 health)
    B  boulder          T  teleport            S  switch
    P/Q  player         M  monster (furryman)  $  treasure pickup
    L  landmine         o  small bomb (never explodes on its own here)
"""

from __future__ import annotations

import heapq

from typing import Dict, List, Optional, Tuple
from uuid import uuid4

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
from game_engine.entities.tile import Tile
from game_engine.entities.treasure import Treasure, TreasureType
from game_engine.events.event import ResolveFlags
from game_engine.game_engine import GameEngine
from game_engine.input_queue import InputCommand

from test_scripts import movement_invariants as inv

ACTION_DIRECTION = {
    Action.UP: Direction.UP,
    Action.DOWN: Direction.DOWN,
    Action.LEFT: Direction.LEFT,
    Action.RIGHT: Direction.RIGHT,
}

TILE_FACTORIES = {
    "#": Tile.create_concrete,
    "d": Tile.create_dirt,
    "B": Tile.create_boulder,
    "T": Tile.create_tunnel,
    "S": Tile.create_switch,
}

MOVEMENT_EVENT_TYPES = ("boundary", "center", "dig", "push")


class World:
    def __init__(self, monkeypatch, rows: List[str], speed: float = 1.0, dig_power: int = 5,
                 check: bool = True):
        self.now = 0.0
        self.check = check  # run the invariant checker after every step
        self.block_times: Dict[Tuple[int, int], float] = {}
        monkeypatch.setattr(Clock, "now", staticmethod(lambda: self.now))
        height, width = len(rows), len(rows[0])
        self.engine = GameEngine(width=width, height=height)
        self.actors: Dict[str, DynamicEntity] = {}
        for y, row in enumerate(rows):
            for x, ch in enumerate(row):
                tile = TILE_FACTORIES.get(ch, Tile.create_empty)()
                self.engine.tiles[y][x] = tile
                if tile.is_teleport():
                    self.engine.teleports.append((x, y))
                if ch in "PQ":
                    player = Player(
                        x=x + 0.5, y=y + 0.5, direction=Direction.RIGHT,
                        state=EntityState.IDLE, speed=speed, name=ch,
                        dig_power=dig_power,
                    )
                    self.engine.players.append(player)
                    self.actors[ch] = player
                elif ch == "M":
                    monster = DynamicEntity.create_monster(
                        EntityType.FURRYMAN, x + 0.5, y + 0.5, Direction.RIGHT
                    )
                    monster.state = EntityState.IDLE
                    monster.speed = speed
                    self.engine.monsters.append(monster)
                    self.actors[ch] = monster
                elif ch == "$":
                    self.engine.pickups[y][x] = Treasure.create(
                        x, y, TreasureType.GOLD_COINS
                    )
                elif ch == "L":
                    self.engine.bombs.append(
                        Bomb(x=x, y=y, bomb_type=BombType.LANDMINE, placed_at=-1.0, owner_id=uuid4())
                    )
                elif ch == "o":
                    self.engine.bombs.append(
                        Bomb(x=x, y=y, bomb_type=BombType.SMALL_BOMB, placed_at=-1.0, owner_id=uuid4())
                    )

    # --- driving -----------------------------------------------------------

    @property
    def queue(self):
        return self.engine.event_resolver.queue

    def run_until(self, t: float) -> None:
        """Resolve every queued event with trigger time <= t, in queue order."""
        while True:
            event = self.queue.peek_next()
            if event is None or event.trigger_at > t:
                break
            self.step()
        self.now = t

    def step(self) -> None:
        """Resolve the next queued event, with the invariant checker on."""
        event = self.queue.pop_next()
        self.now = event.trigger_at
        actors = [*self.engine.players, *self.engine.monsters]
        world_before = inv.snap_world(self.engine)
        before = {id(a): inv.snap_actor(self.engine, a) for a in actors}
        self.engine.resolve(event.target, event, ResolveFlags())
        if not self.check:
            return
        violations = []
        for actor in actors:
            step = _step_for(event, actor)
            violations += inv.all_violations(
                self.engine, actor, before[id(actor)], inv.snap_actor(self.engine, actor),
                step, world_before, self.block_times)
        assert not violations, f"invariants failed at t={self.now}: {violations}"

    def set_tile(self, x: int, y: int, tile: Tile) -> None:
        """World change: put a tile, and record when the place became blocked (INV-7)."""
        self.engine.set_tile(x, y, tile)
        if tile.solid:
            self.block_times[(x, y)] = self.now

    def run_before(self, t: float) -> None:
        """Resolve every queued event with trigger time < t."""
        while True:
            event = self.queue.peek_next()
            if event is None or event.trigger_at >= t:
                break
            self.step()
        self.now = t

    def command(self, actor: DynamicEntity, action: Action, at: float,
                first: bool = False) -> None:
        """Send a command at time `at`.

        By default every event due up to `at` resolves first. With first=True
        the command is queued ahead of the events at exactly `at`: the other
        queue order for simultaneous events (EVT-3).
        """
        if first:
            self.run_before(at)
        else:
            self.run_until(at)
        self.engine.input_queue.submit(
            InputCommand(
                entity=actor, action=action, timestamp=at,
                direction=ACTION_DIRECTION.get(action),
            )
        )
        self.engine.process_inputs()
        if first:
            self._queue_first("command")
        self.run_until(at)

    def change_at(self, at: float, change, first: bool = False) -> None:
        """Apply a world change at time `at`, after (or with first=True before)
        the events due at exactly `at`."""
        if first:
            self.run_before(at)
        else:
            self.run_until(at)
        change()

    def _queue_first(self, event_type: str) -> None:
        for event in self.queue._events:
            if event.event_type == event_type and event.id in self.queue._event_map:
                event.seq = -1
        heapq.heapify(self.queue._events)

    # --- inspection ----------------------------------------------------------

    def movement_events(self, actor: DynamicEntity):
        return [
            e for e in self.queue.get_events_by_target(actor)
            if e.event_type in MOVEMENT_EVENT_TYPES
        ]

    def movement_event(self, actor: DynamicEntity):
        events = self.movement_events(actor)
        assert len(events) <= 1, f"more than one movement event: {events}"
        return events[0] if events else None

    def current_tile(self, actor: DynamicEntity) -> Tuple[int, int]:
        return self.engine.movement.current_tile(actor)

    def tile(self, x: int, y: int) -> Tile:
        return self.engine.tiles[y][x]

    def bomb_at(self, x: int, y: int) -> Optional[Bomb]:
        for bomb in self.engine.bombs:
            if bomb.x == x and bomb.y == y:
                return bomb
        return None


def _step_for(event, actor: DynamicEntity) -> "inv.Step":
    """Describe a resolved event from one actor's point of view."""
    target = event.target
    if event.event_type == "command" and target.entity is actor:
        return inv.Step("command", event.trigger_at, action=target.action,
                        direction=target.direction)
    if event.event_type in MOVEMENT_EVENT_TYPES and target is actor:
        return inv.Step("event", event.trigger_at, event_kind=event.event_type)
    if event.event_type == "plant" and target.owner_id == actor.id:
        return inv.Step("place", event.trigger_at)
    return inv.Step("other", event.trigger_at)
