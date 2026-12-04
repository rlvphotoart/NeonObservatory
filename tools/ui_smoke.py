"""Build the desktop window, run a synthetic check, and verify the findings layout.

Needs a display (on Linux: ``xvfb-run python -m tools.ui_smoke``). Not part of CI yet.
Fails if the Evidence panel collapses or the primary actions fall outside the window.
"""

from __future__ import annotations

import csv
import json
import sys
import tempfile
from pathlib import Path

from neon_observatory_macos import Observatory
from signal_checker_core import load_logs_file, load_reference_file


def write_csv(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def check_size(folder: Path, width: int, height: int) -> list[str]:
    reference_path = folder / "reference.csv"
    log_path = folder / "logs.csv"
    write_csv(reference_path, ["Signal long name", "Signal short name", "Upload condition"], [
        {"Signal long name": "Speed", "Signal short name": "SPD", "Upload condition": "ignition"},
        {"Signal long name": "Missing", "Signal short name": "MIS", "Upload condition": "ignition"},
        {"Signal long name": "Absent", "Signal short name": "ABS", "Upload condition": "noevent"},
    ])
    message = json.dumps({"context": {"triggerOrContext": "ignition"}, "data": {"Speed": 0}})
    write_csv(log_path, ["message"], [{"message": message}])

    app = Observatory()
    app.geometry(f"{width}x{height}")
    app.reference = load_reference_file(str(reference_path))
    app.paths["reference"] = str(reference_path)
    app.logs = load_logs_file(str(log_path))
    app.paths["logs"] = str(log_path)
    app.paths["output"] = str(folder / f"report-{width}.xlsx")
    app._update_readiness()
    problems: list[str] = []

    def inside(widget, name: str) -> None:
        bottom = widget.winfo_rooty() + widget.winfo_height() - app.winfo_rooty()
        if not widget.winfo_ismapped() or bottom > app.winfo_height():
            problems.append(f"{width}x{height}: {name} is outside the window")

    def before_run() -> None:
        app.update()
        inside(app.run_button, "Run check")
        app._run()

    def after_run() -> None:
        app.update()
        if app.summary is None:
            problems.append(f"{width}x{height}: analysis did not finish")
        elif app.detail.winfo_width() < 280:
            problems.append(f"{width}x{height}: Evidence panel is {app.detail.winfo_width()} px wide")
        inside(app.open_workbook_button, "Open workbook")
        app.destroy()

    app.after(300, before_run)
    app.after(3000, after_run)
    app.mainloop()
    return problems


def main() -> None:
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as temporary:
        for width, height in ((1360, 880), (960, 680)):
            problems += check_size(Path(temporary), width, height)
    if problems:
        print("\n".join(problems))
        sys.exit(1)
    print("UI smoke test passed at 1360x880 and 960x680.")


if __name__ == "__main__":
    main()
