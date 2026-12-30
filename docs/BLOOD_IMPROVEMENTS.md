# What Blood improved in version 2.3.0

Large Debug sheets are now written by a small [Blood](https://blood-lang.org/) program on Apple Silicon Macs. A complete check with a large Debug sheet runs 3.6 to 4.9 times faster, and the report is the same.

## Measured results

Previous release (`v2026.12.20`) against 2.3.0 (`v2026.12.30`), using the helper from the published Mac app:

| Check | Previous | 2.3.0 | Change |
|---|---:|---:|---|
| 15,000 Debug rows | 5.5 s | 1.5 s | 3.6 times faster |
| 120,000 Debug rows | 40.8 s | 8.4 s | 4.9 times faster |
| 120,000 Debug rows, report size | 78.5 MB | 67.9 MB | 14% smaller |
| Debug sheet off | 1.5 s | 1.5 s | No change |

**How it was measured:** one Apple M3 Mac with 16 GB of memory, Python 3.13.9, pandas 3.1.2 and openpyxl 3.1.5. The logs were synthetic: 300 signals with 600 messages, and 600 signals with 2,400 messages. Times cover matching and export, not loading the input files. They are medians of three runs, except 120,000 rows: one run of the previous release and two of 2.3.0. Real logs will give different numbers.

## Why the export, not the matching

Profiling a check with 15,000 Debug rows showed about 96% of the time in Excel export and 4% in signal matching. The matching rules were therefore left alone.

## How it works

1. Python matches the signals and builds the workbook as before, but writes only the first 200 Debug rows.
2. The Blood helper in [`native/xlsx_append`](../native/xlsx_append) adds the remaining rows to the Debug sheet and extends its filter range.
3. If the helper is missing or fails, Python writes the whole report instead.

## How we know the report is the same

- Tests compare values, cell types, status styles, column widths and filters between both writers.
- The reports from the previous release and 2.3.0 matched for the 15,000-row check.
- 339 workbooks filled with random text matched too. That was a one-off check, not part of the test suite.

## Problem fixed before release

Excel files cannot contain the characters U+FFFE and U+FFFF. In the first version of the helper, one of them after Debug row 200 would have replaced a good report with an unreadable one. A code review found this before the change was merged. The check now stops with an error and keeps the existing report, and a test covers it.

## Limits

- **More memory for very large reports.** With 120,000 Debug rows, Python peaked at about 1.4 GB and the helper at about 1.7 GB, and both run at once while the rows are added. The previous release peaked at about 1.9 GB in total.
- **Apple Silicon only.** The helper needs macOS 15 or newer. Windows still uses Python, so its speed is unchanged.
- **The fallback is silent in the app.** A check that falls back to Python is only slower.
- **Blood is early pre-alpha.** Its version is pinned to 0.0.28, and the build verifies the download's checksum.
