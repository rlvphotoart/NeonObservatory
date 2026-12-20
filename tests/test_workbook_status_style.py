"""Exported Summary status cells carry the stamp colours; their values stay the engine's."""
import csv
import json

from openpyxl import load_workbook

from signal_checker_core import CheckConfig, load_logs_file, load_reference_file, run_signal_check


def write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_summary_status_cells_use_stamp_colours(tmp_path):
    reference = tmp_path / "reference.csv"
    logs = tmp_path / "logs.csv"
    output = tmp_path / "report.xlsx"
    write_csv(reference, ["Signal long name", "Signal short name", "Upload condition"], [
        {"Signal long name": "Speed", "Signal short name": "SPD", "Upload condition": "ignition"},
        {"Signal long name": "Missing", "Signal short name": "MIS", "Upload condition": "ignition"},
        {"Signal long name": "Absent", "Signal short name": "ABS", "Upload condition": "noevent"},
    ])
    message = json.dumps({"context": {"triggerOrContext": "ignition"}, "data": {"Speed": 0}})
    write_csv(logs, ["message"], [{"message": message}])
    run_signal_check(load_reference_file(str(reference)), load_logs_file(str(logs)),
                     CheckConfig(str(reference), str(logs), str(output), export_debug=False))
    sheet = load_workbook(output)["Summary"]
    headers = [cell.value for cell in sheet[1]]
    column = headers.index("Status") + 1
    colours = {}
    for row in range(2, sheet.max_row + 1):
        cell = sheet.cell(row=row, column=column)
        colours[cell.value] = (cell.font.color.rgb[-6:], cell.fill.fgColor.rgb[-6:], cell.font.bold)
    assert colours == {
        "FOUND": ("1F7A4D", "E8F5E9", True),
        "SIGNAL NOT FOUND": ("B8322A", "FDE9E7", True),
        "TRIGGER NOT FOUND": ("94600F", "FFF4CC", True),
    }
