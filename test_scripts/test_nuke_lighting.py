from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np

from game_engine.clock import Clock
from game_engine.dmx_fixtures import FixtureOutputs
from game_engine.entities.bomb import Bomb, BombState, BombType
from game_engine.events.event import ResolveFlags
from game_engine.game_engine import GameEngine
from game_engine.lighting_effects import LightingEffects, LightingState


WARNING_OUTPUTS = FixtureOutputs(jelly_ball=(200, 0, 0, 0), jelly_rotation=250)
BLAST_OUTPUTS = FixtureOutputs(
    jelly_ball=(255, 0, 0, 255), jelly_rotation=255, dimmer=255,
    master_strobe=255, white_strobe=255,
)


class NukeLightingTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch("game_engine.lighting_effects.DMX") as dmx:
            self.lights = LightingEffects()
            self.dmx = dmx.return_value
        self.lights.game()
        self.engine = GameEngine(5, 5, lighting_fx=self.lights)

    def run_lights(self, now: float) -> None:
        def finish_idle_frame(seconds: float) -> None:
            self.lights.running = False

        self.lights.running = True
        with (
            patch.object(Clock, "now", return_value=now),
            patch.object(self.lights, "_wait", return_value=False),
            patch("game_engine.lighting_effects.time.sleep", side_effect=finish_idle_frame),
        ):
            self.lights.run_fx()

    def plant_nuke(self, x: int, now: float) -> Bomb:
        bomb = Bomb(x=x, y=2, owner_id=uuid4(), placed_at=now, bomb_type=BombType.NUKE)
        self.assertTrue(self.engine.plant_bomb(bomb))
        return bomb

    def detonate_next_bomb(self) -> None:
        event = self.engine.event_resolver.queue.pop_next()
        with patch.object(Clock, "now", return_value=event.trigger_at):
            self.engine.resolve(event.target, event, ResolveFlags())

    def test_last_nuke_blast_restores_game_lights(self) -> None:
        self.plant_nuke(2, 100.0)
        self.run_lights(100.0)
        self.run_lights(101.0)
        self.dmx.set_all.assert_called_with(amber=200, red=200, motor=250, outputs=WARNING_OUTPUTS)

        self.dmx.set_all.reset_mock()
        self.detonate_next_bomb()
        self.run_lights(106.0)

        self.assertEqual(self.lights.state, LightingState.GAME)
        self.dmx.set_all.assert_any_call(
            white=255, red=255, amber=255, strobe=200, motor=0, outputs=BLAST_OUTPUTS,
        )
        self.dmx.set_all.assert_called_with(uv=128, motor=128)

    def test_warning_resumes_only_while_another_nuke_is_armed(self) -> None:
        first = self.plant_nuke(1, 100.0)
        second = self.plant_nuke(3, 101.0)
        self.run_lights(100.0)
        self.dmx.set_all.reset_mock()

        self.detonate_next_bomb()
        self.run_lights(106.0)
        self.assertEqual(self.lights.state, LightingState.NUKE_WARNING)
        self.dmx.set_all.assert_any_call(
            white=255, red=255, amber=255, strobe=200, motor=0, outputs=BLAST_OUTPUTS,
        )
        self.dmx.set_all.assert_called_with(amber=200, red=200, motor=250, outputs=WARNING_OUTPUTS)

        affected = np.zeros((5, 5), dtype=bool)
        affected[second.y, second.x] = True
        self.engine._defuse_bombs_in_area(first, affected, now=106.0)
        self.assertEqual(second.state, BombState.DEFUSED)
        self.run_lights(106.0)
        self.dmx.set_all.assert_called_with(uv=128, motor=128)
