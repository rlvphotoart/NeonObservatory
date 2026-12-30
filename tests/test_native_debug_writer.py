"""The Blood Debug writer must produce the same workbook as the Python writer."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree.ElementTree import ParseError

import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils.exceptions import IllegalCharacterError

import signal_checker_core as core

TEXTS = [
    "plain", "", " lead", "trail ", " ", "\n", "a\r\nb", "x\ry", "tab\tq", "<&>\"'", "]]>", "é😀",
    "=1+1", "#N/A", "#REF!", "_x000D_", "007", "TRUE", "\u00a0x", '{"data": {"a": null}}', "x" * 40_000,
]


def frames(rows: int = 500, extra: str = "") -> tuple[pd.DataFrame, pd.DataFrame]:
    debug = pd.DataFrame({
        "Reference Row": range(2, rows + 2),
        "Extracted Value": [TEXTS[i % len(TEXTS)] for i in range(rows)],
        "Raw Message": [f"message {i}" for i in range(rows - 1)] + [extra],
    })
    return pd.DataFrame({"Signal": ["Speed"], "Status": ["FOUND"]}), debug


def contents(path: Path) -> dict:
    book = load_workbook(path)
    return {
        sheet.title: (
            sheet.dimensions, sheet.freeze_panes, sheet.auto_filter.ref,
            {name: column.width for name, column in sheet.column_dimensions.items()},
            [[(c.value, c.data_type, c.font.b, c.fill.fgColor.rgb) for c in row] for row in sheet.iter_rows()],
        )
        for sheet in book.worksheets
    } | {"names": {s.title: {k: v.attr_text for k, v in s.defined_names.items()} for s in book.worksheets}}


class NativeDebugWriterTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name: str, appender: Path, rows: tuple[pd.DataFrame, pd.DataFrame]) -> Path:
        path = self.folder / name
        with patch.object(core, "NATIVE_APPENDER", appender):
            core.write_output(path, *rows, export_debug=True)
        return path

    @unittest.skipUnless(core.NATIVE_APPENDER.is_file(), "the Blood helper is not built")
    def test_native_workbook_equals_python_workbook(self) -> None:
        python = self.write("python.xlsx", self.folder / "missing", frames())
        with self.assertNoLogs(core.__name__):
            native = self.write("native.xlsx", core.NATIVE_APPENDER, frames())
        self.assertEqual(contents(native), contents(python))

    def test_failing_helper_falls_back_to_python(self) -> None:
        python = self.write("python.xlsx", self.folder / "missing", frames())
        broken = self.folder / "broken"
        broken.write_text("not a program")
        with self.assertLogs(core.__name__, "WARNING"):
            fallback = self.write("fallback.xlsx", broken, frames())
        self.assertEqual(contents(fallback), contents(python))

    def test_helper_error_exit_falls_back_to_python(self) -> None:
        error = subprocess.CalledProcessError(1, "helper")
        with patch.object(core.subprocess, "run", side_effect=error), self.assertLogs(core.__name__, "WARNING"):
            path = self.write("fallback.xlsx", Path(__file__), frames())
        self.assertEqual(load_workbook(path)["Debug"].max_row, 501)

    def test_forbidden_characters_fail_as_before(self) -> None:
        with self.assertRaises(IllegalCharacterError):
            self.write("python.xlsx", self.folder / "missing", frames(extra="bad\x1e"))
        with self.assertLogs(core.__name__, "WARNING"), self.assertRaises(IllegalCharacterError):
            self.write("native.xlsx", Path(__file__), frames(extra="bad\x1e"))
        self.assertEqual(list(self.folder.iterdir()), [])

    @unittest.skipUnless(core.NATIVE_APPENDER.is_file(), "the Blood helper is not built")
    def test_xml_noncharacters_never_replace_a_good_report(self) -> None:
        for character in ("\ufffe", "\uffff"):
            with self.subTest(ascii(character)):
                report = self.write("report.xlsx", core.NATIVE_APPENDER, frames())
                before = report.read_bytes()
                with self.assertLogs(core.__name__, "WARNING"), self.assertRaises(ParseError):
                    self.write("report.xlsx", core.NATIVE_APPENDER, frames(extra=f"bad{character}"))
                self.assertEqual(report.read_bytes(), before)

    def test_lxml_line_endings_use_the_python_writer(self) -> None:
        with patch("openpyxl.xml.LXML", True), patch.object(core.subprocess, "run") as run:
            with self.assertLogs(core.__name__, "WARNING"):
                self.write("report.xlsx", Path(__file__), frames(extra="a\rb"))
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
