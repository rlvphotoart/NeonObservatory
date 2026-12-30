from __future__ import annotations

import json
import logging
import os
import re
import secrets
import stat
import subprocess
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd


DEFAULT_OUTPUT_NAME = "signal_check_results.xlsx"

SIGNAL_LONG_COLUMN = "Signal long name"
SIGNAL_SHORT_COLUMN = "Signal short name"
SIGNAL_NAME_COLUMN = "Signal name"

# Internal canonical name used by the engine.
# The app now accepts either "Report event" or "Upload condition" in the reference file.
TRIGGER_COLUMN = "Report event"
REFERENCE_TRIGGER_ALIASES = ["Report event", "Upload condition"]

REFERENCE_REQUIRED_BASE = [SIGNAL_LONG_COLUMN, SIGNAL_SHORT_COLUMN]
LOGS_REQUIRED = ["triggerOrContext", "message"]

# Important: 0 is a valid value, not empty.
NULL_STRINGS = {"", "null", "none", "empty", "[null]", "nan", "n/a", "na"}

# CCS range labels and the CDP JSON keys describe the same measurement using
# different, stable naming conventions. Keep these families narrow so a range
# cannot accidentally match an unrelated signal in the same message.
CDP_RANGE_PREFIXES = {
    "DurationBatteryVoltage": "durationBatteryVoltage",
    "DurationExternalTempRange": "durationExternalTempRange",
    "DurationSOC_Battery14V": "durationSocBattery14V",
    "DurationStopAutoForbidden": "durationStopAutoForbidden",
    "TimeSpentRPMrange": "timeSpentRpMrange",
}

# The BLMS CCS ranges use numeric bounds; CDP spells those bounds out. Keep
# this list explicit so unrelated underscore-separated names never gain a
# speculative match. The battery energy name also expands HVBat to HvBattery.
CDP_BLMS_RANGE_STEMS = {
    "Duration_ElecMachineTempDeg": "durationElecMachineTempDeg",
    "Duration_HVBatWhPerUSOC": "durationHvBatteryWhPerUsoc",
    "Duration_InverterTempDegEM": "durationInverterTempDegEm",
    "Duration_PHEV_BLMS_HSG_ElecMachineTemperature": "durationPhevBlmsHsgElecMachineTemperature",
    "Duration_PHEV_BLMS_HSG_InverterTemperature": "durationPhevBlmsHsgInverterTemperature",
    "Duration_RearInverterTemperature": "durationRearInverterTemperature",
    "Duration_RearTemperature": "durationRearTemperature",
    "Nb_ElecMachineTempDeg": "nbElecMachineTempDeg",
    "Nb_InverterTempDegEM": "nbInverterTempDegEm",
    "Nb_InverterTempDegEM_V2": "nbInverterTempDegEmV2",
    "Nb_PHEV_BLMS_HSG_ElecMachineTemperature": "nbPhevBlmsHsgElecMachineTemperature",
    "Nb_PHEV_BLMS_HSG_InverterTemperature": "nbPhevBlmsHsgInverterTemperature",
    "Nb_RearInverterTemperature": "nbRearInverterTemperature",
    "Nb_RearTemperature": "nbRearTemperature",
}

CDP_EXACT_ALIASES = {
    "HVBTemperatureMax": "hvBatteryTemperatureMax",
    "HVBTemperatureMin": "hvBatteryTemperatureMin",
}


@dataclass
class CheckConfig:
    reference_path: str
    logs_path: str
    output_path: str
    export_debug: bool = True
    custom_path: Optional[str] = None


def read_table(file_path: str) -> pd.DataFrame:
    suffix = Path(file_path).suffix.lower()
    if suffix in {".xlsx", ".xls", ".xlsm"}:
        return pd.read_excel(file_path, dtype=str, keep_default_na=False)
    if suffix == ".csv":
        return pd.read_csv(file_path, dtype=str, keep_default_na=False)
    if suffix == ".tsv":
        return pd.read_csv(file_path, sep="\t", dtype=str, keep_default_na=False)
    raise ValueError(f"Unsupported file type: {suffix}")


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\u00a0", " ").strip()
    text = re.sub(r"\s+", " ", text)
    return text


def canonical_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", normalize_text(value).lower())


def _normalized_columns(df: pd.DataFrame) -> list[str]:
    return [normalize_text(c) for c in df.columns]


def _find_column_name(df: pd.DataFrame, candidates: list[str]) -> Optional[str]:
    """
    Finds a column by exact normalized name first, then by canonical name.
    This allows small variations like extra spaces/case differences.
    """
    normalized_map = {normalize_text(c): c for c in df.columns}

    for candidate in candidates:
        candidate_norm = normalize_text(candidate)
        if candidate_norm in normalized_map:
            return normalized_map[candidate_norm]

    canonical_map = {canonical_key(c): c for c in df.columns}
    for candidate in candidates:
        candidate_key = canonical_key(candidate)
        if candidate_key in canonical_map:
            return canonical_map[candidate_key]

    return None


def _get_reference_trigger_source(df: pd.DataFrame) -> Optional[str]:
    return _find_column_name(df, REFERENCE_TRIGGER_ALIASES)


def normalize_reference_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """
    Normalizes reference files to the internal schema expected by the engine.

    Supported reference trigger columns:
      - Report event
      - Upload condition

    Internally both are mapped to:
      - Report event

    If both columns exist, "Report event" stays the primary source and empty
    values are filled from "Upload condition".
    """
    df = df.copy()
    df = df.rename(columns=lambda x: normalize_text(x))

    for target in (SIGNAL_LONG_COLUMN, SIGNAL_SHORT_COLUMN, SIGNAL_NAME_COLUMN):
        source = _find_column_name(df, [target])
        if source is not None and source != target and target not in df.columns:
            df = df.rename(columns={source: target})

    report_source = _find_column_name(df, [TRIGGER_COLUMN])
    upload_source = _find_column_name(df, ["Upload condition"])
    if report_source is None and upload_source is None:
        return df

    report_values = (
        df[report_source].fillna("").map(normalize_text)
        if report_source is not None else pd.Series("", index=df.index)
    )
    upload_values = (
        df[upload_source].fillna("").map(normalize_text)
        if upload_source is not None else pd.Series("", index=df.index)
    )
    use_report = report_values != ""
    df[TRIGGER_COLUMN] = report_values.where(use_report, upload_values)
    if upload_source is not None:
        source = use_report.map(
            {True: "Report event", False: "Upload condition"}
        ).where(df[TRIGGER_COLUMN] != "", "")
        if "Reference trigger source" in df.columns:
            existing = df["Reference trigger source"].fillna("").map(normalize_text)
            source = source.where(existing == "", existing)
        df["Reference trigger source"] = source

    return df


