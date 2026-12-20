"""Status stamps: how engine results are categorised, labelled, filtered and explained.

Pure logic with no GUI imports, so it can be tested without a display. The engine
statuses and the exported workbook are unchanged; these categories only shape the
desktop presentation.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from themes import INSPECTION_STAMPS as T


@dataclass(frozen=True)
class Stamp:
    key: str      # category key, also the asset name: assets/ui/stamp-<key>-<size>.png
    word: str     # uppercase word printed in the stamp
    title: str    # plain-language name used on cards, filters and search
    color: str
    rank: int     # lower sorts first, so problems come before found signals


SUMMARY_STAMPS = {
    "trigger": Stamp("trigger", "NO TRIGGER", "Trigger absent", T.TRIGGER, 0),
    "missing": Stamp("missing", "MISSING", "Signal missing", T.MISSING, 1),
    "null": Stamp("null", "EMPTY", "Null or empty", T.NULL, 2),
    "found": Stamp("found", "FOUND", "Found", T.FOUND, 3),
}
APPLICABILITY_STAMPS = {
    "not_in_ccs": Stamp("not_in_ccs", "NOT IN CCS", "Not in CCS summary", T.NULL, 0),
    "trigger": SUMMARY_STAMPS["trigger"],
    "missing": SUMMARY_STAMPS["missing"],
    "unknown": Stamp("unknown", "UNKNOWN", "Status unknown", T.MUTED, 3),
    "present": Stamp("present", "PRESENT", "Present", T.FOUND, 4),
}
UNKNOWN = APPLICABILITY_STAMPS["unknown"]
ALL_STAMPS = {**SUMMARY_STAMPS, **APPLICABILITY_STAMPS}

APPLICABILITY_CATEGORY = {
    "CUSTOM SIGNAL APPLICABLE BUT NOT FOUND IN CCS SUMMARY": "not_in_ccs",
    "TRIGGER NOT PRESENT IN SUMMARY BUT APPLICABLE IN CUSTOM.XML": "trigger",
    "SIGNAL NOT PRESENT IN SUMMARY AND APPLICABLE IN CUSTOM.XML": "missing",
    "CUSTOM SIGNAL APPLICABLE BUT SUMMARY STATUS UNKNOWN": "unknown",
    "PRESENT IN SUMMARY AND APPLICABLE IN CUSTOM.XML": "present",
}

# Segmented filter label -> summary category (None = every row).
FILTERS = {"All": None, "Found": "found", "Missing": "missing", "Trigger": "trigger", "Null": "null"}


def _int(value) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return 0 if number != number else int(number)  # NaN -> 0


def summary_category(status: object, nulls: object = 0) -> str:
    """Map an engine status to a stamp. A found signal with null or empty values is EMPTY."""
    status = str(status or "").strip().upper()
    if status == "TRIGGER NOT FOUND":
        return "trigger"
    if status == "SIGNAL NOT FOUND":
        return "missing"
    if status == "FOUND":
        return "null" if _int(nulls) > 0 else "found"
    return "unknown"


def applicability_category(status: object) -> str:
    return APPLICABILITY_CATEGORY.get(str(status or "").strip().upper(), "unknown")


def stamp_for(category: str) -> Stamp:
    return ALL_STAMPS.get(category, UNKNOWN)


def summary_categories(frame: pd.DataFrame | None) -> pd.Series:
    if frame is None or frame.empty:
        return pd.Series(dtype=str)
    status = frame.get("Status", pd.Series("", index=frame.index))
    nulls = frame.get("Null/Empty Occurrences", pd.Series(0, index=frame.index))
    return pd.Series([summary_category(s, n) for s, n in zip(status, nulls)], index=frame.index, dtype=str)


def applicability_categories(frame: pd.DataFrame | None) -> pd.Series:
    if frame is None or frame.empty:
        return pd.Series(dtype=str)
    status = frame.get("Status", pd.Series("", index=frame.index))
    return status.map(applicability_category).astype(str)


def tally(frame: pd.DataFrame | None) -> dict[str, int]:
    """Exclusive counts per summary stamp; they add up to the number of eligible signals."""
    counts = {key: 0 for key in SUMMARY_STAMPS}
    for category, count in summary_categories(frame).value_counts().items():
        if category in counts:
            counts[category] = int(count)
    return counts


def filter_mask(categories: pd.Series, filter_name: str, haystack: pd.Series | None = None,
                search: str = "") -> pd.Series:
    """Rows matching both the status filter and the case-insensitive search text."""
    mask = pd.Series(True, index=categories.index)
    wanted = FILTERS.get(filter_name)
    if wanted is not None:
        mask &= categories == wanted
    needle = search.strip().casefold()
    if needle and haystack is not None:
        mask &= haystack.reindex(categories.index).fillna("").str.contains(needle, regex=False)
    return mask


def search_haystack(frame: pd.DataFrame, categories: pd.Series, columns: list[str]) -> pd.Series:
    """Lower-cased text per row: stamp word, stamp title and the visible columns."""
    text = categories.map(lambda key: f"{stamp_for(key).word} {stamp_for(key).title}").astype(str)
    for column in columns:
        if column in frame.columns:
            text = text + " " + frame[column].astype(str)
    return text.str.casefold()


def explanation(category: str, row: dict | pd.Series) -> str:
    """Plain-language meaning of a summary stamp and what to check next."""
    get = row.get
    name = str(get("Signal short name", "") or get("Signal long name", "") or "").strip() or "this signal"
    trigger = str(get("Trigger", "") or "").strip() or "its trigger"
    triggers = _int(get("Trigger Occurrences"))
    signals = _int(get("Signal Occurrences"))
    nulls = _int(get("Null/Empty Occurrences"))
    times = lambda n: "once" if n == 1 else f"{n:,} times"
    if category == "trigger":
        return (f"The trigger {trigger} never occurred in these logs, so {name} could not be checked. "
                "Check that the logs cover this event and that the trigger name matches the reference.")
    if category == "missing":
        return (f"The trigger fired {times(triggers)} in these logs, but no value for {name} appeared after "
                "any of them. Check the signal name in the reference or the vehicle applicability.")
    if category == "null":
        return (f"{name} appeared {times(signals)} under {trigger}, but {nulls:,} of those values were null "
                "or empty. Check whether the ECU sends a real value in this state. The workbook lists it as FOUND.")
    if category == "found":
        return (f"{name} appeared {times(signals)} under {trigger}, which fired {times(triggers)}. "
                "A value of 0 counts as present. Nothing to check unless the values look wrong.")
    return "This row has a status the desktop view does not recognise. Check the exported workbook."
