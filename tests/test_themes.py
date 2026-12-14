"""Theme selection must survive restarts and damaged user settings."""
import dataclasses
import json

import pytest

import themes


def test_missing_settings_starts_with_refined(tmp_path):
    assert themes.load_settings(tmp_path / "settings.json")["skin"] == "observatory_refined"


@pytest.mark.parametrize("content", ['{', '[]', 'null', '42', '{"skin": []}',
                                     '{"skin": "removed"}', '{"skin": null}'])
def test_invalid_settings_fall_back(tmp_path, content):
    path = tmp_path / "settings.json"
    path.write_text(content)
    assert themes.load_settings(path)["skin"] == "observatory_refined"


@pytest.mark.parametrize("skin", ["observatory_refined", "graphite_pro", "engineering_light",
                                 "teal_classic", "legacy_stitch"])
def test_selection_survives_restart(tmp_path, skin):
    path = tmp_path / "nested" / "settings.json"
    themes.save_skin(skin, path)
    assert themes.load_settings(path)["skin"] == skin
    theme = themes.get_theme(skin)
    assert all(getattr(theme, field.name) is not None for field in dataclasses.fields(theme))
    with pytest.raises(dataclasses.FrozenInstanceError):
        theme.BG = "#000000"


@pytest.mark.parametrize("skin,bg,accent,mode", [
    ("observatory_refined", "#0F1A20", "#4DB8B3", "dark"),
    ("graphite_pro", "#16181C", "#6CA8F0", "dark"),
    ("engineering_light", "#F3F5F8", "#0A5CC2", "light"),
    ("teal_classic", "#0B1117", "#58D6D1", "dark"),
    ("legacy_stitch", "#0a0e14", "#69daff", "dark"),
])
def test_loads_approved_palettes(skin, bg, accent, mode):
    theme = themes.get_theme(skin)
    assert (theme.BG, theme.ACCENT, theme.mode) == (bg, accent, mode)


def test_save_preserves_other_settings_and_rejects_unknown(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"export_debug": False}))
    themes.save_skin("engineering_light", path)
    assert json.loads(path.read_text()) == {"skin": "engineering_light", "export_debug": False}
    with pytest.raises(ValueError):
        themes.save_skin("unknown", path)


def test_failed_replace_keeps_previous_settings(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    themes.save_skin("graphite_pro", path)
    def fail(*args):
        raise OSError("disk unavailable")
    monkeypatch.setattr(themes.os, "replace", fail)
    with pytest.raises(OSError):
        themes.save_skin("engineering_light", path)
    assert themes.load_settings(path)["skin"] == "graphite_pro"
    assert list(tmp_path.iterdir()) == [path]


def test_config_locations(monkeypatch, tmp_path):
    monkeypatch.setattr(themes.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(themes.sys, "platform", "darwin")
    assert themes.settings_path() == tmp_path / "Library/Application Support/NeonObservatory/settings.json"
    monkeypatch.setattr(themes.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert themes.settings_path() == tmp_path / "Roaming/NeonObservatory/settings.json"


@pytest.mark.parametrize("skin", ["observatory_refined", "graphite_pro", "engineering_light"])
def test_approved_text_pairs_meet_aa(skin):
    theme = themes.get_theme(skin)
    def luminance(color):
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
        return sum(v * w for v, w in zip(linear, (.2126, .7152, .0722)))
    pairs = [(fg, bg) for fg in ("TEXT", "MUTED") for bg in ("BG", "PANEL", "RAISED", "ZEBRA")]
    pairs += [(fg, bg) for fg in ("FOUND", "MISSING", "ABSENT") for bg in ("PANEL", "ZEBRA", "RAISED")]
    pairs += [("ACCENT_ON", bg) for bg in ("ACCENT", "ACCENT_HOVER")]
    for fg, bg in pairs:
        low, high = sorted((luminance(getattr(theme, fg)), luminance(getattr(theme, bg))))
        assert (high + .05) / (low + .05) >= 4.5, (skin, fg, bg)


def test_unreadable_settings_fall_back(tmp_path):
    assert themes.load_settings(tmp_path)["skin"] == "observatory_refined"