def is_null_like(value: Any) -> bool:
    if value is None:
        return True

    try:
        if pd.isna(value):
            return True
    except Exception:
        pass

    if isinstance(value, list):
        if len(value) == 0:
            return True
        return all(is_null_like(item) for item in value)

    if isinstance(value, tuple):
        if len(value) == 0:
            return True
        return all(is_null_like(item) for item in value)

    if isinstance(value, str):
        text = value.strip().lower()
        return text in NULL_STRINGS

    return False


def clean_for_excel(value: Any) -> str:
    if isinstance(value, (dict, list, tuple)):
        try:
            return json.dumps(value, ensure_ascii=False)
        except Exception:
            return str(value)
    if value is None:
        return ""
    return str(value)


def _cdp_range_number(value: str) -> Optional[str]:
    """Convert one CCS range bound, e.g. -11,8 -> Minus11Dot8."""
    if not re.fullmatch(r"-?\d+(?:,\d+)?", value):
        return None
    return ("Minus" if value.startswith("-") else "") + value.lstrip("-").replace(",", "Dot")


def _cdp_range_alias(signal_long_name: str) -> Optional[str]:
    for ccs_prefix, cdp_prefix in CDP_RANGE_PREFIXES.items():
        prefix = f"{ccs_prefix}_"
        if not signal_long_name.startswith(prefix):
            continue
        suffix = signal_long_name[len(prefix):]
        if ccs_prefix == "DurationExternalTempRange" and suffix.startswith("Less_"):
            bound = _cdp_range_number(suffix[len("Less_"):])
            return f"{cdp_prefix}Less{bound}" if bound is not None else None
        bounds = suffix.split("_")
        if len(bounds) != 2:
            return None
        lower, upper = (_cdp_range_number(bound) for bound in bounds)
        if lower is not None and upper is not None:
            return f"{cdp_prefix}Between{lower}And{upper}"
        return None
    return None


def _cdp_blms_range_alias(signal_long_name: str) -> Optional[str]:
    match = re.fullmatch(r"(.+)_(-?\d+(?:,\d+)?)_(-?\d+(?:,\d+)?)_BLMS", signal_long_name)
    if match is None:
        return None
    stem, lower_bound, upper_bound = match.groups()
    cdp_stem = CDP_BLMS_RANGE_STEMS.get(stem)
    lower = _cdp_range_number(lower_bound)
    upper = _cdp_range_number(upper_bound)
    if cdp_stem is None or lower is None or upper is None:
        return None
    return f"{cdp_stem}Between{lower}And{upper}Blms"


def candidate_keys_from_reference(
    signal_long_name: str,
    signal_short_name: str = "",
    signal_name: str = "",
) -> list[tuple[str, str]]:
    """
    Returns deterministic candidates only.
    Each item: (candidate_key, strategy)
    """
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(candidate: str, strategy: str) -> None:
        candidate = normalize_text(candidate)
        if candidate and candidate not in seen:
            seen.add(candidate)
            candidates.append((candidate, strategy))

    long_name = normalize_text(signal_long_name)
    short_name = normalize_text(signal_short_name)
    full_signal_name = normalize_text(signal_name)

    if long_name:
        add(long_name, "signal_long_name_exact")
        add(long_name[:1].lower() + long_name[1:] if long_name else long_name, "signal_long_name_lower_first")
        add(long_name.replace("_", ""), "signal_long_name_no_underscore")

        cdp_range_alias = _cdp_range_alias(long_name)
        if cdp_range_alias:
            add(cdp_range_alias, "cdp_range_alias")
        cdp_blms_alias = _cdp_blms_range_alias(long_name)
        if cdp_blms_alias:
            add(cdp_blms_alias, "cdp_blms_range_alias")
        if long_name in CDP_EXACT_ALIASES:
            add(CDP_EXACT_ALIASES[long_name], "cdp_exact_alias")
        if long_name == "NbBrakePedalPressed":
            add("numberBrakePedalPressed", "cdp_brake_pedal_alias")

        if long_name.startswith("DurationSpeedRange_"):
            suffix = long_name.replace("DurationSpeedRange_", "", 1)
            if suffix == "0":
                add("durationSpeedRange0", "duration_speed_special")
            elif suffix == "More_120":
                add("durationSpeedRangeMore120", "duration_speed_special")
            else:
                parts = suffix.split("_")
                if len(parts) == 2 and all(part.isdigit() for part in parts):
                    add(f"durationSpeedRangeBetween{parts[0]}And{parts[1]}", "duration_speed_special")

    if short_name:
        add(short_name, "signal_short_name_exact")

    if full_signal_name:
        add(full_signal_name.split("/")[-1], "signal_name_leaf")

    return candidates


def build_data_key_index(data_dict: dict[str, Any]) -> dict[str, list[str]]:
    """Map a canonical key to every original key, preserving collisions."""
    index: dict[str, list[str]] = defaultdict(list)
    for key in data_dict:
        index[canonical_key(key)].append(key)
    return index


@dataclass
class PreparedMessage:
    raw: str
    data: Optional[dict[str, Any]]
    key_index: dict[str, list[str]]
    error: str = ""


def prepare_message(raw_message: Any) -> PreparedMessage:
    if not isinstance(raw_message, str) or not raw_message.strip():
        return PreparedMessage("" if raw_message is None else str(raw_message), None, {}, "empty_message")
    try:
        payload = json.loads(raw_message)
    except (TypeError, ValueError):
        return PreparedMessage(raw_message, None, {}, "invalid_json")
    if not isinstance(payload, dict):
        return PreparedMessage(raw_message, None, {}, "non_object_json")
    data = payload.get("data")
    if not isinstance(data, dict):
        return PreparedMessage(raw_message, None, {}, "missing_data_dict")
    return PreparedMessage(raw_message, data, build_data_key_index(data))


