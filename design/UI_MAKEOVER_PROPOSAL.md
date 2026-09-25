# Neon Observatory — UI makeover proposal

## Product direction

Make Neon Observatory a **validation workbench** for one vehicle log analysis at a time. The first question on screen should be “What do I need to load and check?” The first question after a run should be “Which signals need investigation, and why?” Keep the deterministic matching engine and local desktop workflow; replace the current console-first presentation with a clear path from inputs to evidence.

This proposal is based on the repository at commit `456d328`. The first functional macOS implementation is [neon_observatory_macos.py](../neon_observatory_macos.py). It preserves the existing matching engine and implements the core Analysis, Findings, and Activity views. The specifications below also describe further refinements for a complete product release.

## What exists today

| Current behavior | Evidence | Design implication |
| --- | --- | --- |
| Desktop app built with Python and CustomTkinter; five pages: Dashboard, Live Stream, Signal Analysis, File Explorer, Settings. | `signal_checker.py`, `_build_sidebar`, `_build_main_container` | Keep a desktop-sized information density, but organize navigation around the analyst's tasks. |
| Required inputs are a reference table and logs table; a custom applicability file is optional. | `signal_checker.py`, `load_reference`, `load_logs`, `choose_custom`; `signal_checker_core.py`, `CheckConfig` | Make required and optional inputs explicit; validate each before Run. |
| Reference accepts `Report event` or `Upload condition`. Logs accept a `message` column and can derive `triggerOrContext` from DBB JSON. | `signal_checker_core.py`, `normalize_reference_dataframe`, `validate_logs_columns`, `enrich_dbb_logs_if_needed` | Show detected format, mapped trigger source, row counts, and parsing issues at import. |
| Result statuses are `FOUND`, `SIGNAL NOT FOUND`, and `TRIGGER NOT FOUND`; rows also contain occurrence counts, null counts, matched keys, strategies, and values. | `signal_checker_core.py`, `run_signal_check` | These fields should be inspectable in the app, with an evidence panel per signal. |
| Detailed results go to Excel sheets: Summary, optional Debug, optional Custom Applicability, Read Me. | `signal_checker_core.py`, `write_output` | Keep Excel export, but make review possible before opening Excel. |
| “Live Stream” is an in-memory log of this app's execution, mirrored in several text boxes. | `signal_checker.py`, `_log`, `_refresh_log_widgets` | Rename it **Run activity** and put it in a collapsible drawer; do not imply live vehicle telemetry. |
| Custom applicability is matched by short name; the custom trigger helps select the most relevant summary row but never rejects applicability. | `signal_checker_core.py`, `build_custom_applicability_sheet` | Give it a distinct view and explain the matching rule near the result. |

## Main experience

```text
New analysis → Load & validate inputs → Run check → Review findings → Inspect evidence → Export workbook
```

### Navigation

1. **Analysis**: the default workbench. Input files, readiness checks, run controls, and progress.
2. **Findings**: summary table, filters, search, detail drawer, and custom applicability tab. Available after a run.
3. **Activity**: a collapsible panel or secondary page for execution messages and errors, labeled as run activity.
4. **Settings**: appearance, export defaults, and local preferences.

“Dashboard” becomes the top section of Analysis and Findings, where counts have context. “File Explorer” becomes inline actions on the input and output cards. Help lives beside each step and in a small Help menu.

## Screen specifications

### 1. Analysis workbench

- Header: **New analysis**; brief instruction; primary action **Run check**, disabled until both required inputs validate and an output location is available.
- Input stepper: **Reference → Logs → Optional applicability → Output**. Each card shows filename, size/row count if known, detected format, validation state, and actions to replace, preview, or reveal in folder.
- Reference preview: source column used (`Report event` or `Upload condition`), total rows, eligible rows, and missing required columns if any.
- Logs preview: standard/DBB detection, total rows, usable trigger rows, unparseable `message` rows, and a sample of trigger names. These metrics need implementation; the current UI shows only row counts and a text preview.
- Optional applicability: clearly labeled “For this vehicle”; explain that it uses short names and does not exclude CCS signals. Show imported row count and any unmatched short names once analysis runs.
- Output: prefilled XLSX path; option **Include debug sheet** with a plain explanation (“one row per matching trigger occurrence”).
- Running state: determinate progress `processed / eligible`, current signal, elapsed time, activity drawer, and prevention of duplicate runs. The engine already sends `Processing n/total` strings; expose those as structured progress data.
- Failure state: preserve loaded inputs; show the failed step, exact parser/export error, and a retry action.

### 2. Findings overview

- Top summary: **Found**, **Signal missing under trigger**, **Trigger absent**, **Null/empty values**. Show counts with denominators. Rename the current “Signal Health” to **Found rate** and label its formula `FOUND / eligible signals`. Avoid treating it as a quality score.
- Results table columns: Status, Signal long name, Short name, Trigger, Trigger occurrences, Signal occurrences, Null/empty, Values preview. Search signal and trigger; filter by status, null values, and applicability; sort columns.
- Row selection opens a detail panel: reference metadata, exact trigger, status explanation, matched key(s), alias/match strategy, ordered values, and per-occurrence evidence from Debug when available.
- Empty states: before run (“Run an analysis to see findings”), zero eligible signals (“No reference rows have both a trigger and long name”), and zero matches (“No triggers from the reference appeared in these logs”).
- A sticky export action exposes the actual workbook path and its sheet list. Keep the existing Excel workbook as the shareable artifact.

