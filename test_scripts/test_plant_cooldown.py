from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

from cfg.value_limits import ValueLimitError
from common.config_reader import resource_path
from game_engine.agent_state import Action
from game_engine.clock import Clock
from game_engine.entities import Bomb, BombType, EntityState, Player
from game_engine.game_engine import GameEngine
from game_engine.input_queue import InputCommand
from game_engine.session_parser import Session
from game_engine.state_machine import ServerState
from network_stack.messages.messages import ClientControl, ClientSelect
from server_engine.server_base import BomberServerBase


class PlantCooldownTests(unittest.TestCase):
    def fire(self, engine: GameEngine, player: Player, at: float) -> None:
        engine.input_queue.submit(InputCommand(player, Action.FIRE, at, player.plant_bomb()))
        engine.process_inputs()

    def test_cooldown_is_per_player_and_allows_planting_at_the_boundary(self) -> None:
        engine = GameEngine(5, 5, plant_cooldown=0.25)
        first = Player(x=1.5, y=1.5, state=EntityState.IDLE, inventory=[(BombType.SMALL_BOMB, 3)])
        second = Player(x=1.5, y=2.5, state=EntityState.IDLE, inventory=[(BombType.SMALL_BOMB, 1)])
        self.fire(engine, first, 10.0)
        first.x = 2.5
        engine.movement.forget(first)
        self.fire(engine, first, 10.125)
        self.fire(engine, second, 10.125)
        self.assertEqual(first.inventory, [(BombType.SMALL_BOMB, 2)])
        self.assertEqual(second.inventory, [(BombType.SMALL_BOMB, 0)])
        self.assertEqual(len(engine.pending_bombs), 2)

        with patch.object(engine, "detonate_remotes") as detonate:
            engine.input_queue.submit(InputCommand(first, Action.REMOTE, 10.125))
            engine.process_inputs()
            detonate.assert_called_once_with(first)

        self.fire(engine, first, 10.25)
        self.assertEqual(first.inventory, [(BombType.SMALL_BOMB, 1)])
        self.assertEqual(len(engine.pending_bombs), 3)

    def test_occupied_tile_does_not_start_cooldown(self) -> None:
        engine = GameEngine(5, 5, plant_cooldown=1.0)
        player = Player(x=1.5, y=1.5, state=EntityState.IDLE, inventory=[(BombType.SMALL_BOMB, 1)])
        engine.bombs.append(
            Bomb(x=1, y=1, bomb_type=BombType.SMALL_BOMB, placed_at=9.0, owner_id=player.id)
        )
        self.fire(engine, player, 10.0)
        self.assertEqual(player.inventory, [(BombType.SMALL_BOMB, 1)])
        self.assertFalse(engine.pending_bombs)
        player.x = 2.5
        engine.movement.forget(player)
        self.fire(engine, player, 10.125)
        self.assertEqual(player.inventory, [(BombType.SMALL_BOMB, 0)])
        self.assertEqual(len(engine.pending_bombs), 1)

    def test_default_allows_back_to_back_placements(self) -> None:
        engine = GameEngine(5, 5)
        player = Player(x=1.5, y=1.5, state=EntityState.IDLE, inventory=[(BombType.SMALL_BOMB, 2)])
        self.fire(engine, player, 10.0)
        player.x = 2.5
        engine.movement.forget(player)
        self.fire(engine, player, 10.0)
        self.assertEqual(len(engine.pending_bombs), 2)

    def test_select_then_fire_resets_cooldown_only_when_enabled(self) -> None:
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                engine = GameEngine(5, 5, plant_cooldown=1.0, reset_plant_cooldown_on_switch=enabled)
                player = Player(
                    x=1.5, y=1.5, name="Test", state=EntityState.IDLE,
                    inventory=[(BombType.SMALL_BOMB, 2), (BombType.BIG_BOMB, 2)],
                )
                engine._create_player(player)
                server = SimpleNamespace(engine=engine, state=ServerState.GAME)
                ctx = SimpleNamespace(name=player.name)
                self.fire(engine, player, 10.0)
                player.x = 2.5
                engine.movement.forget(player)

                with patch.object(Clock, "now", return_value=10.125):
                    BomberServerBase.on_select(server, ClientSelect(int(BombType.BIG_BOMB)), ctx)
                    BomberServerBase._on_control_game(server, ClientControl(Action.FIRE), ctx)
                    engine.process_inputs()

                self.assertEqual(player.selected_type, BombType.BIG_BOMB)
                self.assertEqual(
                    [bomb.bomb_type for bomb in engine.pending_bombs],
                    [BombType.SMALL_BOMB, BombType.BIG_BOMB] if enabled else [BombType.SMALL_BOMB],
                )

    def test_reselect_empty_or_unowned_weapon_does_not_reset_cooldown(self) -> None:
        engine = GameEngine(5, 5, plant_cooldown=1.0, reset_plant_cooldown_on_switch=True)
        player = Player(
            x=1.5, y=1.5, state=EntityState.IDLE,
            inventory=[(BombType.SMALL_BOMB, 2), (BombType.BIG_BOMB, 0), (BombType.C4, 0)],
        )
        self.fire(engine, player, 10.0)
        player.x = 2.5
        engine.movement.forget(player)

        for target in (BombType.SMALL_BOMB, BombType.BIG_BOMB, BombType.NUKE):
            with self.subTest(target=target):
                engine.input_queue.submit(InputCommand(player, Action.CHOOSE, 10.125, weapon=target))
                engine.input_queue.submit(InputCommand(player, Action.FIRE, 10.125))
                engine.process_inputs()
                self.assertEqual(player.inventory, [(BombType.SMALL_BOMB, 1)])
                self.assertEqual(player.selected_type, BombType.SMALL_BOMB)
                self.assertEqual(len(engine.pending_bombs), 1)

    def test_session_config_validates_duration_and_defaults_to_zero(self) -> None:
        config = yaml.safe_load(resource_path("cfg/session.yaml").read_text())
        config.pop("plant_cooldown", None)
        config.pop("reset_plant_cooldown_on_switch", None)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "session.yaml"
            path.write_text(yaml.safe_dump(config))
            session = Session.parse_session(str(path))
            self.assertEqual(session.plant_cooldown, 0.0)
            self.assertFalse(session.reset_plant_cooldown_on_switch)

            path.write_text(yaml.safe_dump({
                **config, "plant_cooldown": 0.375, "reset_plant_cooldown_on_switch": True,
            }))
            session = Session.parse_session(str(path))
            self.assertEqual(session.plant_cooldown, 0.375)
            self.assertTrue(session.reset_plant_cooldown_on_switch)

            for value in (-1, float("nan"), float("inf"), True, None, "invalid"):
                with self.subTest(value=value), self.assertRaises(ValueLimitError):
                    path.write_text(yaml.safe_dump({**config, "plant_cooldown": value}))
                    Session.parse_session(str(path))
