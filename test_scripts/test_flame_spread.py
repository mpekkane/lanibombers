from __future__ import annotations

import itertools
import random
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np

from common.bomb_dictionary import BombState, FLAME_SPREAD_INTERVAL
from game_engine import game_engine as engine_module
from game_engine.agent_state import Action
from game_engine.engine_utils import flood_fill
from game_engine.entities import (
    Bomb, BombType, Direction, DynamicEntity, EntityState, EntityType, Player, Tile,
)
from game_engine.events.event import Event, ResolveFlags
from game_engine.flame_spread import calculate_flame_rings, open_area_size
from game_engine.game_engine import GameEngine
from game_engine.input_queue import InputCommand
from game_engine.render_state import ExplosionVisual

START = 1000.0


def tunnel(length: int) -> np.ndarray:
    grid = np.zeros((3, length), dtype=bool)
    grid[1, 1:-1] = True
    return grid


def total(rings) -> int:
    return sum(int(ring.sum()) for ring in rings)


class FlameRingTests(unittest.TestCase):
    def test_open_area_matches_the_plain_flood_fill(self) -> None:
        grid = np.ones((41, 41), dtype=bool)
        rings = calculate_flame_rings(grid, (20, 20), 10)
        self.assertEqual(len(rings), 11)
        self.assertEqual(open_area_size(10), 221)
        np.testing.assert_array_equal(np.any(rings, axis=0), flood_fill(grid, (20, 20), 10))

    def test_open_area_cone_keeps_its_shape_in_every_direction(self) -> None:
        grid = np.ones((41, 41), dtype=bool)
        ys, xs = np.mgrid[:41, :41] - 20
        for direction, ahead, side in (
            (Direction.RIGHT, xs, ys), (Direction.LEFT, -xs, ys),
            (Direction.DOWN, ys, xs), (Direction.UP, -ys, xs),
        ):
            rings = calculate_flame_rings(grid, (20, 20), 10, direction)
            expected = (abs(side) <= ahead - 1) & (ahead - 1 + abs(side) <= 10)
            np.testing.assert_array_equal(np.any(rings, axis=0), expected)
            self.assertEqual(total(rings), 61)

    def test_every_second_blocked_tile_extends_the_flame(self) -> None:
        # Barrel: 21 tiles fit, 200 do not. Cone: 11 fit, 50 do not.
        rings = calculate_flame_rings(tunnel(201), (100, 1), 10)
        self.assertEqual(total(rings), 21 + 100)
        rings = calculate_flame_rings(tunnel(201), (1, 1), 10, Direction.RIGHT)
        self.assertEqual(total(rings), 11 + 25)

    def test_last_ring_is_a_random_subset(self) -> None:
        grid = np.ones((41, 41), dtype=bool)
        grid[20, 24] = grid[20, 25] = False  # few blocked tiles: partial extra ring
        filled = int(flood_fill(grid, (20, 20), 10).sum())
        runs = [
            calculate_flame_rings(grid, (20, 20), 10, rng=random.Random(seed))
            for seed in range(5)
        ]
        self.assertEqual({total(rings) for rings in runs}, {filled + (221 - filled) // 2})
        self.assertEqual({len(rings) for rings in runs}, {12})
        self.assertGreater(len({rings[-1].tobytes() for rings in runs}), 1)

    def test_cone_turns_corners_without_a_pause_and_never_backfires(self) -> None:
        grid = np.zeros((40, 12), dtype=bool)
        grid[1, 1:7] = True   # shooter at x=3, open tiles behind them
        grid[1:39, 6] = True
        rings = calculate_flame_rings(grid, (3, 1), 10, Direction.RIGHT)
        burnt = np.any(rings, axis=0)
        self.assertTrue(all(ring.any() for ring in rings))
        self.assertTrue(burnt[30, 6])
        self.assertFalse(burnt[1, 1:4].any())
        self.assertEqual(total(rings), sum(ring.any() for ring in rings))

    def test_flame_can_loop_back_to_the_origin_but_not_step_back(self) -> None:
        grid = np.zeros((9, 12), dtype=bool)
        grid[1:7, 1:9] = True
        grid[2:6, 2:8] = False  # a ring corridor of 24 tiles
        rings = calculate_flame_rings(grid, (3, 1), 10, Direction.RIGHT)
        self.assertEqual(len(rings), 24)
        self.assertTrue(rings[-1][1, 3])

    def test_no_late_flames_beside_the_shooter(self) -> None:
        grid = np.zeros((5, 60), dtype=bool)
        grid[1:4, 1:59] = True
        rings = calculate_flame_rings(grid, (5, 2), 10, Direction.RIGHT)
        self.assertFalse(np.any(rings, axis=0)[:, :6].any())
        self.assertGreater(len(rings), 11)

    def test_sealed_room_and_blocked_start(self) -> None:
        grid = np.zeros((7, 7), dtype=bool)
        grid[2:5, 2:5] = True
        self.assertEqual(total(calculate_flame_rings(grid, (3, 3), 10)), 9)
        self.assertEqual(calculate_flame_rings(grid, (4, 3), 10, Direction.RIGHT), [])
        self.assertEqual(calculate_flame_rings(grid, (6, 3), 10, Direction.RIGHT), [])

    def test_random_maps_never_burn_a_tile_twice_or_a_wall(self) -> None:
        rng = np.random.default_rng(1)
        for i in range(200):
            grid = rng.random((25, 25)) < 0.65
            grid[12, 12] = True
            direction = [None, *Direction][i % 5]
            rings = calculate_flame_rings(grid, (12, 12), 10, direction)
            if rings:
                self.assertLessEqual(np.sum(rings, axis=0).max(), 1)
                self.assertFalse((np.any(rings, axis=0) & ~grid).any())


class FlameEngineTests(unittest.TestCase):
    def make(self, bomb_type: BombType, x: int = 1) -> tuple[GameEngine, Bomb]:
        engine = GameEngine(60, 3)
        for y in (0, 2):
            for col in range(60):
                engine.set_tile(col, y, Tile.create_concrete())
        bomb = Bomb(x=x, y=1, bomb_type=bomb_type, placed_at=START, owner_id=uuid4(),
                    direction=Direction.RIGHT)
        engine.bombs.append(bomb)
        engine.schedule_event(Event(trigger_at=START, target=bomb, event_type="explode"))
        return engine, bomb

    def run_until(self, engine: GameEngine, until: float) -> None:
        queue = engine.event_resolver.queue
        while (at := queue.get_next_trigger_time()) is not None and at <= until:
            event = queue.pop_next()
            engine.resolve(event.target, event, ResolveFlags())

    def test_rings_burn_at_fixed_intervals(self) -> None:
        engine, bomb = self.make(BombType.FLAMETHROWER)
        for ring in range(4):
            self.run_until(engine, START + (ring + 0.01) * FLAME_SPREAD_INTERVAL)
            burning = np.argwhere(engine.get_render_state(START).explosions)
            self.assertEqual(burning.tolist(), [[1, 2 + ring]])
        self.assertNotIn(bomb, engine.bombs)

    def test_flame_hits_a_player_running_with_it_only_once(self) -> None:
        for bomb_type, damage, arrival in (
            (BombType.FLAME_BARREL, 50, 3), (BombType.FLAMETHROWER, 35, 2)
        ):
            engine, _ = self.make(bomb_type)
            player = Player(x=4.5, y=1.5, state=EntityState.IDLE)
            engine.players.append(player)
            for ring in range(20):
                self.run_until(engine, START + (ring + 0.01) * FLAME_SPREAD_INTERVAL)
                if ring >= arrival:  # stay on the burning ring
                    player.x += 1
                    engine.movement.forget(player)
            self.assertEqual(player.health, 100 - damage)

    def test_walking_against_the_flame_always_hits_exactly_once(self) -> None:
        cases = itertools.product((FLAME_SPREAD_INTERVAL, 1 / 6), (3, 12), range(24), (False, True))
        for interval, speed, phase, monster in cases:
            with self.subTest(interval=interval, speed=speed, phase=phase, monster=monster), \
                    patch.object(engine_module, "FLAME_SPREAD_INTERVAL", interval):
                engine, _ = self.make(BombType.FLAMETHROWER)
                if monster:
                    actor = DynamicEntity(
                        x=20.5, y=1.5, speed=speed, entity_type=EntityType.SLIME)
                    engine.monsters.append(actor)
                else:
                    actor = Player(x=20.5, y=1.5, speed=speed)
                    engine.players.append(actor)
                engine.schedule_event(Event(
                    trigger_at=START - 1 / speed + phase / 24 / speed,
                    target=InputCommand(actor, Action.LEFT, START, direction=Direction.LEFT),
                    event_type="command"))
                self.run_until(engine, START + 8)
                self.assertLess(actor.x, 10)
                self.assertEqual(actor.health, 65)

    def test_tile_is_safe_after_the_ring_has_burnt_out(self) -> None:
        engine, _ = self.make(BombType.FLAMETHROWER)
        player = Player(x=1.5, y=1.5, speed=3)  # follows its own flame, slower
        engine.players.append(player)
        engine.schedule_event(Event(
            trigger_at=START + 0.1, target=InputCommand(player, Action.RIGHT, START, direction=Direction.RIGHT),
            event_type="command"))
        self.run_until(engine, START + 8)
        self.assertGreater(player.x, 10)
        self.assertEqual(player.health, 100)

    def test_shooter_walking_forward_is_never_hit_by_their_own_flame(self) -> None:
        for speed in (3, 12):
            for offset in range(10):
                with self.subTest(speed=speed, offset=offset):
                    engine, bomb = self.make(BombType.FLAMETHROWER)
                    shooter = Player(id=bomb.owner_id, x=1.5 + offset / 20, y=1.5, speed=speed)
                    engine.players.append(shooter)
                    engine.schedule_event(Event(
                        trigger_at=START,
                        target=InputCommand(shooter, Action.RIGHT, START, direction=Direction.RIGHT),
                        event_type="command"))
                    self.run_until(engine, START + 3)
                    self.assertGreater(shooter.x, 5)
                    self.assertEqual(shooter.health, 100)

    def test_shooter_is_burnt_when_the_flame_loops_back(self) -> None:
        def corridor_loop(moving: bool) -> Player:
            engine = GameEngine(12, 9)
            for y in range(9):
                for x in range(12):
                    if not (1 <= x <= 8 and 1 <= y <= 6) or (2 <= x <= 7 and 2 <= y <= 5):
                        engine.set_tile(x, y, Tile.create_concrete())
            shooter = Player(x=3.5, y=1.5, speed=3)
            engine.players.append(shooter)
            bomb = Bomb(x=3, y=1, bomb_type=BombType.FLAMETHROWER, placed_at=START,
                        owner_id=shooter.id, direction=Direction.RIGHT)
            engine.schedule_event(Event(trigger_at=START, target=bomb, event_type="explode"))
            if moving:  # walk back, head-on into the returning flame
                engine.schedule_event(Event(
                    trigger_at=START + 0.05,
                    target=InputCommand(shooter, Action.LEFT, START, direction=Direction.LEFT),
                    event_type="command"))
            self.run_until(engine, START + 6)
            return shooter

        self.assertEqual(corridor_loop(moving=False).health, 65)
        self.assertEqual(corridor_loop(moving=True).health, 65)

    def test_other_players_ahead_are_not_spared(self) -> None:
        engine, _ = self.make(BombType.FLAMETHROWER)
        other = Player(x=2.5, y=1.5, state=EntityState.IDLE)
        engine.players.append(other)
        self.run_until(engine, START)
        self.assertEqual(other.health, 65)

    def test_separate_flames_each_hit(self) -> None:
        engine, _ = self.make(BombType.FLAMETHROWER)
        second = Bomb(x=1, y=1, bomb_type=BombType.FLAMETHROWER, placed_at=START, owner_id=uuid4(),
                      direction=Direction.RIGHT)
        engine.schedule_event(Event(trigger_at=START, target=second, event_type="explode"))
        player = Player(x=4.5, y=1.5, state=EntityState.IDLE)
        engine.players.append(player)
        self.run_until(engine, START + 5)
        self.assertEqual(player.health, 30)

    def test_bomb_triggers_when_the_flame_arrives(self) -> None:
        engine, _ = self.make(BombType.FLAMETHROWER)
        bomb = Bomb(x=8, y=1, bomb_type=BombType.BIG_BOMB, placed_at=START, owner_id=uuid4())
        engine.bombs.append(bomb)
        arrival = START + 6 * FLAME_SPREAD_INTERVAL
        self.run_until(engine, arrival - 0.01)
        self.assertIn(bomb, engine.bombs)
        self.run_until(engine, arrival + 0.05)
        self.assertNotIn(bomb, engine.bombs)

    def test_extinguisher_defuses_on_arrival_and_does_no_damage(self) -> None:
        engine, _ = self.make(BombType.FIRE_EXTINGUISHER)
        bomb = Bomb(x=8, y=1, bomb_type=BombType.BIG_BOMB, placed_at=START, owner_id=uuid4())
        engine.bombs.append(bomb)
        player = Player(x=4.5, y=1.5, state=EntityState.IDLE)
        engine.players.append(player)
        arrival = START + 6 * FLAME_SPREAD_INTERVAL
        self.run_until(engine, arrival - 0.01)
        self.assertEqual(bomb.state, BombState.ACTIVE)
        self.run_until(engine, arrival + 0.01)
        self.assertEqual(bomb.state, BombState.DEFUSED)
        self.assertEqual(player.health, 100)
        self.assertEqual(engine.explosions.max(), ExplosionVisual.EXTINGUISHER)


if __name__ == "__main__":
    unittest.main()
