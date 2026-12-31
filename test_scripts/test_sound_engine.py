import unittest
from unittest.mock import Mock, patch

from game_engine.sound_engine import SoundEngine


class SoundEngineTests(unittest.TestCase):
    def setUp(self):
        def load_sound(_path):
            sound = Mock()
            sound.play.side_effect = lambda **_kwargs: Mock()
            return sound

        with patch("game_engine.sound_engine.arcade.load_sound", side_effect=load_sound):
            self.engine = SoundEngine(music_volume=0.5, fx_volume=1)
        stop_patch = patch("game_engine.sound_engine.arcade.stop_sound")
        self.stop_sound = stop_patch.start()
        self.addCleanup(stop_patch.stop)

    def test_shop_music_restarts_after_connect_and_each_round(self):
        self.engine.shop()
        menu_playback = self.engine._shop_playback
        self.engine.stop_music()

        self.engine.shop()
        first_shop = self.engine._shop_playback
        self.assertIsNot(first_shop, menu_playback)
        self.engine.shop()
        self.assertIs(self.engine._shop_playback, first_shop)

        self.engine.game()
        game_playback = self.engine._game_playback
        on_game_track_end = game_playback.event.call_args.args[0]
        self.engine.shop()
        next_shop = self.engine._shop_playback
        self.assertIsNot(next_shop, first_shop)
        on_game_track_end()
        self.assertIs(self.engine._shop_playback, next_shop)
        self.assertEqual(self.engine._shop_music.play.call_count, 3)
        for playback in (menu_playback, first_shop, game_playback):
            self.stop_sound.assert_any_call(playback)
        self.assertEqual(self.stop_sound.call_count, 3)

    def test_shop_music_can_restart_after_stopping_all_sounds(self):
        self.engine.shop()
        first_shop = self.engine._shop_playback
        self.engine.stop_all()
        self.engine.shop()
        self.assertIsNot(self.engine._shop_playback, first_shop)
        self.stop_sound.assert_called_once_with(first_shop)
