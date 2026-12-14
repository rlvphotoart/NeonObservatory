"""Render all five skins using synthetic CSVs, capture each page in an Xvfb desktop.

Run on Linux: xvfb-run -a python -m tools.skin_smoke --output skin-screenshots
The virtual display must be dedicated to this script; captures contain that display.
User settings are never read or changed.
"""
from __future__ import annotations

import argparse
import importlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def capture(skin: str, output: Path) -> None:
    import themes
    from PIL import ImageGrab
    from signal_checker_core import load_logs_file, load_reference_file

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        themes.settings_path = lambda: root / "settings.json"
        themes.save_skin(skin)
        from tools.ui_smoke import write_csv
        import neon_observatory_macos as ui
        ui = importlib.reload(ui)
        assert ui.ACTIVE_THEME.skin == skin
        app = ui.Observatory()
        try:
            app.geometry("1360x880+0+0")
            reference = root / "synthetic-reference.csv"
            logs = root / "synthetic-logs.csv"
            write_csv(reference, ["Signal long name", "Signal short name", "Upload condition"], [
                {"Signal long name": "Speed", "Signal short name": "SPD", "Upload condition": "ignition"},
                {"Signal long name": "Missing", "Signal short name": "MIS", "Upload condition": "ignition"},
                {"Signal long name": "Absent", "Signal short name": "ABS", "Upload condition": "noevent"},
            ])
            write_csv(logs, ["message"], [
                {"message": '{"context":{"triggerOrContext":"ignition"},"data":{"Speed":0}}'},
            ])
            app.reference = load_reference_file(str(reference))
            app.logs = load_logs_file(str(logs))
            app.paths.update(reference=str(reference), logs=str(logs), output=str(root / "synthetic-report.xlsx"))
            app._set_file("reference", "3 synthetic signals")
            app._set_file("logs", "1 synthetic event")
            app._set_file("output", "Synthetic report")
            app._update_readiness()

            def screenshot(page: str) -> None:
                app.show_page(page)
                app.update()
                app.after(100, lambda: None)
                # All content on this virtual display belongs to the synthetic app.
                ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).save(output / f"{skin}-{page.lower()}.png")

            screenshot("Analysis")
            app._run()
            deadline = time.monotonic() + 20
            while app.busy and time.monotonic() < deadline:
                app.update()
                time.sleep(.02)
            assert app.summary is not None, f"{skin}: synthetic analysis failed or timed out"
            screenshot("Findings")
            assert len(app.tree.get_children()) == 3
            screenshot("Settings")
            assert app.appearance_selector.get() == themes.SKINS[skin]
            # Verify actual widget navigation + persistence without changing the running skin.
            next_skin = "engineering_light" if skin != "engineering_light" else "graphite_pro"
            app._save_appearance(themes.SKINS[next_skin])
            assert themes.load_settings()["skin"] == next_skin
            assert ui.ACTIVE_THEME.skin == skin
        finally:
            app.destroy()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--skin")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.skin:
        capture(args.skin, args.output.resolve())
    else:
        from themes import SKINS
        for skin in SKINS:
            subprocess.run([sys.executable, "-m", "tools.skin_smoke", "--skin", skin,
                            "--output", str(args.output.resolve())], check=True)
        print("All 5 skins: synthetic analysis, findings, Appearance and 15 screenshots passed.")


if __name__ == "__main__":
    main()
