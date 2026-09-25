"""Exercise file loading, matching, and Excel export without opening the GUI."""

from __future__ import annotations

import csv
import json
import tempfile
from pathlib import Path

from openpyxl import load_workbook

from signal_checker_core import CheckConfig, load_logs_file, load_reference_file, run_signal_check


def write_csv(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        reference_path = folder / "reference.csv"
        write_csv(
            reference_path,
            ["Signal long name", "Signal short name", "Upload condition"],
            [
                {"Signal long name": "Speed", "Signal short name": "SPD", "Upload condition": "ignition"},
                {"Signal long name": "Missing", "Signal short name": "MIS", "Upload condition": "ignition"},
                {"Signal long name": "Absent", "Signal short name": "ABS", "Upload condition": "noevent"},
            ],
        )
        reference = load_reference_file(str(reference_path))

        for format_name in ("standard", "dbb"):
            log_path = folder / f"{format_name}.csv"
            message = json.dumps({"context": {"triggerOrContext": "ignition"}, "data": {"Speed": 0}})
            if format_name == "standard":
                write_csv(log_path, ["triggerOrContext", "message"], [{"triggerOrContext": "ignition", "message": message}])
            else:
                write_csv(log_path, ["message"], [{"message": message}])

            output_path = folder / f"{format_name}.xlsx"
            summary, debug = run_signal_check(
                reference,
                load_logs_file(str(log_path)),
                CheckConfig(str(reference_path), str(log_path), str(output_path), export_debug=True),
            )
            status = dict(zip(summary["Signal short name"], summary["Status"]))
            assert status == {"SPD": "FOUND", "MIS": "SIGNAL NOT FOUND", "ABS": "TRIGGER NOT FOUND"}, status
            speed = summary.loc[summary["Signal short name"] == "SPD"].iloc[0]
            assert speed["Values Seen"] == "0" and speed["Null/Empty Occurrences"] == 0
            assert len(debug) == 2

            workbook = load_workbook(output_path, read_only=True)
            try:
                assert {"Summary", "Debug", "Read Me"}.issubset(workbook.sheetnames)
                assert workbook["Summary"].max_row == 4
            finally:
                workbook.close()

    print("Core smoke test passed for standard and DBB logs, zero values, statuses, and Excel export.")


if __name__ == "__main__":
    main()
