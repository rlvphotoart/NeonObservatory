"""Exercise the Appearance handler and startup resolution without a display."""
import importlib
from types import SimpleNamespace

import pytest

def appearance_state(ui):
    # Minimal widget boundary: persistence and restart resolution stay real.
    selector = SimpleNamespace(value=ui.SKINS[ui.ACTIVE_THEME.skin])
    selector.set = lambda value: setattr(selector, "value", value)
    selector.get = lambda: selector.value
    note = SimpleNamespace(configure=lambda **kwargs: None)
    return SimpleNamespace(appearance_selector=selector, appearance_note=note,
                           saved_skin=ui.ACTIVE_THEME.skin)


def test_appearance_saves_for_next_start(tmp_path, monkeypatch):
    import themes
    path = tmp_path / "settings.json"
    monkeypatch.setattr(themes, "settings_path", lambda: path)
    import neon_observatory_macos as ui
    ui = importlib.reload(ui)
    app = appearance_state(ui)
    app.appearance_selector.set(themes.SKINS["engineering_light"])
    ui.Observatory._save_appearance(app, themes.SKINS["engineering_light"])
    assert themes.load_settings(path)["skin"] == "engineering_light"
    assert ui.ACTIVE_THEME.skin == "observatory_refined"
    assert app.appearance_selector.get() == themes.SKINS["engineering_light"]
    ui = importlib.reload(ui)
    assert ui.ACTIVE_THEME.skin == "engineering_light"


def test_failed_save_restores_selector(tmp_path, monkeypatch):
    import themes
    monkeypatch.setattr(themes, "settings_path", lambda: tmp_path / "settings.json")
    import neon_observatory_macos as ui
    ui = importlib.reload(ui)
    app = appearance_state(ui)
    def fail(*args):
        raise OSError("read-only directory")
    monkeypatch.setattr(ui, "save_skin", fail)
    monkeypatch.setattr(ui.messagebox, "showerror", lambda *args: None)
    ui.Observatory._save_appearance(app, themes.SKINS["engineering_light"])
    assert app.appearance_selector.get() == themes.SKINS["observatory_refined"]
    assert not (tmp_path / "settings.json").exists()