### 3. Custom applicability view

- Separate tab inside Findings, shown only when a custom file is supplied.
- Table: custom short name, custom trigger, matched CCS signal, summary status, applicability status, source file.
- Explain in the panel: “Short name matches Custom to CCS. A matching custom trigger selects the closest summary row when available; a different trigger does not make the signal inapplicable.”
- Preserve the distinction between **applicable but absent from CCS summary**, **trigger absent**, **signal absent**, and **present**. Do not collapse these into the three main statuses.

### 4. Activity and settings

- Activity is an execution timeline with timestamps, progress, warnings, and export completion. Search/copy logs and reveal the output folder. This is local run history only unless persistence is added later.
- Settings: system/dark/light theme, default debug export, output folder preference. Current settings are session-scoped; persistence would be a separate implementation decision.

## Visual system

**Tone:** precise analysis instrument, calm enough for long working sessions. Keep the Neon identity through one restrained cyan accent instead of applying bright color to every heading.

| Token | Dark concept | Use |
| --- | --- | --- |
| Canvas | `#0B1117` | App background |
| Surface | `#121B24` | Cards, panels |
| Raised surface | `#192631` | Hover, selected row |
| Border | `#2D414C` | Dividers and inputs |
| Primary text | `#E9F2F5` | Headings, data |
| Secondary text | `#A8BCC5` | Labels, help |
| Accent | `#58D6D1` | Primary action, focus |
| Found | `#75D6AC` | Found result |
| Signal missing | `#F2C879` | Investigation needed |
| Trigger absent | `#F58F8F` | Absent trigger |

- Type: readable UI sans serif; 15–16 px equivalent for main content, 13–14 px for metadata, tabular numerals for counts, monospace only for JSON keys and raw evidence.
- Spacing: 8 px base scale, 16–24 px card padding, 32 px major section gap. Limit long lines to roughly 70–85 characters.
- Density: compact table with 44 px minimum rows; detail drawer at least 380 px wide on a 1440 px desktop window.
- Status must be represented by label and icon/shape as well as color. Reserve uppercase for small section labels, not all navigation and form copy.
- Light and dark themes require separate token sets; the current fixed dark color constants would override parts of CustomTkinter's appearance setting.
- Responsive desktop layout: three columns at 1440 px; two at 1220 px; one stacked column and horizontal table scrolling below about 1000 px. Lower the hard minimum width if practical.

## Content changes

| Current copy | Proposed copy | Reason |
| --- | --- | --- |
| `COMMAND_CENTER` | `Neon Observatory` | Clear product identity. |
| `Signal Analysis` | `Analysis` | Shorter task label. |
| `Live Stream` | `Run activity` | Accurately describes session events. |
| `RUN CHECK` | `Run check` | Standard action casing. |
| `Signal Health` | `Found rate` | Names the actual `FOUND / total` measure. |
| `Reference file (CCS base)` | `CCS reference` | Clear input role; schema help is nearby. |
| `Logs file (CDP / vehicle)` | `Vehicle logs` | Clear input role; detected format shown separately. |
| `Custom applicability file` | `Vehicle applicability (optional)` | States relevance and optionality. |
| `SYSTEM TERMINAL` | `Run activity` | Human-readable and truthful. |

## Accessibility and interaction rules

- All actions must be reachable by keyboard, with visible focus. Use native file dialogs and standard shortcuts where possible.
- Do not rely on colored text to communicate pass/fail. Announce validation errors next to the input that caused them.
- Keep minimum contrast near WCAG AA for body text (4.5:1); check both themes during implementation.
- Provide screen-reader labels for icon-only controls, table headers, status badges, and progress.
- Progress and errors should remain visible when navigating between views; avoid interruptive success modal dialogs. Use a persistent completion banner with **Review findings** and **Open workbook**.
- Truncate paths visually but expose full path via tooltip and copy action.

## Implementation approach

1. **Foundation:** extract design tokens and shared card, button, status, and input components in CustomTkinter. Move UI state and analysis state into explicit models. Preserve `signal_checker_core.py` matching rules.
2. **Input workbench:** build input cards, validation summaries, structured progress events, and in-context errors. Make output path and debug setting visible before Run.
3. **Findings:** render `summary_df` in a sortable/filterable table and a detail panel. Keep `debug_df` in memory for occurrence evidence. Add the custom applicability frame to the return value or read it from the generated workbook; returning it directly is preferable.
4. **Export and polish:** completion state, workbook and folder actions, activity drawer, light theme, keyboard navigation, resizing, and accessibility review.

The current repository has no UI tests or sample files. Before implementation, create small synthetic standard-log, DBB-log, and Custom XML/CSV fixtures covering all statuses, zero values, null values, duplicate triggers, and invalid JSON. Use them to verify that the redesigned UI does not change the engine's meaning.

## Acceptance criteria

- A first-time user can identify the two required files, optional applicability file, and output path without opening Help.
- Run stays unavailable until inputs pass schema validation and output path is set; failures identify the specific field or file.
- After a run, every Summary row can be found in the app by search or filter and its status can be explained from evidence.
- Counts in the header match exported Summary rows; “Found rate” displays its denominator.
- Optional Custom Applicability rows and statuses remain separately accessible and match the exported sheet.
- The Excel workbook retains Summary, optional Debug, optional Custom Applicability, and Read Me sheets with current column names and logic.
- A user can finish the core workflow at the current desktop minimum size without clipped controls, and keyboard navigation reaches every main action.