def find_signal_in_prepared_message(
    message: PreparedMessage,
    signal_long_name: str,
    signal_short_name: str = "",
    signal_name: str = "",
) -> tuple[bool, Any, str, str]:
    if message.data is None:
        return False, None, "", message.error

    candidates = candidate_keys_from_reference(signal_long_name, signal_short_name, signal_name)
    for candidate, strategy in candidates:
        if candidate in message.data:
            return True, message.data[candidate], candidate, strategy

    ambiguous = False
    for candidate, strategy in candidates:
        matches = message.key_index.get(canonical_key(candidate), [])
        if len(matches) == 1:
            key = matches[0]
            return True, message.data[key], key, f"{strategy}_canonical"
        if len(matches) > 1:
            case_matches = [key for key in matches if key.casefold() == candidate.casefold()]
            if len(case_matches) == 1:
                key = case_matches[0]
                return True, message.data[key], key, f"{strategy}_casefold"
            ambiguous = True

    return False, None, "", "ambiguous_data_key" if ambiguous else "no_matching_data_key"


def find_signal_in_message(
    raw_message: str,
    signal_long_name: str,
    signal_short_name: str = "",
    signal_name: str = "",
) -> tuple[bool, Any, str, str]:
    """
    Returns:
        matched(bool),
        value(any),
        matched_key(str),
        strategy(str)
    """
    return find_signal_in_prepared_message(
        prepare_message(raw_message), signal_long_name, signal_short_name, signal_name
    )


def validate_reference_columns(df: pd.DataFrame) -> None:
    df = df.rename(columns=lambda x: normalize_text(x))

    missing_base = [
        required for required in REFERENCE_REQUIRED_BASE
        if _find_column_name(df, [required]) is None
    ]

    trigger_source = _get_reference_trigger_source(df)

    errors: list[str] = []
    if missing_base:
        errors.extend(missing_base)

    if trigger_source is None:
        errors.append("Report event OR Upload condition")

    if errors:
        raise ValueError(f"Reference file is missing required columns: {errors}")


def validate_logs_columns(df: pd.DataFrame) -> None:
    if _find_column_name(df, ["message"]) is not None:
        return
    raise ValueError("Logs file is missing required column: message")


def _extract_trigger_from_message(raw_message: Any) -> str:
    """
    Extract trigger from DBB-style JSON message payload.
    Priority:
      1. context.triggerOrContext
      2. data.triggerOrContext / trigger / standardTrigger / context
      3. _headers.triggerOrContext / trigger / standardTrigger / context
      4. root.triggerOrContext

    DBB context messages can store their event in data.context while trigger
    messages use data.trigger. Keep event strings exact: Ctx_Journey and
    Ctx_Journey_Without_permit are different reference triggers.
    """
    if not isinstance(raw_message, str) or not raw_message.strip():
        return ""

    try:
        payload = json.loads(raw_message)
    except Exception:
        return ""

    if not isinstance(payload, dict):
        return ""

    def first_string(container: Any, keys: tuple[str, ...]) -> str:
        if not isinstance(container, dict):
            return ""
        for key in keys:
            value = container.get(key)
            if isinstance(value, str):
                value = normalize_text(value)
                if value:
                    return value
        return ""

    context = first_string(payload.get("context"), ("triggerOrContext",))
    if context:
        return context

    fields = ("triggerOrContext", "trigger", "standardTrigger", "context")
    for section in (payload.get("data"), payload.get("_headers")):
        trigger = first_string(section, fields)
        if trigger:
            return trigger

    return first_string(payload, ("triggerOrContext",))


def enrich_dbb_logs_if_needed(df: pd.DataFrame) -> pd.DataFrame:
    """
    Supports DBB-style logs where triggerOrContext is embedded in JSON inside `message`.
    If `triggerOrContext` already exists, the dataframe is returned normalized only.
    """
    df = df.copy()
    df = df.rename(columns=lambda x: normalize_text(x))
    message_source = _find_column_name(df, ["message"])
    trigger_source = _find_column_name(df, ["triggerOrContext"])
    if message_source is not None and message_source != "message":
        df = df.rename(columns={message_source: "message"})
    if trigger_source is not None and trigger_source != "triggerOrContext":
        df = df.rename(columns={trigger_source: "triggerOrContext"})

    if "message" not in df.columns:
        return df

    if "triggerOrContext" in df.columns:
        current = df["triggerOrContext"].fillna("").map(normalize_text)
    else:
        current = pd.Series("", index=df.index)

    missing = current == ""
    if missing.any():
        extracted = df.loc[missing, "message"].map(_extract_trigger_from_message)
        current.loc[missing] = extracted
    df["triggerOrContext"] = current
    df["Log trigger source"] = ""
    df.loc[~missing, "Log trigger source"] = "column"
    df.loc[missing & (current != ""), "Log trigger source"] = "message"
    return df


def load_reference_file(path: str) -> pd.DataFrame:
    df = read_table(path)
    validate_reference_columns(df)
    df = normalize_reference_dataframe(df)

    # Final guard: downstream/UI code expects Report event.
    if TRIGGER_COLUMN not in df.columns:
        raise ValueError("Reference file could not be normalized. Required trigger column: Report event or Upload condition.")

    return df


def load_logs_file(path: str) -> pd.DataFrame:
    df = read_table(path)
    validate_logs_columns(df)

    df = df.rename(columns=lambda x: normalize_text(x))
    df = enrich_dbb_logs_if_needed(df)

    cols = {normalize_text(c) for c in df.columns}
    if "triggerOrContext" not in cols or "message" not in cols:
        raise ValueError(
            "Logs file could not be normalized. Required columns after normalization: "
            "triggerOrContext, message"
        )

    return df


def create_preview_text(reference_df: Optional[pd.DataFrame], logs_df: Optional[pd.DataFrame]) -> str:
    lines: list[str] = []

    if reference_df is not None:
        reference_df = normalize_reference_dataframe(reference_df)

        lines.append("=== REFERENCE (CCS) ===")
        lines.append(f"Rows: {len(reference_df)}")
        lines.append(f"Columns: {list(reference_df.columns)}")

        trigger_source = "Report event"
        if "Reference trigger source" in reference_df.columns:
            try:
                sources = sorted(
                    set(
                        str(v).strip()
                        for v in reference_df["Reference trigger source"].dropna().tolist()
                        if str(v).strip()
                    )
                )
                if sources:
                    trigger_source = " / ".join(sources)
            except Exception:
                trigger_source = "Report event"

        trigger_count = 0
        if TRIGGER_COLUMN in reference_df.columns:
            try:
                trigger_count = int((reference_df[TRIGGER_COLUMN].astype(str).str.strip() != "").sum())
            except Exception:
                trigger_count = 0

        lines.append(f"Reference trigger column used by engine: {TRIGGER_COLUMN}")
        lines.append(f"Original trigger source: {trigger_source}")
        lines.append(f"Rows with usable trigger: {trigger_count}")
        lines.append(reference_df.head(8).to_string(index=False))
        lines.append("")

    if logs_df is not None:
        lines.append("=== LOGS ===")
        lines.append(f"Rows: {len(logs_df)}")
        lines.append(f"Columns: {list(logs_df.columns)}")
        lines.append(logs_df.head(5).to_string(index=False))

        extracted = 0
        if "triggerOrContext" in logs_df.columns:
            try:
                extracted = int((logs_df["triggerOrContext"].astype(str).str.strip() != "").sum())
            except Exception:
                extracted = 0

        lines.append("")
        lines.append(f"Rows with extracted triggerOrContext: {extracted}")
        lines.append("")

    if reference_df is None and logs_df is None:
        lines.append("No files loaded yet.")

    return "\n".join(lines)




