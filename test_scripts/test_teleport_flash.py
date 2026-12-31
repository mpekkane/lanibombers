from __future__ import annotations

import unittest
from uuid import uuid4

from game_engine.agent_state import Action
from game_engine.entities import Bomb, BombType, Direction, EntityState, Player, Tile
from game_engine.events.event import Event, ResolveFlags
from game_engine.game_engine import GameEngine
from game_engine.input_queue import InputCommand
from renderer.teleport_flash import (
    BOMB_FLASH_DURATION, FADE_DURATION, WHITE_DURATION, TeleportFlash, TeleportFlashes,
)

START = 1000.0
COLOR = (200, 40, 80)


class TeleportFlashTests(unittest.TestCase):
    def walk_right(
        self, teleports: list[tuple[int, int]], fps: int, bomb: Bomb | None = None,
    ) -> list[TeleportFlash]:
        """Walk through a corridor from (1, 1) and return every flash seen."""
        engine = GameEngine(16, 5)
        for y in (0, 2, 4):
            for x in range(16):
                engine.set_tile(x, y, Tile.create_concrete())
        for x, y in teleports:
            engine.set_tile(x, y, Tile.create_tunnel())
            engine.teleports.append((x, y))
        player = Player(x=1.5, y=1.5, speed=3, color=COLOR)
        engine.players.append(player)
        if bomb is not None:
            bomb.owner_id = player.id
            if bomb.placed_at == START:
                engine.schedule_event(Event(trigger_at=START, target=bomb, event_type="plant"))
            else:
                engine.bombs.append(bomb)
        engine.schedule_event(Event(
            trigger_at=START, event_type="command",
            target=InputCommand(player, Action.RIGHT, START, direction=Direction.RIGHT)))
        flashes = TeleportFlashes()
        state = engine.get_render_state(START)
        flashes.update(state.players, state.bombs, state.tilemap, START)
        seen: dict[int, TeleportFlash] = {}
        queue = engine.event_resolver.queue
        for frame in range(3 * fps):
            now = START + frame / fps
            while (at := queue.get_next_trigger_time()) is not None and at <= now:
                event = queue.pop_next()
                engine.resolve(event.target, event, ResolveFlags())
            state = engine.get_render_state(now)
            flashes.update(state.players, state.bombs, state.tilemap, now)
            seen.update({id(flash): flash for flash in flashes.active})
            self.kept = [*getattr(self, "kept", []), *flashes.active]  # keeps ids unique
        return list(seen.values())

    def test_one_flash_at_the_exit_in_the_players_color(self) -> None:
        for fps in (10, 60, 240):
            with self.subTest(fps=fps):
                (flash,) = self.walk_right([(4, 1), (2, 3)], fps)
                self.assertEqual((flash.tile, flash.color), ((2, 3), COLOR))

    def test_teleport_to_the_next_tile_flashes(self) -> None:
        flashes = self.walk_right([(4, 1), (5, 1)], 60)
        self.assertEqual(flashes[0].tile, (5, 1))

    def test_no_flash_without_a_teleport(self) -> None:
        self.assertEqual(self.walk_right([], 60), [])
        self.assertEqual(self.walk_right([(4, 1)], 60), [])  # nowhere to go: walks over it

    def test_dead_player_and_first_state_do_not_flash(self) -> None:
        engine = GameEngine(9, 3)
        engine.set_tile(7, 1, Tile.create_tunnel())
        tilemap = engine.tilemap_to_numpy(engine.tiles)
        flashes = TeleportFlashes()
        player = Player(x=7.5, y=1.5)
        flashes.update([player], [], tilemap, START)
        self.assertEqual(flashes.active, [])
        player.x = 1.5
        flashes.update([player], [], tilemap, START)
        player.x, player.state = 7.5, EntityState.DEAD
        flashes.update([player], [], tilemap, START)
        self.assertEqual(flashes.active, [])

    def test_white_then_player_color_then_gone(self) -> None:
        flash = TeleportFlash((0, 0), 0.0, COLOR)
        self.assertEqual(flash.rgba(0.0), (255, 255, 255, 255))
        self.assertEqual(flash.rgba(WHITE_DURATION * 0.99), (255, 255, 255, 255))
        self.assertEqual(flash.rgba(WHITE_DURATION + FADE_DURATION / 2), (*COLOR, 128))
        self.assertIsNone(flash.rgba(WHITE_DURATION + FADE_DURATION + 0.001))

    def bomb(self, x: int, placed_at: float) -> Bomb:
        return Bomb(x=x, y=1, bomb_type=BombType.BIG_BOMB, placed_at=placed_at,
                    owner_id=uuid4(), fuse_override=100.0)

    def test_pushed_bomb_flashes_only_when_it_is_teleported(self) -> None:
        for fps in (10, 60):
            with self.subTest(fps=fps):
                flashes = self.walk_right([(5, 1), (2, 3)], fps, self.bomb(3, START - 1))
                bombs = [flash.tile for flash in flashes if flash.color is None]
                self.assertEqual(bombs, [(3, 3)])  # right of the other teleport
                self.assertIn(((2, 3), COLOR), [(f.tile, f.color) for f in flashes])

    def test_bomb_placed_on_a_teleport_flashes_at_its_exit(self) -> None:
        flashes = self.walk_right([(1, 1), (9, 3)], 60, self.bomb(1, START))
        self.assertEqual(len(flashes), 1)
        self.assertIsNone(flashes[0].color)
        self.assertIn(flashes[0].tile, [(8, 3), (10, 3)])

    def test_bomb_placed_or_pushed_beside_a_teleport_does_not_flash(self) -> None:
        self.assertEqual(self.walk_right([(1, 3)], 60, self.bomb(1, START)), [])
        self.assertEqual(self.walk_right([(1, 3), (3, 3)], 60, self.bomb(3, START - 1)), [])

    def test_bomb_flash_is_white_and_fades_within_a_sixth_of_a_second(self) -> None:
        flash = TeleportFlash((0, 0), 0.0)
        self.assertEqual(flash.rgba(0.0), (255, 255, 255, 255))
        self.assertEqual(flash.rgba(BOMB_FLASH_DURATION / 2), (255, 255, 255, 128))
        self.assertIsNone(flash.rgba(BOMB_FLASH_DURATION))


if __name__ == "__main__":
    unittest.main()
