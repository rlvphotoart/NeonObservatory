# Neon Observatory

A local desktop tool for checking vehicle log signals against a CCS reference. It recognizes standard logs and DBB logs, can include a vehicle-specific applicability file, and exports an Excel workbook with Summary, Diagnostics, optional Debug and Custom Applicability, and Read Me sheets. A Long Values sheet is added when a value exceeds Excel's cell limit.

**Built with Python and [Blood](https://blood-lang.org/).** Python runs the interface, the signal matching and most of the report. A small Blood program writes large Debug sheets on Apple Silicon Macs, which made checks with large Debug sheets 3.6 to 4.9 times faster on synthetic logs. [See the measured improvements](docs/BLOOD_IMPROVEMENTS.md)

## Application screenshots

These are captures of the running desktop application using generated synthetic reference and DBB log inputs. They contain no customer data or actual vehicle logs; the header is labelled **Synthetic demo data**. The demonstration uses the three result cases also covered by [`tools/ci_smoke.py`](tools/ci_smoke.py). The screenshots are captured on a Linux virtual display by [`tools/skin_smoke.py`](tools/skin_smoke.py).

### Analysis

Load a CCS reference and standard or DBB logs, optionally add vehicle applicability, and choose the Excel output. The screen confirms input readiness before enabling **Run check** and offers an optional Debug sheet.

![NeonObservatory Analysis with synthetic reference and DBB log inputs ready to run](docs/screenshots/neon-analysis-synthetic.jpg)

### Findings

The completed demonstration shows one found signal, one missing signal, one absent trigger, and zero null or empty values, each as a rubber-stamp mark. Search and the All / Found / Missing / Trigger / Null filter help review the result table; the Evidence panel explains the selected stamp, shows the matching log lines and says what to check next. **Open workbook** opens the exported Excel report.

![NeonObservatory Findings showing the three result statuses and completed Excel export](docs/screenshots/neon-findings-synthetic.jpg)

## Desktop apps

The redesigned macOS and Windows interface is in [`neon_observatory_macos.py`](neon_observatory_macos.py). It provides file validation, run progress, searchable findings, per-signal evidence, and a separate applicability view. The interface uses the **Inspection stamps** design: a paper-coloured workspace, a navy sidebar, and status shown as stamps — FOUND, MISSING, NO TRIGGER, and EMPTY (found, but with null or empty values; the workbook still lists these as `FOUND`). The [UI makeover proposal](design/UI_MAKEOVER_PROPOSAL.md) covers the earlier design rationale.

To run from source:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python neon_observatory_macos.py
```

To build a Mac app on Apple Silicon:

```sh
.venv/bin/python -m pip install pyinstaller pillow
./build_macos.sh
```

The build creates `dist/NeonObservatory-macOS-arm64.zip` containing `NeonObservatory.app`. It is ad hoc signed for local use and is not Apple notarized. Distribution to other Macs would require a Developer ID signature and notarization.

The app version comes from [`VERSION`](VERSION) and is written into the macOS bundle and Windows executable when they are built.

### Faster Debug sheets on Apple Silicon

Reports with more than 200 Debug rows can use a small helper written in [Blood](https://blood-lang.org/), in [`native/xlsx_append`](native/xlsx_append). It writes the remaining Debug rows; Python still does the matching and every other sheet. On synthetic logs, a complete check took 1.5 s instead of 5.5 s with 15,000 Debug rows, and 8.4 s instead of 40.8 s with 120,000. [Results, method and limits](docs/BLOOD_IMPROVEMENTS.md)

The helper is optional and needs macOS 15 or newer. If it is missing or fails, and on Windows, the app writes the same report in Python. `./build_macos.sh` includes it when Blood 0.0.28 is installed. To use it from source:

```sh
(cd native/xlsx_append && ~/.blood/bin/blood test && ~/.blood/bin/blood build -o ../neon-xlsx-append)
```

Blood is early pre-alpha, so its version is pinned and the tests compare both writers cell by cell.

To build a Windows executable on Windows, install the same dependencies plus `pyinstaller` and `pillow`, then run `./build_windows.ps1` in PowerShell. The result is `dist/NeonObservatory.exe`. The executable is not Authenticode signed.

GitHub Actions runs both builds on pushes to `main` and can be started manually from **Actions → Build desktop apps → Run workflow**. Download `NeonObservatory-macOS-arm64` or `NeonObservatory-Windows-x64` from a successful run's artifacts. The macOS artifact contains a ZIP with the `.app`; the Windows artifact contains the `.exe`. GitHub Actions artifacts are build outputs, not Apple notarized or Windows signed releases.

## Analysis inputs

- **CCS reference:** CSV, TSV, XLS, XLSX, or XLSM with `Signal long name`, `Signal short name`, and `Report event` or `Upload condition`.
- **Vehicle logs:** CSV, TSV, XLS, XLSX, or XLSM with `message`. A `triggerOrContext` column is used when present; for DBB logs it is extracted from the JSON message.
- **Vehicle applicability (optional):** XML or table. Its short name is matched with the CCS summary; its trigger helps select the closest summary row but never rejects applicability.
- **Excel report:** an XLSX output path. The default is beside the reference file.

The engine classifies each eligible reference row as `FOUND`, `SIGNAL NOT FOUND`, or `TRIGGER NOT FOUND`. `FOUND` means a matching signal key appeared under the matching trigger. A value of `0` is valid; empty or null values are counted separately. `Reference Row` identifies the original CCS row across Summary, Debug, and Custom Applicability. Diagnostics records how many rows were eligible, skipped, or had unusable triggers or messages.

Header variations in case, spaces, or punctuation are accepted. When `Report event` is empty for a row, the engine uses `Upload condition`. DBB trigger extraction also fills empty `triggerOrContext` cells in mixed logs. Input text such as leading-zero identifiers and literal `NA` is preserved. The report is written to a temporary file and replaced only after it is complete. Choosing an output path that is also an input path is rejected.

For DBB messages, trigger extraction checks `data.triggerOrContext`, `data.trigger`, `data.standardTrigger`, and `data.context`, then the same fields in `_headers` when needed. A legacy `context.triggerOrContext` field is also supported. A nonempty CSV `triggerOrContext` value remains authoritative. Context paths are matched exactly, so `UCD/Context/Ctx_Journey` and `UCD/Context/Ctx_Journey_Without_permit` remain separate events. Signal values are searched in the JSON `data` object.

For Journey logs, the engine also recognizes the CDP names for battery-voltage, external-temperature, 14V-battery-SOC, stop-auto-forbidden, and RPM ranges. For example, `DurationBatteryVoltage_11,8_12,8` matches `durationBatteryVoltageBetween11Dot8And12Dot8`. `NbBrakePedalPressed` matches `numberBrakePedalPressed`. The `Matched Key(s)` and `Match Strategy` columns show which JSON key was used; a value of `0` is still counted as present.

BLMS numeric ranges also match the corresponding CDP `Between…And…` keys for the supported electric-machine, inverter, rear-temperature, and battery-energy families. For example, `Duration_ElecMachineTempDeg_0_60_BLMS` matches `durationElecMachineTempDegBetween0And60Blms`. The CCS `HVBTemperatureMax` and `HVBTemperatureMin` names match `hvBatteryTemperatureMax` and `hvBatteryTemperatureMin`. These are explicit naming aliases; ordinary case differences are already handled by the canonical matcher. A report row should only be treated as found when `Signal Occurrences` is greater than zero.

To run the core regression tests and export smoke test from source:

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m tools.ci_smoke
```

To check the desktop layout (needs a display; on Linux use `xvfb-run`), run `.venv/bin/python -m tools.ui_smoke`. It runs a synthetic check at 1360 × 880 and 960 × 680 and fails if the Evidence panel collapses or **Run check** / **Open workbook** fall outside the window.

The original interface remains available with `python signal_checker.py`. Both interfaces use the same [`signal_checker_core.py`](signal_checker_core.py) matching engine.

## Project case study

[Read the project case study](https://radulucavictor.ro/projects/neonobservatory/) for the workflow problem, my contribution and verification context. See [Radu Luca Victor's professional portfolio](https://radulucavictor.ro/) for engineering delivery, automotive validation, independent digital projects and the full CV.

## Appearance

The app has one appearance, **Inspection stamps**. The earlier dark skins (Observatory Refined, Graphite Pro, Engineering Light, Teal Classic and Legacy Stitch) were retired with this redesign; a saved preference that names one of them opens Inspection stamps instead.

Fonts: the interface uses Libre Franklin and IBM Plex Mono when they are installed, otherwise Segoe UI and Consolas on Windows or Helvetica Neue and Menlo on macOS. The status stamps are PNG images drawn with Saira Stencil One ([`assets/fonts`](assets/fonts), SIL Open Font License) and the icons come from [Lucide](assets/ui/icons-src/LUCIDE-LICENSE.txt) (ISC). Regenerate them with `python tools/make_ui_assets.py` (needs `pillow` and `cairosvg`; not needed to run or build the app).

Preferences live in `~/Library/Application Support/NeonObservatory/settings.json`
on macOS and `%APPDATA%\NeonObservatory\settings.json` on Windows. Missing,
unreadable, corrupt, or unknown preferences fall back to Inspection stamps. Other valid
settings are retained when saving an appearance choice.

Run the complete test suite with `python -m pip install pytest` then
`python -m pytest tests`. On a Linux virtual desktop, `xvfb-run -a -s '-screen 0
1440x1000x24' python -m tools.skin_smoke --output skin-screenshots` runs a synthetic check
and captures Analysis, Findings, Activity and Settings.
The PR verification workflow uploads these images as `skin-screenshots`.