# ----------------------------------------------------------------------
# Custom applicability support
# ----------------------------------------------------------------------
def _split_custom_name(raw_name: Any) -> dict[str, str]:
    """
    Custom applicability entries are encoded as:
      shortName;trigger;customSetting;uid;freshness;privacy

    The first field is always the signal short name. The trigger and the
    remaining fields are kept for traceability, but the applicability key is
    the short name.
    """
    raw = normalize_text(raw_name)
    parts = [normalize_text(part) for part in raw.split(";")]
    while len(parts) < 6:
        parts.append("")

    return {
        "Custom Raw Name": raw,
        "Custom Signal short name": parts[0],
        "Custom Trigger": parts[1],
        "Custom Setting": parts[2],
        "Custom UID": parts[3],
        "Custom Freshness": parts[4],
        "Custom Privacy": parts[5],
    }


def _load_custom_xml(path: str) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    tree = ET.parse(path)
    root = tree.getroot()

    custom_setting_name = normalize_text(root.attrib.get("Name", ""))
    ecu = normalize_text(root.attrib.get("ECU", ""))
    action_type = normalize_text(root.attrib.get("ActionType", ""))
    method = normalize_text(root.attrib.get("Method", ""))
    status = normalize_text(root.attrib.get("status", ""))

    for prop in root.findall(".//property"):
        parsed = _split_custom_name(prop.attrib.get("Name", ""))
        if not parsed["Custom Signal short name"]:
            continue

        parsed.update(
            {
                "Custom Value": normalize_text(prop.attrib.get("value", "")),
                "Custom Type": normalize_text(prop.attrib.get("Type", "")),
                "Custom Root Setting": custom_setting_name,
                "Custom ECU": ecu,
                "Custom ActionType": action_type,
                "Custom Method": method,
                "Custom Root Status": status,
                "Custom Source Type": "XML",
                "Custom Source File": Path(path).name,
            }
        )
        rows.append(parsed)

    return pd.DataFrame(rows)


def _load_custom_csv(path: str) -> pd.DataFrame:
    df = read_table(path).rename(columns=lambda x: normalize_text(x))
    rows: list[dict[str, Any]] = []

    # Preferred format: a Name column containing the semicolon-encoded value.
    name_col = _find_column_name(df, ["Name", "property Name", "Custom Name", "Property Name"])

    # Alternative format: direct columns already split in the CSV.
    short_col = _find_column_name(df, ["Signal short name", "Short Name", "ShortName", "Signal Short Name", "Custom Signal short name"])
    trigger_col = _find_column_name(df, ["Trigger", "Report event", "Upload condition", "Custom Trigger"])
    setting_col = _find_column_name(df, ["Custom Setting", "Setting", "CustomSetting", "Custom Root Setting"])
    uid_col = _find_column_name(df, ["UID", "Custom UID"])
    freshness_col = _find_column_name(df, ["Freshness", "Custom Freshness"])
    privacy_col = _find_column_name(df, ["Privacy", "Custom Privacy"])
    value_col = _find_column_name(df, ["value", "Value", "Custom Value"])

    # If no explicit Name column exists, search for the first column with semicolon-encoded values.
    if name_col is None:
        for col in df.columns:
            sample = df[col].dropna().astype(str).head(20).tolist()
            if any(";" in item for item in sample):
                name_col = col
                break

    for _, row in df.fillna("").iterrows():
        if name_col is not None and normalize_text(row.get(name_col, "")):
            parsed = _split_custom_name(row.get(name_col, ""))
        else:
            short_name = normalize_text(row.get(short_col, "")) if short_col else ""
            if not short_name:
                continue
            raw_name = ";".join(
                [
                    short_name,
                    normalize_text(row.get(trigger_col, "")) if trigger_col else "",
                    normalize_text(row.get(setting_col, "")) if setting_col else "",
                    normalize_text(row.get(uid_col, "")) if uid_col else "",
                    normalize_text(row.get(freshness_col, "")) if freshness_col else "",
                    normalize_text(row.get(privacy_col, "")) if privacy_col else "",
                ]
            )
            parsed = _split_custom_name(raw_name)

        if not parsed["Custom Signal short name"]:
            continue

        parsed.update(
            {
                "Custom Value": normalize_text(row.get(value_col, "")) if value_col else "",
                "Custom Type": "",
                "Custom Root Setting": normalize_text(row.get(setting_col, "")) if setting_col else parsed.get("Custom Setting", ""),
                "Custom ECU": "",
                "Custom ActionType": "",
                "Custom Method": "",
                "Custom Root Status": "",
                "Custom Source Type": "CSV",
                "Custom Source File": Path(path).name,
            }
        )
        rows.append(parsed)

    return pd.DataFrame(rows)


def load_custom_file(path: str) -> pd.DataFrame:
    suffix = Path(path).suffix.lower()
    if suffix == ".xml":
        return _load_custom_xml(path)
    if suffix in {".csv", ".tsv", ".xlsx", ".xls", ".xlsm"}:
        return _load_custom_csv(path)
    raise ValueError(f"Unsupported custom applicability file type: {suffix}")


