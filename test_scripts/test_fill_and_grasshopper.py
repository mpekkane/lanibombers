from __future__ import annotations

import unittest
from uuid import uuid4

from game_engine.entities import Bomb, BombType, Pickup, Tile
from game_engine.entities.tile import TileType
from game_engine.events.event import Event, ResolveFlags
from game_engine.game_engine import GameEngine


def explode(engine: GameEngine, bomb: Bomb) -> None:
    engine.bombs.append(bomb)
    event = Event(trigger_at=100.0, target=bomb, event_type="explode")
    engine.resolve(bomb, event, ResolveFlags())


def make_bomb(bomb_type: BombType, x: int, y: int) -> Bomb:
    return Bomb(x=x, y=y, bomb_type=bomb_type, placed_at=99.0, owner_id=uuid4())


class FillTests(unittest.TestCase):
    def test_fill_skips_pickup_tiles_and_continues_behind_them(self) -> None:
        for bomb_type, filled in (
            (BombType.C4, TileType.C4), (BombType.URETHANE, TileType.URETHANE)
        ):
            with self.subTest(bomb_type=bomb_type):
                engine = GameEngine(9, 3)
                for x in range(9):
                    for y in (0, 2):
                        engine.set_tile(x, y, Tile.create_concrete())
                pickup = Pickup(x=4, y=1)
                engine.pickups[1][4] = pickup
                explode(engine, make_bomb(bomb_type, 1, 1))
                row = [tile.tile_type for tile in engine.tiles[1]]
                self.assertEqual(row, [filled] * 4 + [TileType.EMPTY] + [filled] * 4)
                self.assertIs(engine.pickups[1][4], pickup)


class BioslimeTests(unittest.TestCase):
    def test_spreads_everywhere_except_items_and_teleports(self) -> None:
        engine = GameEngine(7, 5)
        pickup = Pickup(x=2, y=2)
        engine.pickups[2][2] = pickup
        engine.set_tile(4, 2, Tile.create_tunnel())
        engine.teleports.append((4, 2))
        engine.set_tile(3, 2, Tile.create_bioslime())
        for tick in range(400):
            engine._bioslime_tick(100.0 + tick)
        for y in range(5):
            for x in range(7):
                expected = {(2, 2): TileType.EMPTY, (4, 2): TileType.TUNNEL}.get(
                    (x, y), TileType.BIOSLIME)
                self.assertEqual(engine.tiles[y][x].tile_type, expected, (x, y))
        self.assertIs(engine.pickups[2][2], pickup)


class GrasshopperTests(unittest.TestCase):
    def hop(self, engine: GameEngine) -> Bomb:
        engine.bombs.clear()
        explode(engine, make_bomb(BombType.GRASSHOPPER, 10, 10))
        (hop,) = engine.bombs
        return hop

    def concrete_map(self) -> GameEngine:
        engine = GameEngine(21, 21)
        for y in range(21):
            for x in range(21):
                engine.set_tile(x, y, Tile.create_concrete())
        return engine

    def test_hop_avoids_concrete(self) -> None:
        engine = self.concrete_map()
        free = {(3, 3), (17, 10), (12, 15)}
        for x, y in free:
            engine.set_tile(x, y, Tile.create_empty())
        landed = {(hop.x, hop.y) for hop in (self.hop(engine) for _ in range(100))}
        self.assertEqual(landed, free)

    def test_hop_still_happens_when_everything_is_concrete(self) -> None:
        hop = self.hop(self.concrete_map())
        self.assertLessEqual(max(abs(hop.x - 10), abs(hop.y - 10)), 7)


if __name__ == "__main__":
    unittest.main()
