"""Status stamps: category mapping, exclusive tallies, filters, search and explanations."""
from pathlib import Path

import pandas as pd
import pytest

import stamps

ROOT = Path(__file__).resolve().parents[1]


def summary_frame():
    return pd.DataFrame({
        "Signal long name": ["Vehicle speed", "Battery voltage", "ABS active", "Outside air temperature"],
        "Signal short name": ["SPD", "BATV", "ABS", "OAT"],
        "Trigger": ["ignition", "ignition", "noevent", "ignition"],
        "Trigger Occurrences": [14, 14, 0, 14],
        "Signal Occurrences": [14, 0, 0, 14],
        "Null/Empty Occurrences": [0, 0, 0, 3],
        "Status": ["FOUND", "SIGNAL NOT FOUND", "TRIGGER NOT FOUND", "FOUND"],
    })


@pytest.mark.parametrize("status,nulls,expected", [
    ("FOUND", 0, "found"), ("FOUND", 2, "null"), ("FOUND", "", "found"), ("FOUND", float("nan"), "found"),
    ("SIGNAL NOT FOUND", 0, "missing"), ("TRIGGER NOT FOUND", 0, "trigger"),
    ("found", "1", "null"), ("SOMETHING ELSE", 0, "unknown"), (None, 0, "unknown"),
])
def test_summary_category(status, nulls, expected):
    assert stamps.summary_category(status, nulls) == expected


def test_stamp_words_titles_and_colours():
    words = {key: (s.word, s.title) for key, s in stamps.SUMMARY_STAMPS.items()}
    assert words == {"found": ("FOUND", "Found"), "missing": ("MISSING", "Signal missing"),
                     "trigger": ("NO TRIGGER", "Trigger absent"), "null": ("EMPTY", "Null or empty")}
    assert stamps.SUMMARY_STAMPS["found"].color == "#1F7A4D"
    assert stamps.SUMMARY_STAMPS["missing"].color == "#B8322A"
    assert stamps.SUMMARY_STAMPS["null"].color == "#5B44B0"
    ranks = sorted(stamps.SUMMARY_STAMPS.values(), key=lambda s: s.rank)
    assert ranks[-1].key == "found"  # problems sort first
    assert stamps.stamp_for("nope").word == "UNKNOWN"


def test_applicability_categories_cover_every_engine_status():
    for raw, key in stamps.APPLICABILITY_CATEGORY.items():
        assert stamps.applicability_category(raw.lower()) == key
    assert stamps.applicability_category("") == "unknown"


def test_tally_is_exclusive_and_adds_up():
    frame = summary_frame()
    counts = stamps.tally(frame)
    assert counts == {"trigger": 1, "missing": 1, "null": 1, "found": 1}
    assert sum(counts.values()) == len(frame)
    assert stamps.tally(None) == {"trigger": 0, "missing": 0, "null": 0, "found": 0}


def test_filter_and_search():
    frame = summary_frame()
    categories = stamps.summary_categories(frame)
    columns = list(frame.columns)
    haystack = stamps.search_haystack(frame, categories, columns)
    pick = lambda name, text="": list(frame[stamps.filter_mask(categories, name, haystack, text)]["Signal short name"])
    assert pick("All") == ["SPD", "BATV", "ABS", "OAT"]
    assert pick("Found") == ["SPD"]
    assert pick("Missing") == ["BATV"]
    assert pick("Trigger") == ["ABS"]
    assert pick("Null") == ["OAT"]
    assert pick("All", "  IGNITION ") == ["SPD", "BATV", "OAT"]
    assert pick("All", "no trigger") == ["ABS"]       # stamp word is searchable
    assert pick("All", "signal missing") == ["BATV"]   # plain title is searchable
    assert pick("Found", "batv") == []
    assert pick("Unknown filter") == ["SPD", "BATV", "ABS", "OAT"]


def test_explanations_name_signal_and_next_check():
    frame = summary_frame()
    rows = {row["Signal short name"]: row for _, row in frame.iterrows()}
    missing = stamps.explanation("missing", rows["BATV"])
    assert "14 times" in missing and "BATV" in missing and "Check the signal name" in missing
    assert "noevent never occurred" in stamps.explanation("trigger", rows["ABS"])
    null = stamps.explanation("null", rows["OAT"])
    assert "3 of those values" in null and "FOUND" in null
    assert "0 counts as present" in stamps.explanation("found", rows["SPD"])
    assert "workbook" in stamps.explanation("unknown", {})


def test_every_stamp_has_rendered_assets():
    for stamp in stamps.ALL_STAMPS.values():
        for size in ("sm", "lg"):
            for suffix in ("", "@2x"):
                assert (ROOT / "assets/ui" / f"stamp-{stamp.key}-{size}{suffix}.png").is_file()
