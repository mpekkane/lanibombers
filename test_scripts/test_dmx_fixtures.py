from __future__ import annotations

import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from game_engine.dmx_fixtures import FixtureOutputs
from game_engine.lighting_effects import DMX


class DMXFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        directory = contexts.enter_context(TemporaryDirectory())
        self.config_path = Path(directory) / "dmx.yaml"
        self.frame = bytearray(512)
        self.render = Mock()
        self.connect = Mock(return_value=SimpleNamespace(dmx_frame=self.frame, render=self.render))
        contexts.enter_context(patch.dict(sys.modules, {
            "pyenttec": SimpleNamespace(DMXConnection=self.connect),
        }))

    def make_dmx(self, patch_config: str) -> DMX:
        self.config_path.write_text(f"device: COM6\n{patch_config}", encoding="utf-8")
        return DMX(str(self.config_path))

    def test_mixed_fixtures_render_and_clear_their_own_slots(self) -> None:
        dmx = self.make_dmx("fixtures: [[504, fungeneration_diamond_dome], [10, beamz_lightbox5]]")
        self.assertEqual(dmx.get_devices(), [504, 10])
        dmx.set_all(red=255, green=20, blue=30, white=40, amber=100, uv=60, strobe=1, motor=80)
        self.assertEqual(list(self.frame[503:]), [255, 20, 30, 40, 100, 60, 1, 80, 0])
        self.assertEqual(list(self.frame[9:27]), [
            0, 0, 0, 128, 0, 0, 0, 0, 0, 0, 0, 255, 50, 60, 40, 0, 0, 0,
        ])
        self.assertEqual(self.frame[27:503], bytearray(476))

        dmx.set(10, auto=100, motor=200)
        self.assertEqual(list(self.frame[9:27]), [
            0, 0, 0, 128, 0, 0, 0, 0, 0, 0, 0, 100, 0, 100, 0, 0, 0, 0,
        ])
        self.assertEqual(self.frame[503], 255)
        dmx.send()
        self.render.assert_called_once_with()

        dmx.set_all()
        self.assertEqual(self.frame, bytearray(512))

    def test_lightbox_controls_par_jelly_ball_and_strobes_independently(self) -> None:
        dmx = self.make_dmx("fixtures: [[1, beamz_lightbox5], [19, fungeneration_diamond_dome]]")
        dmx.set_all(red=255, outputs=FixtureOutputs(
            jelly_ball=(0, 120, 0, 0), jelly_rotation=250, dimmer=255,
            master_strobe=255, white_strobe=255,
        ))
        self.assertEqual(list(self.frame[:18]), [
            250, 128, 0, 255, 255, 0, 120, 0, 0, 0, 0, 255, 0, 0, 0, 0, 255, 0,
        ])
        self.assertEqual(list(self.frame[18:27]), [255, 0, 0, 0, 0, 0, 0, 0, 0])

        dmx.set(1, outputs=FixtureOutputs(jelly_ball=(100, 0, 0, 0), white_strobe=1))
        self.assertEqual(list(self.frame[:18]), [
            0, 0, 0, 128, 0, 100, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 11, 0,
        ])

        dmx.set_all(uv=128, motor=128)
        self.assertEqual(list(self.frame[:18]), [
            0, 0, 0, 128, 0, 0, 0, 0, 0, 0, 0, 64, 0, 128, 0, 0, 0, 0,
        ])

    def test_legacy_ports_select_diamond_domes(self) -> None:
        dmx = self.make_dmx("ports: [504, 10]")
        dmx.set_all(1, 2, 3, 4, 5, 6, 7, 8, 9)
        self.assertEqual(list(self.frame[9:18]), list(range(1, 10)))
        self.assertEqual(self.frame[503:], self.frame[9:18])

    def test_invalid_fixtures_are_rejected_before_hardware_connection(self) -> None:
        for config, message in (
            ("[[1, unknown]]", "Unknown DMX fixture type"),
            ("[[0, beamz_lightbox5]]", "must fit"),
            ("[[496, beamz_lightbox5]]", "must fit"),
            ("[[1, beamz_lightbox5], [18, fungeneration_diamond_dome]]", "overlaps"),
        ):
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, message):
                self.make_dmx(f"fixtures: {config}")
        self.connect.assert_not_called()
