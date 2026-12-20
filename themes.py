"""Design tokens, font fallbacks and atomic per-user preferences (no GUI imports).

The interface uses one design, "Inspection stamps": a warm paper ground, white
panels, a navy ink sidebar and rubber-stamp status marks. The earlier dark skins
were retired with this redesign; a saved preference that names one of them falls
back to Inspection stamps.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
from typing import Iterable

DEFAULT_SKIN = "inspection_stamps"
SKINS = {
    "inspection_stamps": "Inspection stamps",
}
RETIRED_SKINS = ("observatory_refined", "graphite_pro", "engineering_light", "teal_classic", "legacy_stitch")
_fallback_logged = False


@dataclass(frozen=True)
class Theme:
    skin: str
    mode: str
    BG: str            # paper ground
    PANEL: str         # cards, tables, header
    INK: str           # primary text, sidebar, primary buttons
    MUTED: str         # secondary text
    LINE: str          # panel borders and dividers
    ROW_LINE: str      # table row separators
    SELECT: str        # selected table row
    HOVER: str         # hovered rows and ghost buttons
    FOUND: str
    MISSING: str
    TRIGGER: str
    NULL: str
    SIDEBAR_TEXT: str
    SIDEBAR_MUTED: str
    SIDEBAR_LINE: str
    LOG_TEXT: str
    LOG_HIGHLIGHT: str
    FOCUS: str
    ON_INK: str = "#FFFFFF"
    SIZE_SMALL: int = 12
    SIZE_BODY: int = 13
    SIZE_LABEL: int = 14
    SIZE_TITLE: int = 16
    SIZE_PAGE: int = 22
    SIZE_METRIC: int = 34
    RADIUS_PANEL: int = 10
    RADIUS_BUTTON: int = 8
    RADIUS_BADGE: int = 4

    # Names kept for code that predates the redesign.
    @property
    def TEXT(self) -> str:
        return self.INK

    @property
    def BORDER(self) -> str:
        return self.LINE

    @property
    def ABSENT(self) -> str:
        return self.TRIGGER


INSPECTION_STAMPS = Theme(
    skin="inspection_stamps",
    mode="light",
    BG="#F6F3EC",
    PANEL="#FFFDF8",
    INK="#1D2332",
    MUTED="#5C6273",
    LINE="#DCD6C8",
    ROW_LINE="#EBE6DA",
    SELECT="#FFF3D1",
    HOVER="#F1EDE3",
    FOUND="#1F7A4D",
    MISSING="#B8322A",
    TRIGGER="#94600F",  # mockup #A86B12, darkened to reach 4.5:1 on every surface
    NULL="#5B44B0",
    SIDEBAR_TEXT="#D6DBE7",
    SIDEBAR_MUTED="#9AA3B8",
    SIDEBAR_LINE="#35405A",
    LOG_TEXT="#D6DBE7",
    LOG_HIGHLIGHT="#FFCF6E",
    FOCUS="#2F5FD0",
)

# Preferred faces first; the first installed family wins.
UI_FONTS = ("Libre Franklin", "Segoe UI", "Helvetica Neue", "SF Pro Text", "Helvetica", "Arial", "DejaVu Sans")
MONO_FONTS = ("IBM Plex Mono", "Consolas", "Menlo", "SF Mono", "Monaco", "DejaVu Sans Mono", "Courier New")


def pick_family(available: Iterable[str], preferred: Iterable[str], default: str) -> str:
    """Return the first preferred family that is installed, matching case-insensitively."""
    installed = {name.casefold(): name for name in available}
    for family in preferred:
        if family.casefold() in installed:
            return installed[family.casefold()]
    return default


def get_theme(skin: str = DEFAULT_SKIN) -> Theme:
    return INSPECTION_STAMPS


def contrast_ratio(foreground: str, background: str) -> float:
    def luminance(color: str) -> float:
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
        return sum(v * w for v, w in zip(linear, (.2126, .7152, .0722)))
    low, high = sorted((luminance(foreground), luminance(background)))
    return (high + .05) / (low + .05)


def settings_path() -> Path:
    if sys.platform == "darwin":
        root = Path.home() / "Library/Application Support"
    elif sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "NeonObservatory/settings.json"


def load_settings(path: Path | None = None) -> dict:
    global _fallback_logged
    try:
        data = json.loads((path or settings_path()).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid settings object")
        skin = data.get("skin")
        if not isinstance(skin, str) or skin not in SKINS:
            raise ValueError("Invalid or retired skin")
        return data
    except (OSError, ValueError, UnicodeError):
        if not _fallback_logged:
            logging.getLogger(__name__).info("Settings unavailable, invalid or retired; using Inspection stamps")
            _fallback_logged = True
        return {"skin": DEFAULT_SKIN}


def save_skin(skin: str, path: Path | None = None) -> None:
    if not isinstance(skin, str) or skin not in SKINS:
        raise ValueError("Unknown skin")
    path = path or settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError, UnicodeError):
        data = {}
    data["skin"] = skin
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".settings-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(data, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
