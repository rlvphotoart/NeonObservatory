"""Restart-applied skins and atomic, per-user preferences (no GUI imports)."""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import sys
import tempfile

DEFAULT_SKIN = "observatory_refined"
SKINS = {
    "observatory_refined": "C · Observatory Refined",
    "graphite_pro": "B · Graphite Pro",
    "engineering_light": "A · Engineering Light",
    "teal_classic": "Teal Classic",
    "legacy_stitch": "Legacy Stitch",
}
_fallback_logged = False


@dataclass(frozen=True)
class Theme:
    skin: str
    mode: str
    BG: str
    PANEL: str
    RAISED: str
    ZEBRA: str
    BORDER: str
    TEXT: str
    MUTED: str
    ACCENT: str
    ACCENT_HOVER: str
    ACCENT_ON: str
    FOUND: str
    MISSING: str
    ABSENT: str
    DISABLED: str
    SIZE_SMALL: int = 12
    SIZE_BODY: int = 13
    SIZE_LABEL: int = 15
    SIZE_TITLE: int = 18
    SIZE_PAGE: int = 24
    SIZE_METRIC: int = 26
    RADIUS_PANEL: int = 13
    RADIUS_BUTTON: int = 9
    RADIUS_BADGE: int = 8


def get_theme(skin: str = DEFAULT_SKIN) -> Theme:
    skin = skin if isinstance(skin, str) and skin in SKINS else DEFAULT_SKIN
    token_files = {
        "observatory_refined": "tokens_C_observatory_refined.json",
        "graphite_pro": "tokens_B_graphite_pro.json",
        "engineering_light": "tokens_A_engineering_light.json",
    }
    if skin in token_files:
        # __file__ also resolves inside PyInstaller's extracted bundle.
        path = Path(__file__).resolve().parent / "design/directions" / token_files[skin]
        tokens = json.loads(path.read_text(encoding="utf-8"))
        mode, colors = next(iter(tokens["modes"].items()))
        return Theme(skin=skin, mode=mode, **colors, DISABLED=colors["MUTED"],
                     **tokens["typeScale"])
    if skin == "teal_classic":
        colors = ("#0B1117", "#121B24", "#192631", "#152029", "#2D414C", "#E9F2F5",
                  "#A8BCC5", "#58D6D1", "#78E9E2", "#0B1117", "#75D6AC", "#F2C879", "#F58F8F")
    else:
        colors = ("#0a0e14", "#151a21", "#1b2028", "#0f141a", "#44484f", "#f1f3fc",
                  "#a8abb3", "#69daff", "#00c0ea", "#0a0e14", "#45fec9", "#ffd166", "#ff716c")
    return Theme(skin, "dark", *colors, DISABLED="#5D707A")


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
            raise ValueError("Invalid skin")
        return data
    except (OSError, ValueError, UnicodeError):
        if not _fallback_logged:
            logging.getLogger(__name__).info("Settings unavailable or invalid; using Observatory Refined")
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
