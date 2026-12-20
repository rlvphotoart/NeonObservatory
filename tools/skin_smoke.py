"""Render the Inspection stamps interface with synthetic CSVs and capture each page.

Run on Linux: xvfb-run -a -s '-screen 0 1440x1000x24' python -m tools.skin_smoke --output skin-screenshots
The virtual display must be dedicated to this script; captures contain only that window.
User settings are never read or changed. All inputs are generated here: no customer data.
"""
from __future__ import annotations

import argparse
import importlib
import os
from pathlib import Path
import tempfile
import time

PAGES = ("Analysis", "Findings", "Activity", "Settings")


def capture(output: Path, width: int = 1440, height: int = 900) -> None:
    import themes
    from PIL import ImageGrab

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        themes.settings_path = lambda: root / "settings.json"
        from tools.ui_smoke import write_csv
        import neon_observatory_macos as ui
        ui = importlib.reload(ui)
        assert ui.ACTIVE_THEME.skin == "inspection_stamps"
        app = ui.Observatory()
        try:
            app.geometry(f"{width}x{height}+0+0")
            reference = root / "synthetic-ccs-reference.csv"
            logs = root / "synthetic-dbb-log.csv"
            write_csv(reference, ["Signal long name", "Signal short name", "Upload condition"], [
                {"Signal long name": "Speed", "Signal short name": "SPD", "Upload condition": "ignition"},
                {"Signal long name": "Missing", "Signal short name": "MIS", "Upload condition": "ignition"},
                {"Signal long name": "Absent", "Signal short name": "ABS", "Upload condition": "noevent"},
            ])
            write_csv(logs, ["message"], [
                {"message": '{"context":{"triggerOrContext":"ignition"},"data":{"Speed":0}}'},
            ])
            app.set_demo_data(True)
            app.paths["output"] = str(root / "signal_check_results.xlsx")
            app._load_reference(str(reference))
            app._load_logs(str(logs))
            app._set_file("output", "Workbook destination")
            app._update_readiness()

            def screenshot(page: str, name: str | None = None) -> None:
                app.show_page(page)
                for _ in range(5):
                    app.update()
                    time.sleep(.05)
                x, y = app.winfo_rootx(), app.winfo_rooty()
                # All content on this virtual display belongs to the synthetic app.
                image = ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height()),
                                       xdisplay=os.environ["DISPLAY"])
                image.save(output / f"{name or page.lower()}.png")

            screenshot("Analysis")
            app._run()
            deadline = time.monotonic() + 20
            while app.busy and time.monotonic() < deadline:
                app.update()
                time.sleep(.02)
            assert app.summary is not None, "synthetic analysis failed or timed out"
            assert app.table.row_count() == 3
            counts = {key: label.cget("text") for key, label in app.metric_labels.items()}
            assert counts == {"found": "1", "missing": "1", "trigger": "1", "null": "0"}, counts
            # Select the missing signal so the evidence panel shows the log excerpt.
            missing = [iid for iid, _values, key in app.table.rows if key == "missing"]
            app.table.select(missing[0])
            screenshot("Findings")
            app.status_filter.set("Missing", notify=True)
            assert app.table.row_count() == 1
            app.status_filter.set("All", notify=True)
            screenshot("Activity")
            screenshot("Settings")
            assert app.appearance_selector.get() == themes.SKINS["inspection_stamps"]
            app._save_appearance(themes.SKINS["inspection_stamps"])
            assert themes.load_settings()["skin"] == "inspection_stamps"
        finally:
            app.destroy()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=900)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    capture(args.output.resolve(), args.width, args.height)
    print("Inspection stamps: synthetic analysis, findings, activity and settings screenshots passed.")


if __name__ == "__main__":
    main()
