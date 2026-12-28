from __future__ import annotations

import unittest

from common.bomb_dictionary import FLAME_SPREAD_INTERVAL
from game_engine.agent_state import Action
from game_engine.entities import (
    Bomb, BombType, Direction, DynamicEntity, EntityState, EntityType, Player, Tile,
)
from game_engine.events.event import Event, ResolveFlags
from game_engine.game_engine import GameEngine
from game_engine.input_queue import InputCommand
from game_engine.monster_controller import MonsterController

START = 1000.0
ACTIONS = {Direction.LEFT: Action.LEFT, Direction.RIGHT: Action.RIGHT}
PHASES = 100


class GrenadeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.engine = GameEngine(30, 3)
        for x in range(30):
            for y in (0, 2):
                self.engine.set_tile(x, y, Tile.create_concrete())
        self.player = Player(x=2.5, y=1.5, speed=3)
        self.engine.players.append(self.player)

    def run_until(self, until: float) -> None:
        queue = self.engine.event_resolver.queue
        while (at := queue.get_next_trigger_time()) is not None and at <= until:
            event = queue.pop_next()
            self.engine.resolve(event.target, event, ResolveFlags())

    def walk(self, actor: DynamicEntity, direction: Direction, at: float = START) -> None:
        self.engine.schedule_event(Event(
            trigger_at=at, event_type="command",
            target=InputCommand(actor, ACTIONS[direction], at, direction=direction)))

    def fire(self, actor: DynamicEntity, weapon: BombType, direction: Direction, at: float) -> None:
        self.run_until(at)
        x, y = self.engine.movement.current_tile(actor)
        self.engine.plant_bomb(Bomb(x=x, y=y, bomb_type=weapon, placed_at=at,
                                    owner_id=actor.id, direction=direction))

    def add_monster(self, x: float, speed: float = 2.5) -> DynamicEntity:
        monster = DynamicEntity(x=x, y=1.5, speed=speed, entity_type=EntityType.GRENADEMONSTER)
        self.engine.monsters.append(monster)
        return monster

    def grenades(self) -> list[DynamicEntity]:
        return [m for m in self.engine.monsters if m.entity_type == EntityType.GRENADE]

    def test_grenade_always_hits_an_approaching_monster(self) -> None:
        for phase in range(PHASES):
            with self.subTest(phase=phase):
                self.reset()
                monster = self.add_monster(12.5)
                self.walk(monster, Direction.LEFT)
                at = START + 0.1 + phase / PHASES * 0.4
                self.fire(self.player, BombType.GRENADE, Direction.RIGHT, at)
                self.run_until(at + 1)
                self.assertEqual(monster.health, 65)
                self.assertEqual(self.player.health, 100)

    def test_player_walking_towards_a_grenade_is_always_hit_once(self) -> None:
        for phase in range(PHASES):
            with self.subTest(phase=phase):
                self.reset()
                thrower = self.add_monster(25.5)
                self.walk(self.player, Direction.RIGHT)
                at = START + 0.1 + phase / PHASES * 0.4
                self.fire(thrower, BombType.GRENADE, Direction.LEFT, at)
                self.run_until(at + 1)
                self.assertEqual(self.player.health, 65)
                self.assertEqual(self.grenades(), [])

    def test_thrower_walking_forward_is_never_hit(self) -> None:
        for speed in (3, 12):
            for phase in range(PHASES):
                with self.subTest(speed=speed, phase=phase):
                    self.reset()
                    self.player.speed = speed
                    self.walk(self.player, Direction.RIGHT)
                    at = START + 1 / speed * (1 + phase / PHASES)
                    self.fire(self.player, BombType.GRENADE, Direction.RIGHT, at)
                    self.run_until(at + 0.6)
                    self.assertEqual(self.player.health, 100)

    def test_other_player_next_to_the_thrower_is_hit(self) -> None:
        other = Player(x=3.5, y=1.5)
        self.engine.players.append(other)
        self.fire(self.player, BombType.GRENADE, Direction.RIGHT, START)
        self.run_until(START + 1)
        self.assertEqual(other.health, 65)

    def test_teleported_grenade_can_hit_the_thrower(self) -> None:
        for x in (0, 10):
            self.engine.set_tile(x, 1, Tile.create_tunnel())
            self.engine.teleports.append((x, 1))
        self.fire(self.player, BombType.GRENADE, Direction.RIGHT, START)
        self.run_until(START + 1)
        self.assertEqual(self.player.health, 65)

    def test_extinguisher_defuses_grenades_in_flight(self) -> None:
        for phase in range(PHASES):
            with self.subTest(phase=phase):
                self.reset()
                thrower = self.add_monster(25.5)
                self.fire(thrower, BombType.GRENADE, Direction.LEFT, START)
                # The grenade is 2-12 tiles away when the extinguisher is used
                at = START + 0.4 + phase / PHASES * 0.3
                self.fire(self.player, BombType.FIRE_EXTINGUISHER, Direction.RIGHT, at)
                self.run_until(at + 2 * FLAME_SPREAD_INTERVAL * 10)
                self.assertEqual(self.grenades(), [])
                self.run_until(at + 2)
                self.assertEqual(self.player.health, 100)
                self.assertEqual(self.engine.explosions.max(initial=0, where=self.engine.explosions != 4), 0)

    def test_extinguisher_smoke_does_not_affect_players_or_monsters(self) -> None:
        monster = self.add_monster(8.5)
        self.walk(monster, Direction.LEFT)
        self.fire(self.player, BombType.FIRE_EXTINGUISHER, Direction.RIGHT, START + 0.1)
        self.run_until(START + 1)
        self.assertEqual(monster.health, 100)
        self.assertLess(monster.x, 8)

    def test_grenade_monster_throws(self) -> None:
        monster = self.add_monster(12.5)
        monster.direction = Direction.LEFT
        MonsterController(monster, self.engine)._execute_action(Action.FIRE)
        self.engine.process_inputs()
        placed_at = self.engine.bombs[0].placed_at if self.engine.bombs else 0
        self.run_until(placed_at)
        self.assertEqual(len(self.grenades()), 1)
        self.run_until(placed_at + 1)
        self.assertEqual(self.player.health, 65)
        self.assertEqual(monster.health, 100)

    def test_dead_monster_does_not_throw(self) -> None:
        monster = self.add_monster(12.5)
        monster.direction = Direction.LEFT
        MonsterController(monster, self.engine)._execute_action(Action.FIRE)
        monster.state = EntityState.DEAD
        self.engine.process_inputs()
        self.assertEqual(self.engine.bombs, [])


if __name__ == "__main__":
    unittest.main()