def _best_summary_row(
    summary_rows: list[dict[str, Any]],
    custom_trigger: str = "",
) -> dict[str, Any] | None:
    """
    Choose the best Summary row for one Custom applicability entry.

    Custom is the applicability reference, so the Custom row is never rejected
    because of trigger. However, when the same short name exists in Summary with
    the same trigger as the Custom row, that Summary row is preferred for clearer
    traceability. If no same-trigger Summary row exists, the function falls back
    to the best row by status/occurrences.
    """
    if not summary_rows:
        return None

    custom_trigger_key = canonical_key(custom_trigger)

    def priority(row: dict[str, Any]) -> tuple[int, int, int, int]:
        status = normalize_text(row.get("Status", ""))
        signal_occ = int(row.get("Signal Occurrences", 0) or 0)
        trigger_occ = int(row.get("Trigger Occurrences", 0) or 0)
        summary_trigger_key = canonical_key(row.get("Trigger", ""))

        # Prefer the same trigger when available, but do not require it.
        trigger_match_penalty = 0 if custom_trigger_key and summary_trigger_key == custom_trigger_key else 1

        if status == "FOUND":
            status_rank = 0
        elif status == "SIGNAL NOT FOUND":
            status_rank = 1
        elif status == "TRIGGER NOT FOUND":
            status_rank = 2
        else:
            status_rank = 3

        return (trigger_match_penalty, status_rank, -signal_occ, -trigger_occ)

    return sorted(summary_rows, key=priority)[0]


