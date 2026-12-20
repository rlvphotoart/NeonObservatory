"""Appearance preferences survive restarts and damaged settings; tokens meet contrast."""
import dataclasses
import json

import pytest

import themes


def test_missing_settings_start_with_inspection_stamps(tmp_path):
    assert themes.load_settings(tmp_path / "settings.json")["skin"] == "inspection_stamps"


@pytest.mark.parametrize("content", ['{', '[]', 'null', '42', '{"skin": []}',
                                     '{"skin": "removed"}', '{"skin": null}'])
def test_invalid_settings_fall_back(tmp_path, content):
    path = tmp_path / "settings.json"
    path.write_text(content)
    assert themes.load_settings(path)["skin"] == "inspection_stamps"


@pytest.mark.parametrize("skin", themes.RETIRED_SKINS)
def test_retired_dark_skins_open_the_redesign(tmp_path, skin):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"skin": skin}))
    assert themes.load_settings(path)["skin"] == "inspection_stamps"
    assert themes.get_theme(skin).skin == "inspection_stamps"


def test_selection_survives_restart(tmp_path):
    path = tmp_path / "nested" / "settings.json"
    themes.save_skin("inspection_stamps", path)
    assert themes.load_settings(path)["skin"] == "inspection_stamps"
    theme = themes.get_theme("inspection_stamps")
    assert all(getattr(theme, field.name) is not None for field in dataclasses.fields(theme))
    with pytest.raises(dataclasses.FrozenInstanceError):
        theme.BG = "#000000"


def test_approved_palette():
    theme = themes.get_theme()
    assert (theme.BG, theme.PANEL, theme.INK, theme.MUTED, theme.LINE, theme.SELECT) == (
        "#F6F3EC", "#FFFDF8", "#1D2332", "#5C6273", "#DCD6C8", "#FFF3D1")
    assert (theme.FOUND, theme.MISSING, theme.NULL) == ("#1F7A4D", "#B8322A", "#5B44B0")
    assert theme.mode == "light"


def test_save_preserves_other_settings_and_rejects_unknown(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"export_debug": False}))
    themes.save_skin("inspection_stamps", path)
    assert json.loads(path.read_text()) == {"skin": "inspection_stamps", "export_debug": False}
    with pytest.raises(ValueError):
        themes.save_skin("graphite_pro", path)


def test_failed_replace_keeps_previous_settings(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"skin": "inspection_stamps", "keep": 1}))
    def fail(*args):
        raise OSError("disk unavailable")
    monkeypatch.setattr(themes.os, "replace", fail)
    with pytest.raises(OSError):
        themes.save_skin("inspection_stamps", path)
    assert json.loads(path.read_text()) == {"skin": "inspection_stamps", "keep": 1}
    assert list(tmp_path.iterdir()) == [path]


def test_config_locations(monkeypatch, tmp_path):
    monkeypatch.setattr(themes.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(themes.sys, "platform", "darwin")
    assert themes.settings_path() == tmp_path / "Library/Application Support/NeonObservatory/settings.json"
    monkeypatch.setattr(themes.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert themes.settings_path() == tmp_path / "Roaming/NeonObservatory/settings.json"


def test_text_pairs_meet_aa():
    theme = themes.get_theme()
    surfaces = ("BG", "PANEL", "SELECT", "HOVER")
    pairs = [(fg, bg) for fg in ("INK", "MUTED", "FOUND", "MISSING", "TRIGGER", "NULL") for bg in surfaces]
    pairs += [(fg, "INK") for fg in ("ON_INK", "SIDEBAR_TEXT", "SIDEBAR_MUTED", "LOG_TEXT", "LOG_HIGHLIGHT")]
    pairs += [("FOCUS", "PANEL")]
    for fg, bg in pairs:
        assert themes.contrast_ratio(getattr(theme, fg), getattr(theme, bg)) >= 4.5, (fg, bg)


def test_font_fallbacks_pick_first_installed_family():
    assert themes.pick_family(["Arial", "segoe ui"], themes.UI_FONTS, "X") == "segoe ui"
    assert themes.pick_family(["Menlo", "IBM Plex Mono"], themes.MONO_FONTS, "X") == "IBM Plex Mono"
    assert themes.pick_family([], themes.UI_FONTS, "TkDefaultFont") == "TkDefaultFont"


def test_unreadable_settings_fall_back(tmp_path):
    assert themes.load_settings(tmp_path)["skin"] == "inspection_stamps"
