"""Player setup: saving keeps the fullscreen setting the screen does not edit."""

from types import SimpleNamespace

import yaml

import renderer.views.player_setup_view as setup
from renderer.views.player_setup_view import PlayerSetupView


def _saving_view():
    view = object.__new__(PlayerSetupView)
    field = SimpleNamespace(value="x")
    view.weapon_order = []
    view.hotkeys = {}
    view.player_color_index = 0
    view.player_appearance_index = 0
    view.player_fields = [field]
    view.control_fields = [field] * 8
    view._save_network_config = lambda: None
    return view


def _save(tmp_path, monkeypatch, existing):
    path = tmp_path / "player.yaml"
    if existing is not None:
        path.write_text(yaml.dump(existing))
    monkeypatch.setattr(setup, "user_config_path", lambda _relative: str(path))
    _saving_view()._save_config()
    return yaml.safe_load(path.read_text())


def test_save_keeps_fullscreen(tmp_path, monkeypatch):
    assert _save(tmp_path, monkeypatch, {"player_name": "a", "fullscreen": True})["fullscreen"] is True


def test_save_without_fullscreen_setting_adds_none(tmp_path, monkeypatch):
    assert "fullscreen" not in _save(tmp_path, monkeypatch, {"player_name": "a"})
    assert "fullscreen" not in _save(tmp_path, monkeypatch, None)