def build_custom_applicability_sheet(
    custom_df: pd.DataFrame,
    summary_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Build the Custom Applicability sheet using Custom XML/CSV as the reference.

    Agreed logic:
      - Custom.xml / Custom.csv = applicability reference for the exact car.
      - CCS_Parameters = main base/reference where signal metadata is found.
      - Logs.csv / 323.csv = what was performed on vehicle.

    For every Custom entry, use the first field before ';' as Signal Short Name.
    Match that short name to Summary[Signal short name]. The Custom trigger is
    shown and used only to choose the clearest Summary row when available; it is
    not used to reject applicability.
    """
    if custom_df is None or custom_df.empty:
        return pd.DataFrame()

    summary = summary_df.copy().fillna("")
    custom = custom_df.copy().fillna("")

    if "Signal short name" not in summary.columns:
        summary["Signal short name"] = ""

    summary["_short_key"] = summary["Signal short name"].astype(str).map(canonical_key)
    custom["_short_key"] = custom["Custom Signal short name"].astype(str).map(canonical_key)

    summary_by_short: dict[str, list[dict[str, Any]]] = {}
    for _, row in summary.iterrows():
        key = row.get("_short_key", "")
        if key:
            summary_by_short.setdefault(key, []).append(row.to_dict())

    out_rows: list[dict[str, Any]] = []

    for _, custom_row in custom.iterrows():
        short_key = custom_row.get("_short_key", "")
        custom_trigger = normalize_text(custom_row.get("Custom Trigger", ""))
        summary_rows = summary_by_short.get(short_key, [])
        best = _best_summary_row(summary_rows, custom_trigger=custom_trigger)

        if best is None:
            summary_status = ""
            result_status = "CUSTOM SIGNAL APPLICABLE BUT NOT FOUND IN CCS SUMMARY"
            best = {}
        else:
            summary_status = normalize_text(best.get("Status", ""))

            if summary_status == "FOUND":
                result_status = "PRESENT IN SUMMARY AND APPLICABLE IN CUSTOM.XML"
            elif summary_status == "SIGNAL NOT FOUND":
                result_status = "SIGNAL NOT PRESENT IN SUMMARY AND APPLICABLE IN CUSTOM.XML"
            elif summary_status == "TRIGGER NOT FOUND":
                result_status = "TRIGGER NOT PRESENT IN SUMMARY BUT APPLICABLE IN CUSTOM.XML"
            else:
                result_status = "CUSTOM SIGNAL APPLICABLE BUT SUMMARY STATUS UNKNOWN"

        custom_short = custom_row.get("Custom Signal short name", "")
        summary_trigger = best.get("Trigger", "")
        summary_signal_short = best.get("Signal short name", custom_short)

        out_rows.append(
            {
                # Put the important business status early so it is easy to see in Excel.
                "Status": result_status,
                "Custom Applicability Status": result_status,
                "Custom Signal short name": custom_short,
                "Custom Trigger": custom_trigger,
                "Custom Setting": custom_row.get("Custom Setting", ""),
                "Custom UID": custom_row.get("Custom UID", ""),
                "Custom Freshness": custom_row.get("Custom Freshness", ""),
                "Custom Privacy": custom_row.get("Custom Privacy", ""),
                "Custom Value": custom_row.get("Custom Value", ""),
                "Custom Source Type": custom_row.get("Custom Source Type", ""),
                "Custom Source File": custom_row.get("Custom Source File", ""),
                "Custom Raw Name": custom_row.get("Custom Raw Name", ""),
                "Summary Trigger": summary_trigger,
                "Reference Row": best.get("Reference Row", ""),
                "Signal long name": best.get("Signal long name", ""),
                "Signal short name": summary_signal_short,
                "Signal name": best.get("Signal name", ""),
                "Trigger Occurrences": best.get("Trigger Occurrences", ""),
                "Signal Occurrences": best.get("Signal Occurrences", ""),
                "Null/Empty Occurrences": best.get("Null/Empty Occurrences", ""),
                "Present in Logs": best.get("Present in Logs", "NO"),
                "Matched Key(s)": best.get("Matched Key(s)", ""),
                "Match Strategy": best.get("Match Strategy", ""),
                "Values Seen": best.get("Values Seen", ""),
                "Summary Status": summary_status,
                "Custom Logic": "Custom file is the car applicability reference. Every Custom row is exported. Matching to CCS/Summary is by Signal short name. Custom trigger is kept for traceability and only used to prefer the same Summary trigger when available; it never rejects applicability.",
            }
        )

    return pd.DataFrame(out_rows)


def validate_output_path(config: CheckConfig) -> Path:
    """Prevent a report from replacing any of its input files."""
    if not normalize_text(config.output_path):
        raise ValueError("Choose an Excel output path before running the check.")
    output_path = Path(config.output_path).expanduser().resolve()
    if output_path.suffix.lower() != ".xlsx":
        raise ValueError("The output path must end in .xlsx.")
    for label, raw_path in (
        ("reference", config.reference_path),
        ("logs", config.logs_path),
        ("custom applicability", config.custom_path),
    ):
        if not raw_path:
            continue
        input_path = Path(raw_path).expanduser().resolve()
        if os.path.normcase(str(output_path)) == os.path.normcase(str(input_path)):
            raise ValueError(f"The output path points to the {label} input file. Choose a different path.")
        if output_path.exists() and input_path.exists() and os.path.samefile(output_path, input_path):
            raise ValueError(f"The output path points to the {label} input file. Choose a different path.")
    return output_path


def run_signal_check(
    reference_df: pd.DataFrame,
    logs_df: pd.DataFrame,
    config: CheckConfig,
    progress_callback: Optional[Callable[[str], None]] = None,
    log_callback: Optional[Callable[[str], None]] = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    output_path = validate_output_path(config)
    validate_reference_columns(reference_df)
    validate_logs_columns(logs_df)
    reference_df = normalize_reference_dataframe(reference_df.copy())
    logs_df = enrich_dbb_logs_if_needed(logs_df.copy())
    original_reference_count = len(reference_df)
    reference_df["Reference Row"] = range(2, original_reference_count + 2)
    reference_df = reference_df.fillna("")
    logs_df = logs_df.fillna("")
    missing_reference_trigger = int((reference_df[TRIGGER_COLUMN].map(normalize_text) == "").sum())
    missing_reference_name = int((reference_df[SIGNAL_LONG_COLUMN].map(normalize_text) == "").sum())
    reference_df = reference_df[
        (reference_df[TRIGGER_COLUMN].astype(str).str.strip() != "")
        & (reference_df[SIGNAL_LONG_COLUMN].astype(str).str.strip() != "")
    ].copy()
    logs_df["triggerOrContext"] = logs_df["triggerOrContext"].astype(str).map(normalize_text)
    logs_df["message"] = logs_df["message"].astype(str)

    if reference_df.empty:
        raise ValueError("No eligible reference rows: each row needs a trigger and Signal long name.")

    logs_by_trigger: dict[str, list[PreparedMessage]] = defaultdict(list)
    parse_errors: dict[str, int] = defaultdict(int)
    for _, log_row in logs_df.iterrows():
        prepared = prepare_message(log_row["message"])
        if prepared.error:
            parse_errors[prepared.error] += 1
        trigger = log_row["triggerOrContext"]
        if trigger:
            logs_by_trigger[trigger].append(prepared)

    if not logs_by_trigger:
        raise ValueError("No usable log triggers were found. Check triggerOrContext or DBB JSON messages.")

    summary_rows: list[dict[str, Any]] = []
    debug_rows: list[dict[str, Any]] = []

    total = len(reference_df)

    if log_callback:
        log_callback("Initializing analysis engine...")
        log_callback(f"Reference rows eligible for processing: {total}")
        log_callback(f"Log rows loaded: {len(logs_df)}")
        extracted = int((logs_df["triggerOrContext"].astype(str).str.strip() != "").sum())
        log_callback(f"Rows with usable triggerOrContext: {extracted}")
        log_callback(f"Reference rows skipped (missing trigger): {missing_reference_trigger}")
        log_callback(f"Reference rows skipped (missing long name): {missing_reference_name}")
        for reason, count in sorted(parse_errors.items()):
            log_callback(f"Log messages with {reason}: {count}")

    for idx, (_, ref_row) in enumerate(reference_df.iterrows(), start=1):
        trigger = normalize_text(ref_row[TRIGGER_COLUMN])
        signal_long = normalize_text(ref_row[SIGNAL_LONG_COLUMN])
        signal_short = normalize_text(ref_row.get(SIGNAL_SHORT_COLUMN, ""))
        signal_name = normalize_text(ref_row.get(SIGNAL_NAME_COLUMN, ""))

        if progress_callback:
            progress_callback(f"Processing {idx}/{total}: {signal_long}")

        trigger_logs = logs_by_trigger.get(trigger, [])
        trigger_occurrences = len(trigger_logs)

        signal_occurrences = 0
        null_occurrences = 0
        values_seen: list[str] = []
        matched_keys: set[str] = set()
        strategies: set[str] = set()

        for occ_idx, prepared in enumerate(trigger_logs, start=1):
            matched, value, matched_key, strategy = find_signal_in_prepared_message(
                prepared, signal_long, signal_short, signal_name
            )

            is_null = False
            if matched:
                signal_occurrences += 1
                matched_keys.add(matched_key)
                strategies.add(strategy)

                if is_null_like(value):
                    null_occurrences += 1
                    is_null = True

                values_seen.append(clean_for_excel(value))

            if config.export_debug:
                debug_rows.append(
                    {
                        "Reference Row": int(ref_row["Reference Row"]),
                        "Trigger": trigger,
                        "Signal long name": signal_long,
                        "Signal short name": signal_short,
                        "Signal name": signal_name,
                        "Occurrence Index": occ_idx,
                        "Trigger Occurrences": trigger_occurrences,
                        "Matched Signal": "YES" if matched else "NO",
                        "Matched Key": matched_key,
                        "Match Strategy": strategy,
                        "Extracted Value": clean_for_excel(value),
                        "Is Null / Empty": "YES" if is_null else "NO",
                        "Raw Message": prepared.raw,
                    }
                )

        present = "YES" if signal_occurrences > 0 else "NO"

        if trigger_occurrences == 0:
            status = "TRIGGER NOT FOUND"
        elif signal_occurrences == 0:
            status = "SIGNAL NOT FOUND"
        else:
            status = "FOUND"

        summary_rows.append(
            {
                "Reference Row": int(ref_row["Reference Row"]),
                "Trigger": trigger,
                "Signal long name": signal_long,
                "Signal short name": signal_short,
                "Signal name": signal_name,
                "Trigger Occurrences": trigger_occurrences,
                "Signal Occurrences": signal_occurrences,
                "Null/Empty Occurrences": null_occurrences,
                "Present in Logs": present,
                "Matched Key(s)": " | ".join(sorted(k for k in matched_keys if k)),
                "Match Strategy": " | ".join(sorted(s for s in strategies if s)),
                "Values Seen": " | ".join(values_seen),
                "Status": status,
            }
        )

    summary_df = pd.DataFrame(summary_rows)
    debug_df = pd.DataFrame(debug_rows)

    custom_applicability_df: Optional[pd.DataFrame] = None
    custom_path = normalize_text(getattr(config, "custom_path", ""))
    if custom_path:
        if log_callback:
            log_callback(f"Loading Custom applicability reference: {custom_path}")
        custom_df = load_custom_file(custom_path)
        custom_applicability_df = build_custom_applicability_sheet(custom_df, summary_df)
        if log_callback:
            log_callback(f"Custom applicability rows: {len(custom_applicability_df)}")

    diagnostics_df = pd.DataFrame([
        {"Metric": "Reference rows", "Count": original_reference_count},
        {"Metric": "Eligible reference rows", "Count": len(reference_df)},
        {"Metric": "Missing reference trigger", "Count": missing_reference_trigger},
        {"Metric": "Missing reference long name", "Count": missing_reference_name},
        {"Metric": "Log rows", "Count": len(logs_df)},
        {"Metric": "Log rows with trigger", "Count": sum(map(len, logs_by_trigger.values()))},
        {"Metric": "Log rows without trigger", "Count": len(logs_df) - sum(map(len, logs_by_trigger.values()))},
        {"Metric": "Invalid JSON messages", "Count": parse_errors.get("invalid_json", 0)},
        {"Metric": "Non-object JSON messages", "Count": parse_errors.get("non_object_json", 0)},
        {"Metric": "Messages without data object", "Count": parse_errors.get("missing_data_dict", 0)},
        {"Metric": "Reference triggers absent from logs", "Count": int((summary_df["Status"] == "TRIGGER NOT FOUND").sum())},
    ])
    write_output(output_path, summary_df, debug_df, config.export_debug, custom_applicability_df, diagnostics_df)

    if log_callback:
        log_callback("Analysis completed.")
        log_callback(f"Summary rows: {len(summary_df)}")
        if config.export_debug:
            log_callback(f"Debug rows: {len(debug_df)}")
        log_callback(f"Saved to: {config.output_path}")

    return summary_df, debug_df


NATIVE_APPENDER = Path(__file__).parent / "native" / "neon-xlsx-append"
# openpyxl writes this many Debug rows, enough for its column widths; Blood adds the rest.
NATIVE_HEAD_ROWS = 200
EXCEL_MAX_ROWS = 1_048_576


def _append_debug_rows_natively(workbook_path: Path, rows: pd.DataFrame) -> None:
    """Append Debug rows with the Blood helper; raises when they need the Python writer."""
    import openpyxl.xml
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    kinds = ""
    columns: list[list[str]] = []
    for name in rows.columns:
        values = rows[name].tolist()
        if pd.api.types.is_integer_dtype(rows[name]):
            kinds += "n"
            columns.append([str(value) for value in values])
            continue
        kinds += "s"
        # The separators are illegal characters too, so this also keeps the framing safe.
        if any(map(ILLEGAL_CHARACTERS_RE.search, values)):
            raise ValueError("Debug text has characters that Excel does not allow")
        columns.append(values)
    text = "".join("\x1f".join(row) + "\x1f\x1e" for row in zip(*columns))
    # XML also forbids these two, which openpyxl only notices when it reloads the file.
    if "\ufffe" in text or "\uffff" in text:
        raise ValueError("Debug text has characters that XML does not allow")
    # Without lxml, the openpyxl round trip turns CR and CRLF into LF. With lxml it keeps them.
    if openpyxl.xml.LXML and "\r" in text:
        raise ValueError("Debug text has line endings that lxml preserves")
    payload = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    subprocess.run(
        [str(NATIVE_APPENDER), str(workbook_path), "xl/worksheets/sheet2.xml", "Debug",
         str(NATIVE_HEAD_ROWS + 1), kinds],
        input=payload, capture_output=True, check=True, timeout=600,
    )


def _build_workbook(
    path: Path,
    summary_df: pd.DataFrame,
    debug_df: pd.DataFrame,
    export_debug: bool,
    custom_applicability_df: Optional[pd.DataFrame],
    diagnostics_df: Optional[pd.DataFrame],
    native_debug: bool = False,
) -> None:
    long_values: list[dict[str, Any]] = []
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        _prepare_excel_dataframe(summary_df, "Summary", long_values).to_excel(
            writer, index=False, sheet_name="Summary"
        )

        if export_debug:
            debug_rows = _prepare_excel_dataframe(debug_df, "Debug", long_values)
            (debug_rows.head(NATIVE_HEAD_ROWS) if native_debug else debug_rows).to_excel(
                writer, index=False, sheet_name="Debug"
            )

        if custom_applicability_df is not None and not custom_applicability_df.empty:
            _prepare_excel_dataframe(custom_applicability_df, "Custom Applicability", long_values).to_excel(
                writer, index=False, sheet_name="Custom Applicability"
            )

        if diagnostics_df is not None:
            diagnostics_df.to_excel(writer, index=False, sheet_name="Diagnostics")

        readme = pd.DataFrame(
            [
                {
                    "Field": "Logic",
                    "Value": "Rows are matched by reference trigger column = logs triggerOrContext. The reference trigger can be Report event or Upload condition.",
                },
                {
                    "Field": "Reference trigger aliases",
                    "Value": "Accepted reference columns: Report event, Upload condition. Internally both are normalized to Report event.",
                },
                {
                    "Field": "Signal match",
                    "Value": "Signal is searched only inside JSON data keys, using deterministic aliases from Signal long name / Signal name / Signal short name.",
                },
                {
                    "Field": "CDP Journey aliases",
                    "Value": "Battery voltage, external temperature, 14V battery SOC, stop-auto-forbidden, and RPM range names are converted to CDP Between/And keys with Dot and Minus bounds. NbBrakePedalPressed also matches numberBrakePedalPressed. Matched Key(s) shows the actual JSON key.",
                },
                {
                    "Field": "CDP BLMS aliases",
                    "Value": "Supported BLMS numeric ranges map to exact CDP Between/And keys. HVBTemperatureMax/Min map to hvBatteryTemperatureMax/Min. Matched Key(s) and Match Strategy identify the key and rule used.",
                },
                {"Field": "Occurrence", "Value": "Signal Occurrences = number of trigger messages where the signal key was found."},
                {"Field": "Values", "Value": "Values Seen contains all extracted values in occurrence order."},
                {"Field": "Null rule", "Value": "0 is valid. None, empty string, EMPTY, NaN, [null], [] are treated as null/empty."},
                {"Field": "Status", "Value": "FOUND / SIGNAL NOT FOUND / TRIGGER NOT FOUND."},
                {
                    "Field": "DBB support",
                    "Value": "Blank or missing triggerOrContext values are extracted from JSON messages when available (context.triggerOrContext; data.triggerOrContext, trigger, standardTrigger, or context; then the same fields in _headers; then root triggerOrContext). Existing nonblank CSV trigger values take precedence. Context names are matched exactly.",
                },
                {
                    "Field": "Custom applicability",
                    "Value": "Custom XML/CSV is the applicability reference for the exact car. Every Custom row is exported. Matching to Summary/CCS uses Signal short name. Custom trigger only prefers the same Summary trigger when available; it never rejects applicability.",
                },
                {"Field": "Reference Row", "Value": "Original source table row number, including its header. It links each Summary row to its Debug evidence."},
                {"Field": "Diagnostics", "Value": "Counts of usable, skipped, and malformed input rows. Review this sheet when results look incomplete."},
                {"Field": "Long Values", "Value": "Excel cells have a 32,767-character limit. Longer text is stored in numbered parts on the Long Values sheet."},
            ]
        )
        readme.to_excel(writer, index=False, sheet_name="Read Me")
        if long_values:
            pd.DataFrame(long_values).to_excel(writer, index=False, sheet_name="Long Values")

    auto_format_excel(path)
    if native_debug:
        _append_debug_rows_natively(path, debug_rows.iloc[NATIVE_HEAD_ROWS:])


def write_output(
    output_path: Path,
    summary_df: pd.DataFrame,
    debug_df: pd.DataFrame,
    export_debug: bool,
    custom_applicability_df: Optional[pd.DataFrame] = None,
    diagnostics_df: Optional[pd.DataFrame] = None,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(10):
        temporary_path = output_path.parent / f".neon-observatory-{secrets.token_hex(8)}.xlsx"
        try:
            descriptor = os.open(temporary_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        except FileExistsError:
            continue
        os.close(descriptor)
        break
    else:
        raise FileExistsError("Could not reserve a temporary report path.")
    try:
        # A small Debug sheet gains nothing; one over Excel's limit must fail as openpyxl does.
        native_debug = (
            export_debug and NATIVE_HEAD_ROWS < len(debug_df) < EXCEL_MAX_ROWS and NATIVE_APPENDER.is_file()
        )
        sheets = (summary_df, debug_df, export_debug, custom_applicability_df, diagnostics_df)
        if native_debug:
            try:
                _build_workbook(temporary_path, *sheets, native_debug=True)
            except (OSError, subprocess.SubprocessError, TypeError, ValueError) as error:
                logging.getLogger(__name__).warning("Using the Python Debug writer: %s", error)
                native_debug = False
        if not native_debug:
            _build_workbook(temporary_path, *sheets)
        if os.name == "posix" and output_path.exists():
            os.chmod(temporary_path, stat.S_IMODE(output_path.stat().st_mode))
        os.replace(temporary_path, output_path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _prepare_excel_dataframe(
    frame: pd.DataFrame, sheet_name: str, long_values: list[dict[str, Any]]
) -> pd.DataFrame:
    prepared = frame.copy()
    max_part = 30_000
    for column_index in range(len(prepared.columns)):
        for row_index in range(len(prepared)):
            value = prepared.iat[row_index, column_index]
            if isinstance(value, str) and len(value) > 32_767:
                parts = [value[start:start + max_part] for start in range(0, len(value), max_part)]
                for part_index, part in enumerate(parts, start=1):
                    long_values.append({
                        "Source sheet": sheet_name,
                        "Source row": row_index + 2,
                        "Source column": str(prepared.columns[column_index]),
                        "Part": part_index,
                        "Text": part,
                    })
                prepared.iat[row_index, column_index] = (
                    f"Full text in Long Values: {sheet_name} row {row_index + 2}, "
                    f"{prepared.columns[column_index]} ({len(parts)} parts)"
                )
    return prepared


def auto_format_excel(output_path: Path) -> None:
    from openpyxl import load_workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = load_workbook(output_path)
    header_fill = PatternFill(fill_type="solid", fgColor="D9EAF7")
    # Status colours follow the desktop stamps: found green, signal missing red,
    # trigger absent amber, not in the CCS summary violet. Cell values are unchanged.
    found_fill = PatternFill(fill_type="solid", fgColor="E8F5E9")
    missing_fill = PatternFill(fill_type="solid", fgColor="FDE9E7")
    warn_fill = PatternFill(fill_type="solid", fgColor="FFF4CC")
    other_fill = PatternFill(fill_type="solid", fgColor="EFEAFB")
    found_font = Font(bold=True, color="1F7A4D")
    missing_font = Font(bold=True, color="B8322A")
    trigger_font = Font(bold=True, color="94600F")
    other_font = Font(bold=True, color="5B44B0")

    for ws in wb.worksheets:
        widths = [0] * ws.max_column
        for row in ws.iter_rows():
            for cell in row:
                # Input text beginning with '=' must remain text in the workbook.
                if isinstance(cell.value, str) and cell.value.startswith("=") and cell.data_type == "f":
                    cell.data_type = "s"
                if cell.row <= 200:
                    widths[cell.column - 1] = max(widths[cell.column - 1], len(str(cell.value or "")))
                if cell.row == 1:
                    cell.font = Font(bold=True)
                    cell.fill = header_fill

        for column_index, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(column_index)].width = min(width + 2, 60)
        ws.freeze_panes = "A2"
        if ws.max_row > 1:
            ws.auto_filter.ref = ws.dimensions

        if ws.title == "Summary":
            headers = {cell.value: idx + 1 for idx, cell in enumerate(ws[1])}
            status_col = headers.get("Status")
            if status_col:
                for row in range(2, ws.max_row + 1):
                    cell = ws.cell(row=row, column=status_col)
                    if cell.value == "FOUND":
                        cell.fill, cell.font = found_fill, found_font
                    elif cell.value == "SIGNAL NOT FOUND":
                        cell.fill, cell.font = missing_fill, missing_font
                    elif cell.value == "TRIGGER NOT FOUND":
                        cell.fill, cell.font = warn_fill, trigger_font

        if ws.title == "Custom Applicability":
            headers = {cell.value: idx + 1 for idx, cell in enumerate(ws[1])}
            status_col = headers.get("Status") or headers.get("Custom Applicability Status")
            if status_col:
                for row in range(2, ws.max_row + 1):
                    cell = ws.cell(row=row, column=status_col)
                    text_value = "" if cell.value is None else str(cell.value)
                    if text_value.startswith("PRESENT IN SUMMARY"):
                        cell.fill, cell.font = found_fill, found_font
                    elif "SIGNAL NOT PRESENT" in text_value:
                        cell.fill, cell.font = missing_fill, missing_font
                    elif "TRIGGER NOT PRESENT" in text_value:
                        cell.fill, cell.font = warn_fill, trigger_font
                    else:
                        cell.fill, cell.font = other_fill, other_font

    wb.save(output_path)
