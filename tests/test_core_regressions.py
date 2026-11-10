"""Regression tests for input normalization, matching, and safe report export.

Run with ``python -m unittest discover -s tests``. The tests use small local
files so they exercise the same loaders and Excel writer as the desktop app.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from openpyxl import load_workbook

from signal_checker_core import (
    CheckConfig,
    find_signal_in_message,
    load_custom_file,
    load_logs_file,
    load_reference_file,
    normalize_reference_dataframe,
    run_signal_check,
)


class CoreRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)

    def _reference(self, rows: list[dict[str, object]], name: str = "reference.csv") -> Path:
        path = self.folder / name
        pd.DataFrame(rows).to_csv(path, index=False)
        return path

    def _logs(self, rows: list[dict[str, object]], name: str = "logs.csv") -> Path:
        path = self.folder / name
        pd.DataFrame(rows).to_csv(path, index=False)
        return path

    def _run(self, reference_path: Path, logs_path: Path, *, output_path: Path | None = None):
        target = output_path or self.folder / "result.xlsx"
        return run_signal_check(
            load_reference_file(str(reference_path)),
            load_logs_file(str(logs_path)),
            CheckConfig(str(reference_path), str(logs_path), str(target)),
        )

    def test_blank_report_event_uses_upload_condition(self) -> None:
        reference_path = self._reference([
            {
                "Signal long name": "Speed",
                "Signal short name": "SPD",
                "Report event": "",
                "Upload condition": "ignition",
            }
        ])
        logs_path = self._logs([
            {"triggerOrContext": "ignition", "message": json.dumps({"data": {"Speed": 1}})}
        ])

        reference = load_reference_file(str(reference_path))
        self.assertEqual(reference.loc[0, "Report event"], "ignition")
        summary, _ = self._run(reference_path, logs_path)
        self.assertEqual(summary.loc[0, "Status"], "FOUND")
        twice = normalize_reference_dataframe(reference)
        self.assertEqual(twice.loc[0, "Reference trigger source"], "Upload condition")

    def test_accepted_canonical_signal_headers_run_successfully(self) -> None:
        reference_path = self._reference([
            {
                "signal_long_name": "Speed",
                "SIGNAL SHORT NAME": "SPD",
                "report_event": "ignition",
            }
        ])
        logs_path = self._logs([
            {"triggerOrContext": "ignition", "message": json.dumps({"data": {"Speed": 1}})}
        ])

        summary, _ = self._run(reference_path, logs_path)
        self.assertEqual(summary.loc[0, "Signal long name"], "Speed")
        self.assertEqual(summary.loc[0, "Signal short name"], "SPD")
        self.assertEqual(summary.loc[0, "Status"], "FOUND")

    def test_non_object_json_is_an_unmatched_message(self) -> None:
        for raw in ("[]", "null", "42", '"text"'):
            with self.subTest(raw=raw):
                matched, _, _, _ = find_signal_in_message(raw, "Speed")
                self.assertFalse(matched)

        logs_path = self._logs([{"message": raw} for raw in ("[]", "null", "42")])
        logs = load_logs_file(str(logs_path))
        self.assertEqual(logs["triggerOrContext"].tolist(), ["", "", ""])

    def test_blank_standard_trigger_uses_embedded_dbb_trigger(self) -> None:
        message = json.dumps({"context": {"triggerOrContext": "ignition"}, "data": {"Speed": 1}})
        logs_path = self._logs([
            {"triggerOrContext": "", "message": message},
            {"triggerOrContext": None, "message": message},
            {"triggerOrContext": "manual", "message": message},
        ])

        logs = load_logs_file(str(logs_path))
        self.assertEqual(logs["triggerOrContext"].tolist(), ["ignition", "ignition", "manual"])

    def test_dbb_context_in_data_or_headers_keeps_distinct_events(self) -> None:
        journey = "UCD/Context/Ctx_Journey"
        without_permit = "UCD/Context/Ctx_Journey_Without_permit"
        logs_path = self._logs([
            {"message": json.dumps({
                "_headers": {"context": without_permit},
                "data": {"context": journey, "tripEnergyConsumption": 0},
            })},
            {"message": json.dumps({
                "_headers": {"dataProductName": "connected-maintenance-mmc"},
                "data": {"context": without_permit, "engineRunningTime": 10},
            })},
            {"message": json.dumps({
                "_headers": {"context": "header-event"}, "data": {"Speed": 1},
            })},
            {"message": json.dumps({
                "_headers": {"trigger": "header-trigger"},
                "data": {"trigger": "data-trigger", "Speed": 2},
            })},
            {"triggerOrContext": "column-event", "message": json.dumps({
                "data": {"context": journey, "Speed": 3},
            })},
            {"message": json.dumps({
                "_headers": {"dataProductName": "connected-maintenance-mmc"},
                "data": {"context": {"unexpected": "object"}, "Speed": 4},
            })},
        ])

        logs = load_logs_file(str(logs_path))
        self.assertEqual(logs["triggerOrContext"].tolist(), [
            journey, without_permit, "header-event", "data-trigger", "column-event", "",
        ])
        self.assertEqual(logs["Log trigger source"].tolist(), [
            "message", "message", "message", "message", "column", "",
        ])

        reference_path = self._reference([
            {"Signal long name": "TripEnergyConsumption", "Signal short name": "TEC", "Report event": journey},
            {"Signal long name": "EngineRunningTime", "Signal short name": "ERT", "Report event": without_permit},
        ])
        summary, _ = self._run(reference_path, logs_path)
        self.assertEqual(summary["Status"].tolist(), ["FOUND", "FOUND"])
        self.assertEqual(summary["Signal Occurrences"].tolist(), [1, 1])

    def test_output_cannot_replace_an_input_workbook(self) -> None:
        reference_path = self.folder / "reference.xlsx"
        logs_path = self.folder / "logs.xlsx"
        reference_columns = ["Signal long name", "Signal short name", "Report event"]
        log_columns = ["triggerOrContext", "message"]
        pd.DataFrame([["Speed", "SPD", "ignition"]], columns=reference_columns).to_excel(reference_path, index=False)
        pd.DataFrame([["ignition", json.dumps({"data": {"Speed": 1}})]], columns=log_columns).to_excel(logs_path, index=False)
        original_reference = reference_path.read_bytes()
        original_logs = logs_path.read_bytes()

        for input_path, expected_columns in ((reference_path, reference_columns), (logs_path, log_columns)):
            with self.subTest(input_path=input_path.name):
                # An unfixed collision can overwrite the first input. Keep each
                # subcase independent so the second cannot pass for that reason.
                reference_path.write_bytes(original_reference)
                logs_path.write_bytes(original_logs)
                with self.assertRaises(ValueError):
                    self._run(reference_path, logs_path, output_path=input_path)
                self.assertEqual(pd.read_excel(input_path).columns.tolist(), expected_columns)

        custom_path = self.folder / "custom.xlsx"
        pd.DataFrame({"Name": ["SPD;ignition;setting;uid;fresh;private"]}).to_excel(custom_path, index=False)
        with self.assertRaises(ValueError):
            run_signal_check(
                load_reference_file(str(reference_path)),
                load_logs_file(str(logs_path)),
                CheckConfig(str(reference_path), str(logs_path), str(custom_path), custom_path=str(custom_path)),
            )
        self.assertEqual(pd.read_excel(custom_path).columns.tolist(), ["Name"])

    def test_excel_text_starting_with_equals_is_not_a_formula(self) -> None:
        reference_path = self._reference([
            {"Signal long name": "Speed", "Signal short name": "SPD", "Report event": "ignition"}
        ])
        logs_path = self._logs([
            {"triggerOrContext": "ignition", "message": json.dumps({"data": {"Speed": "=1+1"}})}
        ])
        output_path = self.folder / "result.xlsx"
        self._run(reference_path, logs_path, output_path=output_path)

        workbook = load_workbook(output_path)
        self.addCleanup(workbook.close)
        sheet = workbook["Summary"]
        header = [cell.value for cell in sheet[1]]
        cell = sheet.cell(2, header.index("Values Seen") + 1)
        self.assertNotEqual(cell.data_type, "f")
        self.assertIn("=1+1", str(cell.value))

    def test_duplicate_reference_rows_keep_distinct_source_evidence(self) -> None:
        reference_path = self._reference([
            {"Signal long name": "Skipped", "Signal short name": "SKIP", "Report event": ""},
            {"Signal long name": "Speed", "Signal short name": "SPD", "Report event": "ignition"},
            {"Signal long name": "Speed", "Signal short name": "SPD", "Report event": "ignition"},
        ])
        logs_path = self._logs([
            {"triggerOrContext": "ignition", "message": json.dumps({"data": {"Speed": 1}})}
        ])

        summary, debug = self._run(reference_path, logs_path)
        self.assertEqual(summary["Reference Row"].tolist(), [3, 4])
        self.assertEqual(debug["Reference Row"].tolist(), [3, 4])
        self.assertEqual(summary["Status"].tolist(), ["FOUND", "FOUND"])

    def test_zero_is_a_present_non_null_signal_value(self) -> None:
        reference_path = self._reference([
            {"Signal long name": "Speed", "Signal short name": "SPD", "Report event": "ignition"}
        ])
        logs_path = self._logs([
            {"triggerOrContext": "ignition", "message": json.dumps({"data": {"Speed": 0}})}
        ])

        summary, debug = self._run(reference_path, logs_path)
        self.assertEqual(summary.loc[0, "Status"], "FOUND")
        self.assertEqual(summary.loc[0, "Signal Occurrences"], 1)
        self.assertEqual(summary.loc[0, "Null/Empty Occurrences"], 0)
        self.assertEqual(summary.loc[0, "Values Seen"], "0")
        self.assertEqual(debug.loc[0, "Is Null / Empty"], "NO")

    def test_changed_cdp_journey_signal_names_match_their_ccs_rows(self) -> None:
        # Real CCS/CDP naming pairs from the U3302 Journey sample. In
        # particular, commas and negative bounds must map to one exact range.
        aliases = {
            "DurationBatteryVoltage_6_11,8": "durationBatteryVoltageBetween6And11Dot8",
            "DurationBatteryVoltage_11,8_12,8": "durationBatteryVoltageBetween11Dot8And12Dot8",
            "DurationBatteryVoltage_12,8_13,2": "durationBatteryVoltageBetween12Dot8And13Dot2",
            "DurationBatteryVoltage_13,2_13,6": "durationBatteryVoltageBetween13Dot2And13Dot6",
            "DurationBatteryVoltage_13,6_14": "durationBatteryVoltageBetween13Dot6And14",
            "DurationBatteryVoltage_14_14,4": "durationBatteryVoltageBetween14And14Dot4",
            "DurationBatteryVoltage_14,4_14,9": "durationBatteryVoltageBetween14Dot4And14Dot9",
            "DurationBatteryVoltage_14,9_18": "durationBatteryVoltageBetween14Dot9And18",
            "DurationExternalTempRange_-10_0": "durationExternalTempRangeBetweenMinus10And0",
            "DurationExternalTempRange_-20_-10": "durationExternalTempRangeBetweenMinus20AndMinus10",
            "DurationExternalTempRange_-30_-20": "durationExternalTempRangeBetweenMinus30AndMinus20",
            "DurationExternalTempRange_Less_-30": "durationExternalTempRangeLessMinus30",
            "DurationSOC_Battery14V_69_75": "durationSocBattery14VBetween69And75",
            "DurationSOC_Battery14V_75_80": "durationSocBattery14VBetween75And80",
            "DurationSOC_Battery14V_80_85": "durationSocBattery14VBetween80And85",
            "DurationSOC_Battery14V_85_90": "durationSocBattery14VBetween85And90",
            "DurationSOC_Battery14V_90_100": "durationSocBattery14VBetween90And100",
            "DurationStopAutoForbidden_0_1": "durationStopAutoForbiddenBetween0And1",
            "DurationStopAutoForbidden_1_2": "durationStopAutoForbiddenBetween1And2",
            "DurationStopAutoForbidden_2_3": "durationStopAutoForbiddenBetween2And3",
            "NbBrakePedalPressed": "numberBrakePedalPressed",
            "TimeSpentRPMrange_0_1500": "timeSpentRpMrangeBetween0And1500",
            "TimeSpentRPMrange_1500_2000": "timeSpentRpMrangeBetween1500And2000",
            "TimeSpentRPMrange_2000_2500": "timeSpentRpMrangeBetween2000And2500",
            "TimeSpentRPMrange_2500_3000": "timeSpentRpMrangeBetween2500And3000",
            "TimeSpentRPMrange_3000_3500": "timeSpentRpMrangeBetween3000And3500",
            "TimeSpentRPMrange_3500_4000": "timeSpentRpMrangeBetween3500And4000",
            "TimeSpentRPMrange_4000_6000": "timeSpentRpMrangeBetween4000And6000",
            "TimeSpentRPMrange_6000_8000": "timeSpentRpMrangeBetween6000And8000",
        }
        self.assertEqual(len(aliases), 29)
        for long_name, cdp_key in aliases.items():
            with self.subTest(long_name=long_name):
                matched, value, key, strategy = find_signal_in_message(
                    json.dumps({"data": {cdp_key: 0}}), long_name
                )
                self.assertTrue(matched)
                self.assertEqual(value, 0)
                self.assertEqual(key, cdp_key)
                self.assertTrue(strategy.startswith("cdp_"))

        matched, _, _, _ = find_signal_in_message(
            json.dumps({"data": {"durationBatteryVoltageBetween12Dot8And13Dot2": 1}}),
            "DurationBatteryVoltage_11,8_12,8",
        )
        self.assertFalse(matched)

    def test_blms_ranges_and_battery_temperature_match_cdp_keys(self) -> None:
        # Pairs verified in the supplied U323 CCS and CDP logs. A matching
        # reference row must point to its own range, including the V2 variant.
        pairs = {
            "Duration_ElecMachineTempDeg_0_60_BLMS": "durationElecMachineTempDegBetween0And60Blms",
            "Duration_ElecMachineTempDeg_60_70_BLMS": "durationElecMachineTempDegBetween60And70Blms",
            "Duration_HVBatWhPerUSOC_0_10_BLMS": "durationHvBatteryWhPerUsocBetween0And10Blms",
            "Duration_HVBatWhPerUSOC_10_90_BLMS": "durationHvBatteryWhPerUsocBetween10And90Blms",
            "Duration_HVBatWhPerUSOC_90_100_BLMS": "durationHvBatteryWhPerUsocBetween90And100Blms",
            "Duration_InverterTempDegEM_0_60_BLMS": "durationInverterTempDegEmBetween0And60Blms",
            "Duration_InverterTempDegEM_60_70_BLMS": "durationInverterTempDegEmBetween60And70Blms",
            "Duration_PHEV_BLMS_HSG_ElecMachineTemperature_0_60_BLMS": "durationPhevBlmsHsgElecMachineTemperatureBetween0And60Blms",
            "Duration_PHEV_BLMS_HSG_ElecMachineTemperature_60_70_BLMS": "durationPhevBlmsHsgElecMachineTemperatureBetween60And70Blms",
            "Duration_PHEV_BLMS_HSG_InverterTemperature_0_60_BLMS": "durationPhevBlmsHsgInverterTemperatureBetween0And60Blms",
            "Duration_PHEV_BLMS_HSG_InverterTemperature_60_70_BLMS": "durationPhevBlmsHsgInverterTemperatureBetween60And70Blms",
            "Duration_RearInverterTemperature_0_60_BLMS": "durationRearInverterTemperatureBetween0And60Blms",
            "Duration_RearInverterTemperature_60_70_BLMS": "durationRearInverterTemperatureBetween60And70Blms",
            "Duration_RearTemperature_0_60_BLMS": "durationRearTemperatureBetween0And60Blms",
            "Duration_RearTemperature_60_70_BLMS": "durationRearTemperatureBetween60And70Blms",
            "Nb_ElecMachineTempDeg_60_70_BLMS": "nbElecMachineTempDegBetween60And70Blms",
            "Nb_InverterTempDegEM_60_70_BLMS": "nbInverterTempDegEmBetween60And70Blms",
            "Nb_InverterTempDegEM_V2_0_60_BLMS": "nbInverterTempDegEmV2Between0And60Blms",
            "Nb_PHEV_BLMS_HSG_ElecMachineTemperature_0_60_BLMS": "nbPhevBlmsHsgElecMachineTemperatureBetween0And60Blms",
            "Nb_PHEV_BLMS_HSG_ElecMachineTemperature_60_70_BLMS": "nbPhevBlmsHsgElecMachineTemperatureBetween60And70Blms",
            "Nb_PHEV_BLMS_HSG_InverterTemperature_0_60_BLMS": "nbPhevBlmsHsgInverterTemperatureBetween0And60Blms",
            "Nb_PHEV_BLMS_HSG_InverterTemperature_60_70_BLMS": "nbPhevBlmsHsgInverterTemperatureBetween60And70Blms",
            "Nb_RearInverterTemperature_0_60_BLMS": "nbRearInverterTemperatureBetween0And60Blms",
            "Nb_RearInverterTemperature_60_70_BLMS": "nbRearInverterTemperatureBetween60And70Blms",
            "Nb_RearTemperature_0_60_BLMS": "nbRearTemperatureBetween0And60Blms",
            "Nb_RearTemperature_60_70_BLMS": "nbRearTemperatureBetween60And70Blms",
            "HVBTemperatureMax": "hvBatteryTemperatureMax",
            "HVBTemperatureMin": "hvBatteryTemperatureMin",
        }
        self.assertEqual(len(pairs), 28)
        for reference_name, cdp_key in pairs.items():
            with self.subTest(reference_name=reference_name):
                matched, value, key, strategy = find_signal_in_message(
                    json.dumps({"data": {cdp_key: 0}}), reference_name
                )
                self.assertTrue(matched)
                self.assertEqual(value, 0)
                self.assertEqual(key, cdp_key)
                self.assertTrue(strategy.startswith("cdp_"))

        matched, _, _, _ = find_signal_in_message(
            json.dumps({"data": {"durationElecMachineTempDegBetween60And70Blms": 1}}),
            "Duration_ElecMachineTempDeg_0_60_BLMS",
        )
        self.assertFalse(matched)
        matched, _, _, _ = find_signal_in_message(
            json.dumps({"data": {"nbInverterTempDegEmV2Between0And60Blms": 1}}),
            "Nb_InverterTempDegEM_0_60_BLMS",
        )
        self.assertFalse(matched)

    def test_canonical_key_collisions_do_not_depend_on_json_order(self) -> None:
        for data in (
            {"Speed": None, "speed": 5},
            {"speed": 5, "Speed": None},
        ):
            with self.subTest(keys=list(data)):
                matched, value, key, strategy = find_signal_in_message(
                    json.dumps({"data": data}), "Speed"
                )
                self.assertTrue(matched)
                self.assertIsNone(value)
                self.assertEqual(key, "Speed")
                self.assertEqual(strategy, "signal_long_name_exact")

        for data in (
            {"vehicle_speed": 1, "vehicle-speed": 2},
            {"vehicle-speed": 2, "vehicle_speed": 1},
        ):
            with self.subTest(ambiguous_keys=list(data)):
                matched, value, key, strategy = find_signal_in_message(
                    json.dumps({"data": data}), "Vehicle Speed"
                )
                self.assertFalse(matched)
                self.assertIsNone(value)
                self.assertEqual(key, "")
                self.assertEqual(strategy, "ambiguous_data_key")

    def test_long_values_can_be_reassembled_from_excel(self) -> None:
        long_value = "x" * 33_000 + "END"
        reference_path = self._reference([
            {"Signal long name": "Speed", "Signal short name": "SPD", "Report event": "ignition"}
        ])
        logs_path = self._logs([
            {"triggerOrContext": "ignition", "message": json.dumps({"data": {"Speed": long_value}})}
        ])
        output_path = self.folder / "result.xlsx"

        summary, _ = self._run(reference_path, logs_path, output_path=output_path)
        self.assertEqual(summary.loc[0, "Values Seen"], long_value)
        workbook = load_workbook(output_path, read_only=True)
        self.addCleanup(workbook.close)
        self.assertIn("Long Values", workbook.sheetnames)
        exported_summary = pd.read_excel(output_path, sheet_name="Summary")
        self.assertIn("Long Values", exported_summary.loc[0, "Values Seen"])
        parts = pd.read_excel(output_path, sheet_name="Long Values")
        source_parts = parts.loc[
            (parts["Source sheet"] == "Summary")
            & (parts["Source row"] == 2)
            & (parts["Source column"] == "Values Seen")
        ].sort_values("Part")
        self.assertGreater(len(source_parts), 1)
        self.assertEqual("".join(source_parts["Text"].tolist()), long_value)

    def test_table_loader_preserves_leading_zeroes_and_na_text(self) -> None:
        reference_path = self._reference([
            {"Signal long name": "00123", "Signal short name": "0007", "Report event": "NA"}
        ])
        logs_path = self._logs([
            {"triggerOrContext": "NA", "message": json.dumps({"data": {"00123": "000"}})}
        ])
        custom_path = self.folder / "custom.csv"
        pd.DataFrame({"Name": ["0007;NA;setting;00042;fresh;private"]}).to_csv(custom_path, index=False)

        reference = load_reference_file(str(reference_path))
        self.assertEqual(reference.loc[0, "Signal long name"], "00123")
        self.assertEqual(reference.loc[0, "Signal short name"], "0007")
        self.assertEqual(reference.loc[0, "Report event"], "NA")
        custom = load_custom_file(str(custom_path))
        self.assertEqual(custom.loc[0, "Custom Signal short name"], "0007")
        self.assertEqual(custom.loc[0, "Custom UID"], "00042")

        summary, _ = self._run(reference_path, logs_path)
        self.assertEqual(summary.loc[0, "Status"], "FOUND")
        self.assertEqual(summary.loc[0, "Values Seen"], "000")

    def test_no_eligible_reference_rows_fail_before_export(self) -> None:
        reference_path = self._reference([
            {"Signal long name": "Speed", "Signal short name": "SPD", "Report event": ""},
            {"Signal long name": "", "Signal short name": "SPD", "Report event": "ignition"},
        ])
        logs_path = self._logs([
            {"triggerOrContext": "ignition", "message": json.dumps({"data": {"Speed": 1}})}
        ])
        output_path = self.folder / "result.xlsx"

        with self.assertRaisesRegex(ValueError, "No eligible reference rows"):
            self._run(reference_path, logs_path, output_path=output_path)
        self.assertFalse(output_path.exists())

    def test_no_usable_log_triggers_fail_before_export(self) -> None:
        reference_path = self._reference([
            {"Signal long name": "Speed", "Signal short name": "SPD", "Report event": "ignition"}
        ])
        logs_path = self._logs([{"message": json.dumps({"data": {"Speed": 1}})}])
        output_path = self.folder / "result.xlsx"

        with self.assertRaisesRegex(ValueError, "No usable log triggers"):
            self._run(reference_path, logs_path, output_path=output_path)
        self.assertFalse(output_path.exists())

    def test_failed_formatting_preserves_existing_report(self) -> None:
        reference_path = self._reference([
            {"Signal long name": "Speed", "Signal short name": "SPD", "Report event": "ignition"}
        ])
        logs_path = self._logs([
            {"triggerOrContext": "ignition", "message": json.dumps({"data": {"Speed": 1}})}
        ])
        output_path = self.folder / "result.xlsx"
        pd.DataFrame({"Existing report": ["keep me"]}).to_excel(output_path, index=False)
        original = output_path.read_bytes()

        with patch("signal_checker_core.auto_format_excel", side_effect=RuntimeError("format failed")):
            with self.assertRaisesRegex(RuntimeError, "format failed"):
                self._run(reference_path, logs_path, output_path=output_path)

        self.assertEqual(output_path.read_bytes(), original)
        self.assertEqual(pd.read_excel(output_path).loc[0, "Existing report"], "keep me")
        self.assertEqual(sorted(path.name for path in self.folder.glob("*.xlsx")), ["result.xlsx"])

    @unittest.skipUnless(os.name == "posix", "POSIX file permissions")
    def test_atomic_export_preserves_report_permissions(self) -> None:
        reference_path = self._reference([
            {"Signal long name": "Speed", "Signal short name": "SPD", "Report event": "ignition"}
        ])
        logs_path = self._logs([
            {"triggerOrContext": "ignition", "message": json.dumps({"data": {"Speed": 1}})}
        ])
        output_path = self.folder / "result.xlsx"

        # Match the mode an ordinary new file receives under this process's umask.
        ordinary_path = self.folder / "ordinary.txt"
        ordinary_path.write_text("ordinary")
        ordinary_mode = stat.S_IMODE(ordinary_path.stat().st_mode)
        self._run(reference_path, logs_path, output_path=output_path)
        self.assertEqual(stat.S_IMODE(output_path.stat().st_mode), ordinary_mode)

        os.chmod(output_path, 0o640)
        self._run(reference_path, logs_path, output_path=output_path)
        self.assertEqual(stat.S_IMODE(output_path.stat().st_mode), 0o640)


if __name__ == "__main__":
    unittest.main()
