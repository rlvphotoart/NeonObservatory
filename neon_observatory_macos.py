"""Neon Observatory desktop workbench for macOS and Windows.

The analysis rules remain in signal_checker_core.py. This module owns only the UI.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import Menu, filedialog, messagebox, ttk
from tkinter import font as tkfont

import customtkinter as ctk
import pandas as pd

from signal_checker_core import (
    DEFAULT_OUTPUT_NAME,
    CheckConfig,
    load_custom_file,
    load_logs_file,
    load_reference_file,
    run_signal_check,
)

APP_VERSION = "2.2.1"

from themes import SKINS, get_theme, load_settings, save_skin

# Resolve once, before any widgets are constructed. Changes apply on restart.
ACTIVE_THEME = get_theme(load_settings()["skin"])
BG = ACTIVE_THEME.BG
PANEL = ACTIVE_THEME.PANEL
RAISED = ACTIVE_THEME.RAISED
ZEBRA = ACTIVE_THEME.ZEBRA
BORDER = ACTIVE_THEME.BORDER
TEXT = ACTIVE_THEME.TEXT
MUTED = ACTIVE_THEME.MUTED
ACCENT = ACTIVE_THEME.ACCENT
ACCENT_HOVER = ACTIVE_THEME.ACCENT_HOVER
ACCENT_ON = ACTIVE_THEME.ACCENT_ON
FOUND = ACTIVE_THEME.FOUND
MISSING = ACTIVE_THEME.MISSING
ABSENT = ACTIVE_THEME.ABSENT
DISABLED = ACTIVE_THEME.DISABLED
SIZE_SMALL = ACTIVE_THEME.SIZE_SMALL
SIZE_BODY = ACTIVE_THEME.SIZE_BODY
SIZE_LABEL = ACTIVE_THEME.SIZE_LABEL
SIZE_TITLE = ACTIVE_THEME.SIZE_TITLE
SIZE_PAGE = ACTIVE_THEME.SIZE_PAGE
SIZE_METRIC = ACTIVE_THEME.SIZE_METRIC
RADIUS_PANEL = ACTIVE_THEME.RADIUS_PANEL
RADIUS_BUTTON = ACTIVE_THEME.RADIUS_BUTTON
RADIUS_BADGE = ACTIVE_THEME.RADIUS_BADGE

if sys.platform == "darwin":
    MONO_FAMILY = "Menlo"
elif os.name == "nt":
    MONO_FAMILY = "Consolas"
else:
    MONO_FAMILY = "DejaVu Sans Mono"

# Status presentation: raw engine value -> (label, tag, colour, sort rank).
# Lower rank sorts first, so problems come before found signals.
SUMMARY_STATUS = {
    "TRIGGER NOT FOUND": ("✕  Trigger absent", "absent", ABSENT, 0),
    "SIGNAL NOT FOUND": ("▲  Signal missing", "missing", MISSING, 1),
    "FOUND": ("●  Found", "found", FOUND, 2),
}
APPLICABILITY_STATUS = {
    "CUSTOM SIGNAL APPLICABLE BUT NOT FOUND IN CCS SUMMARY": ("◆  Not in CCS summary", "absent", ABSENT, 0),
    "TRIGGER NOT PRESENT IN SUMMARY BUT APPLICABLE IN CUSTOM.XML": ("✕  Trigger absent", "absent", ABSENT, 1),
    "SIGNAL NOT PRESENT IN SUMMARY AND APPLICABLE IN CUSTOM.XML": ("▲  Signal missing", "missing", MISSING, 2),
    "CUSTOM SIGNAL APPLICABLE BUT SUMMARY STATUS UNKNOWN": ("?  Status unknown", "missing", MISSING, 3),
    "PRESENT IN SUMMARY AND APPLICABLE IN CUSTOM.XML": ("●  Present", "found", FOUND, 4),
}
FILTER_TO_STATUS = {"Found": "FOUND", "Signal missing": "SIGNAL NOT FOUND", "Trigger absent": "TRIGGER NOT FOUND"}

SUMMARY_COLUMNS = [
    ("Status", "Status", 150, "w"),
    ("Signal long name", "Signal long name", 140, "w"),
    ("Signal short name", "Short name", 95, "w"),
    ("Trigger", "Trigger", 115, "w"),
    ("Trigger Occurrences", "Trig. occ.", 78, "e"),
    ("Signal Occurrences", "Sig. occ.", 78, "e"),
    ("Null/Empty Occurrences", "Null", 60, "e"),
]
APPLICABILITY_COLUMNS = [
    ("Status", "Status", 195, "w"),
    ("Custom Signal short name", "Custom short name", 140, "w"),
    ("Custom Trigger", "Custom trigger", 140, "w"),
    ("Signal long name", "Signal long name", 180, "w"),
    ("Custom Source File", "Source file", 140, "w"),
]
NUMERIC_COLUMNS = {"Trigger Occurrences", "Signal Occurrences", "Null/Empty Occurrences", "Reference Row"}

PAGE_DESCRIPTIONS = {
    "Analysis": "Load a CCS reference and vehicle logs, then check the signals.",
    "Findings": "Inspect each result and its matching evidence before sharing the workbook.",
    "Activity": "Local execution events for this session.",
    "Settings": "Personal preferences for this device.",
}

ctk.set_appearance_mode(ACTIVE_THEME.mode)


def plural(count: int, word: str, suffix: str = "s") -> str:
    return f"{count:,} {word}{'' if count == 1 else suffix}"


def font(size: int = SIZE_BODY, bold: bool = False, mono: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(family=MONO_FAMILY if mono else None, size=size, weight="bold" if bold else "normal")


class Tooltip:
    """Small hover label used for full paths behind shortened filenames."""

    def __init__(self, widget, text_fn) -> None:
        self.widget = widget
        self.text_fn = text_fn
        self.tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _event=None) -> None:
        text = self.text_fn()
        if not text or self.tip is not None:
            return
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=text, bg=RAISED, fg=TEXT, padx=8, pady=4, justify="left",
                 wraplength=560).pack()

    def _hide(self, _event=None) -> None:
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


class Observatory(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Neon Observatory")
        self.geometry("1360x880")
        self.minsize(960, 680)
        self.configure(fg_color=BG)

        default_family = tkfont.nametofont("TkDefaultFont").actual("family")
        self.table_font = tkfont.Font(family=default_family, size=12)
        self.table_heading_font = tkfont.Font(family=default_family, size=11, weight="bold")

        self.reference: pd.DataFrame | None = None
        self.logs: pd.DataFrame | None = None
        self.custom: pd.DataFrame | None = None
        self.summary: pd.DataFrame | None = None
        self.debug: pd.DataFrame | None = None
        self.applicability: pd.DataFrame | None = None
        self.completed_output_path = ""
        self.paths = {"reference": "", "logs": "", "custom": "", "output": ""}
        self.file_errors = {"reference": False, "logs": False, "custom": False, "output": False}
        self.busy = False
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.activity: list[str] = []
        self.file_widgets: dict[str, dict] = {}
        self.active_view = "Analysis"
        self.result_view = "Summary"
        self.result_filter = "All"
        self.sort_column = ""
        self.sort_reverse = False
        self.search_job: str | None = None
        self.haystack: dict[str, pd.Series] = {}
        self.debug_enabled = ctk.BooleanVar(value=True)

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._sidebar()
        self.content = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(1, weight=1)
        self._topbar()
        self._app_menu()
        self.pages = {
            "Analysis": self._analysis_page(),
            "Findings": self._findings_page(),
            "Activity": self._activity_page(),
            "Settings": self._settings_page(),
        }
        self.show_page("Analysis")
        self._update_nav()
        self._log("Ready for a new analysis.")
        self.after(100, self._process_events)

    # ------------------------------------------------------------------ chrome
    def _sidebar(self) -> None:
        side = ctk.CTkFrame(self, width=222, fg_color=PANEL, corner_radius=0)
        side.grid(row=0, column=0, sticky="nsew")
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(6, weight=1)
        ctk.CTkLabel(side, text="◈", font=ctk.CTkFont(size=30), text_color=ACCENT).grid(
            row=0, column=0, sticky="w", padx=24, pady=(24, 0)
        )
        ctk.CTkLabel(side, text="NEON\nOBSERVATORY", justify="left", anchor="w",
                     font=font(SIZE_TITLE, bold=True), text_color=TEXT).grid(
            row=1, column=0, sticky="ew", padx=24, pady=(0, 34)
        )
        self.nav: dict[str, ctk.CTkButton] = {}
        for row, label in enumerate(("Analysis", "Findings", "Activity", "Settings"), start=2):
            self.nav[label] = ctk.CTkButton(
                side, text=label, anchor="w", height=43, corner_radius=RADIUS_BUTTON,
                fg_color="transparent", hover_color=RAISED, text_color=MUTED,
                text_color_disabled=DISABLED, font=font(SIZE_LABEL),
                command=lambda name=label: self.show_page(name),
            )
            self.nav[label].grid(row=row, column=0, sticky="ew", padx=13, pady=3)
        ctk.CTkLabel(side, text=f"v{APP_VERSION} · local analysis", font=font(SIZE_SMALL),
                     text_color=MUTED).grid(row=7, column=0, sticky="w", padx=23, pady=(0, 24))

    def _topbar(self) -> None:
        bar = ctk.CTkFrame(self.content, fg_color=BG, height=84, corner_radius=0)
        bar.grid(row=0, column=0, sticky="ew", padx=28)
        bar.grid_columnconfigure(0, weight=1)
        bar.grid_propagate(False)
        self.page_title = ctk.CTkLabel(bar, text="Analysis", font=font(SIZE_PAGE, bold=True),
                                       text_color=TEXT, anchor="w")
        self.page_title.grid(row=0, column=0, sticky="sw", pady=(16, 0))
        self.page_description = ctk.CTkLabel(bar, text="", font=font(SIZE_BODY), text_color=MUTED,
                                             anchor="w")
        self.page_description.grid(row=1, column=0, sticky="nw", pady=(0, 12))
        self.top_status = ctk.CTkLabel(bar, text="", text_color=MUTED, font=font(SIZE_BODY))
        self.top_status.grid(row=0, column=1, rowspan=2, sticky="e")
        self.new_check_button = ctk.CTkButton(
            bar, text="New check", width=100, height=31, fg_color=RAISED,
            hover_color=RAISED, text_color=TEXT, command=self._new_check,
        )
        self.new_check_button.grid(row=0, column=2, rowspan=2, sticky="e", padx=(15, 0))

    def _app_menu(self) -> None:
        menu = Menu(self)
        file_menu = Menu(menu, tearoff=0)
        view_menu = Menu(menu, tearoff=0)
        mac = sys.platform == "darwin"
        modifier = "Command" if mac else "Control"
        shortcut = "⌘" if mac else "Ctrl+"
        file_menu.add_command(label="New Check", command=self._new_check, accelerator=f"{shortcut}N")
        file_menu.add_command(label="Open CCS Reference…", command=self._choose_reference,
                              accelerator=f"{shortcut}O")
        file_menu.add_command(label="Open Vehicle Logs…", command=self._choose_logs,
                              accelerator="⇧⌘O" if mac else "Ctrl+Shift+O")
        file_menu.add_command(label="Save Report As…", command=self._choose_output,
                              accelerator="⇧⌘S" if mac else "Ctrl+Shift+S")
        file_menu.add_separator()
        file_menu.add_command(label="Run Check", command=self._run, accelerator=f"{shortcut}R")
        file_menu.add_command(label="Open Workbook", command=self._open_workbook, accelerator=f"{shortcut}E")
        menu.add_cascade(label="File", menu=file_menu)
        for number, page in enumerate(("Analysis", "Findings", "Activity", "Settings"), start=1):
            view_menu.add_command(label=page, command=lambda name=page: self.show_page(name),
                                  accelerator=f"{shortcut}{number}")
            self.bind_all(f"<{modifier}-Key-{number}>", lambda _event, name=page: self.show_page(name))
        view_menu.add_separator()
        view_menu.add_command(label="Search Findings", command=self._focus_search, accelerator=f"{shortcut}F")
        menu.add_cascade(label="View", menu=view_menu)
        self.configure(menu=menu)
        self.bind_all(f"<{modifier}-n>", lambda _event: self._new_check())
        self.bind_all(f"<{modifier}-o>", lambda _event: self._choose_reference())
        self.bind_all(f"<{modifier}-Shift-O>", lambda _event: self._choose_logs())
        self.bind_all(f"<{modifier}-Shift-S>", lambda _event: self._choose_output())
        self.bind_all(f"<{modifier}-r>", lambda _event: self._run())
        self.bind_all(f"<{modifier}-e>", lambda _event: self._open_workbook())
        self.bind_all(f"<{modifier}-f>", lambda _event: self._focus_search())

    # ---------------------------------------------------------------- analysis
    def _analysis_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(0, weight=1)

        scroll = ctk.CTkScrollableFrame(page, fg_color=BG, corner_radius=0)
        scroll.grid(row=0, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)
        inputs = ctk.CTkFrame(scroll, fg_color="transparent")
        inputs.grid(row=0, column=0, sticky="ew", pady=(4, 0))
        inputs.grid_columnconfigure((0, 1), weight=1, uniform="file_columns")
        self._file_card(inputs, "reference", "1  CCS reference", "Required · CSV, TSV, or Excel",
                        0, 0, self._choose_reference)
        self._file_card(inputs, "logs", "2  Vehicle logs", "Required · standard or DBB format",
                        0, 1, self._choose_logs)
        self._file_card(inputs, "custom", "3  Vehicle applicability", "Optional · exact car XML or table",
                        1, 0, self._choose_custom)
        self._file_card(inputs, "output", "4  Excel report", "Summary sheet, plus optional debug evidence",
                        1, 1, self._choose_output)

        # Sticky run bar: always visible below the scrolling inputs.
        run_panel = self._panel(page)
        run_panel.grid(row=1, column=0, sticky="ew", pady=(12, 20))
        run_panel.grid_columnconfigure(0, weight=1)
        checklist = ctk.CTkFrame(run_panel, fg_color="transparent")
        checklist.grid(row=0, column=0, sticky="w", padx=21, pady=(17, 2))
        self.check_labels: dict[str, ctk.CTkLabel] = {}
        for key, label in (("reference", "Reference"), ("logs", "Logs"), ("output", "Report path")):
            item = ctk.CTkLabel(checklist, text=f"○  {label}", text_color=MUTED, font=font(SIZE_BODY, bold=True))
            item.pack(side="left", padx=(0, 18))
            self.check_labels[key] = item
        self.readiness = ctk.CTkLabel(run_panel, text="", text_color=MUTED, anchor="w", font=font(SIZE_BODY),
                                      wraplength=680, justify="left")
        self.readiness.grid(row=1, column=0, sticky="ew", padx=21, pady=(2, 4))
        self.progress = ctk.CTkProgressBar(run_panel, progress_color=ACCENT, fg_color=BORDER, height=7)
        self.progress.grid(row=2, column=0, sticky="ew", padx=21, pady=(6, 4))
        self.progress.set(0)
        self.progress_label = ctk.CTkLabel(run_panel, text="", text_color=MUTED, anchor="w",
                                           font=font(SIZE_SMALL), wraplength=680, justify="left")
        self.progress_label.grid(row=3, column=0, sticky="ew", padx=21, pady=(0, 14))
        self.run_button = ctk.CTkButton(run_panel, text="Run check", width=160, height=43,
                                        fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ACCENT_ON,
                                        font=font(SIZE_LABEL, bold=True), command=self._run)
        self.run_button.grid(row=0, column=1, rowspan=4, padx=21, pady=18)
        self._update_readiness()
        return page

    def _file_card(self, parent: ctk.CTkFrame, key: str, title: str, subtitle: str,
                   row: int, col: int, choose) -> None:
        card = self._panel(parent)
        card.grid(row=row, column=col, sticky="nsew", padx=(0, 8) if col == 0 else (8, 0), pady=(0, 16))
        card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(card, text=title, font=font(SIZE_TITLE - 1, bold=True),
                     text_color=TEXT).grid(row=0, column=0, sticky="w", padx=20, pady=(17, 3))
        chip = ctk.CTkLabel(card, text="", font=font(SIZE_SMALL, bold=True), text_color=MUTED,
                            fg_color=RAISED, corner_radius=RADIUS_BADGE, height=24)
        chip.grid(row=0, column=1, sticky="e", padx=(8, 18), pady=(17, 3))
        ctk.CTkLabel(card, text=subtitle, text_color=MUTED,
                     font=font(SIZE_SMALL)).grid(row=1, column=0, columnspan=2, sticky="w", padx=20)
        name = ctk.CTkLabel(card, text="No file selected", text_color=MUTED, anchor="w",
                            font=font(SIZE_BODY + 1, bold=True))
        name.grid(row=2, column=0, columnspan=2, sticky="ew", padx=20, pady=(17, 3))
        Tooltip(name, lambda k=key: self.paths[k])
        meta = ctk.CTkLabel(card, text="", text_color=MUTED, anchor="w", font=font(SIZE_SMALL),
                            wraplength=420, justify="left")
        meta.grid(row=3, column=0, columnspan=2, sticky="ew", padx=20, pady=(0, 13))
        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.grid(row=4, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 18))
        choose_button = ctk.CTkButton(actions, text="Choose file" if key != "output" else "Save as…", width=104,
                                      height=32, fg_color=RAISED, hover_color=RAISED, text_color=TEXT,
                                      command=choose)
        choose_button.pack(side="left", padx=(0, 7))
        secondary = ctk.CTkButton(actions, text="Preview" if key != "output" else "Open folder", width=96,
                                  height=32, fg_color="transparent", border_width=1, border_color=BORDER,
                                  hover_color=RAISED, text_color=TEXT, text_color_disabled=DISABLED,
                                  command=lambda k=key: self._preview_or_open(k))
        secondary.pack(side="left")
        widgets = {"card": card, "chip": chip, "name": name, "meta": meta, "choose": choose_button,
                   "secondary": secondary}
        if key == "custom":
            widgets["remove"] = ctk.CTkButton(actions, text="Remove", width=75, height=32,
                                              fg_color="transparent", hover_color=RAISED,
                                              text_color=MUTED, text_color_disabled=DISABLED,
                                              command=self._remove_custom)
            widgets["remove"].pack(side="left", padx=(7, 0))
        if key == "output":
            ctk.CTkSwitch(card, text="Include debug evidence (one row per trigger occurrence)",
                          variable=self.debug_enabled, text_color=TEXT, progress_color=ACCENT,
                          font=font(SIZE_SMALL)).grid(row=5, column=0, columnspan=2, sticky="w",
                                                      padx=20, pady=(0, 18))
        self.file_widgets[key] = widgets
        self._refresh_card(key)

    def _refresh_card(self, key: str) -> None:
        widgets = self.file_widgets[key]
        loaded = bool(self.paths[key])
        optional = key == "custom"
        if self.file_errors[key]:
            border, chip_text, chip_color = ABSENT, "✕  Error", ABSENT
        elif loaded:
            border, chip_text, chip_color = ACCENT, "✓  Ready", FOUND
        elif optional:
            border, chip_text, chip_color = BORDER, "Optional", MUTED
        else:
            border, chip_text, chip_color = BORDER, "Required", MUTED
        widgets["card"].configure(border_color=border)
        widgets["chip"].configure(text=f"  {chip_text}  ", text_color=chip_color)
        idle = "disabled" if self.busy else "normal"
        widgets["choose"].configure(state=idle)
        widgets["secondary"].configure(state="normal" if loaded and not self.busy else "disabled")
        if "remove" in widgets:
            widgets["remove"].configure(state="normal" if loaded and not self.busy else "disabled")

    # ---------------------------------------------------------------- findings
    def _findings_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)
        metric_row = ctk.CTkFrame(page, fg_color="transparent")
        metric_row.grid(row=0, column=0, sticky="ew", pady=(4, 16))
        metric_row.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="metrics")
        self.metric_labels: dict[str, ctk.CTkLabel] = {}
        self.metric_subs: dict[str, ctk.CTkLabel] = {}
        for idx, (key, title, color) in enumerate((
            ("found", "●  Found", FOUND), ("signal", "▲  Signal missing", MISSING),
            ("trigger", "✕  Trigger absent", ABSENT), ("null", "Null / empty values", MUTED),
        )):
            card = self._panel(metric_row)
            card.grid(row=0, column=idx, sticky="nsew", padx=(0, 8) if idx < 3 else 0)
            ctk.CTkLabel(card, text=title, text_color=MUTED, font=font(SIZE_SMALL)).pack(
                anchor="w", padx=17, pady=(14, 2))
            value = ctk.CTkLabel(card, text="—", text_color=color, font=font(SIZE_METRIC, bold=True))
            value.pack(anchor="w", padx=17)
            sub = ctk.CTkLabel(card, text="", text_color=MUTED, font=font(SIZE_SMALL - 1))
            sub.pack(anchor="w", padx=17, pady=(0, 12))
            self.metric_labels[key] = value
            self.metric_subs[key] = sub
        self._reset_metric_subs()

        toolbar = ctk.CTkFrame(page, fg_color="transparent")
        toolbar.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        toolbar.grid_columnconfigure(2, weight=1)
        self.summary_tab = self._tab_button(toolbar, "Summary", 0)
        self.custom_tab = self._tab_button(toolbar, "Applicability", 1)
        self.custom_tab.grid_remove()
        self.search_entry = ctk.CTkEntry(toolbar, placeholder_text="Search signal or trigger…   (⌘F)"
                                         if sys.platform == "darwin" else "Search signal or trigger…   (Ctrl+F)",
                                         fg_color=PANEL, border_color=BORDER, text_color=TEXT, width=260)
        self.search_entry.grid(row=0, column=2, sticky="e", padx=(8, 10))
        self.search_entry.bind("<KeyRelease>", self._schedule_populate)
        self.search_entry.bind("<Escape>", self._clear_search)
        self.status_menu = ctk.CTkOptionMenu(toolbar, values=["All", "Found", "Signal missing", "Trigger absent"],
                                             fg_color=RAISED, button_color=RAISED, text_color=TEXT,
                                             button_hover_color=RAISED, dropdown_fg_color=PANEL,
                                             dropdown_text_color=TEXT, dropdown_hover_color=RAISED,
                                             command=self._set_filter, width=145)
        self.status_menu.grid(row=0, column=3, sticky="e")

        body = ctk.CTkFrame(page, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", pady=(0, 12))
        # A fixed 2:1 split keeps the Evidence panel from collapsing or jumping between tabs.
        body.grid_columnconfigure(0, weight=2, uniform="findings")
        body.grid_columnconfigure(1, weight=1, uniform="findings", minsize=300)
        body.grid_rowconfigure(0, weight=1)
        table_panel = self._panel(body)
        table_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 9))
        table_panel.grid_columnconfigure(0, weight=1)
        table_panel.grid_rowconfigure(1, weight=1)
        self.table_caption = ctk.CTkLabel(table_panel, text="Run an analysis to see findings.",
                                          text_color=MUTED, anchor="w", font=font(SIZE_BODY))
        self.table_caption.grid(row=0, column=0, sticky="ew", padx=15, pady=(13, 8))
        table_frame = ctk.CTkFrame(table_panel, fg_color="transparent")
        table_frame.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        table_frame.grid_rowconfigure(0, weight=1)
        table_frame.grid_columnconfigure(0, weight=1)
        self._tree_style()
        self.tree = ttk.Treeview(table_frame, show="headings", selectmode="browse", style="Results.Treeview",
                                 height=6)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", self._selected_result)
        for tag, color in (("found", FOUND), ("missing", MISSING), ("absent", ABSENT)):
            self.tree.tag_configure(tag, foreground=color)
        self.tree.tag_configure("odd", background=ZEBRA)
        scroll_y = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview,
                                 style="Results.Vertical.TScrollbar")
        scroll_y.grid(row=0, column=1, sticky="ns")
        scroll_x = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview,
                                 style="Results.Horizontal.TScrollbar")
        scroll_x.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)

        self.detail = self._panel(body)
        self.detail.grid(row=0, column=1, sticky="nsew", padx=(9, 0))
        self.detail.grid_columnconfigure(0, weight=1)
        self.detail.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(self.detail, text="Evidence", text_color=TEXT,
                     font=font(SIZE_TITLE - 1, bold=True)).grid(row=0, column=0, sticky="w", padx=17, pady=(15, 8))
        self.detail_text = ctk.CTkTextbox(self.detail, fg_color=PANEL, text_color=TEXT, wrap="word",
                                          border_width=0, font=font(SIZE_BODY))
        self.detail_text.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 14))
        self._detail_tags()
        self._detail_placeholder()

        footer = self._panel(page)
        footer.grid(row=3, column=0, sticky="ew", pady=(0, 20))
        footer.grid_columnconfigure(0, weight=1)
        self.export_label = ctk.CTkLabel(footer, text="No workbook yet", text_color=MUTED,
                                         anchor="w", font=font(SIZE_BODY))
        self.export_label.grid(row=0, column=0, sticky="ew", padx=17, pady=12)
        Tooltip(self.export_label, lambda: self.completed_output_path)
        self.reveal_button = ctk.CTkButton(
            footer, text="Reveal", width=90, fg_color="transparent", border_width=1, border_color=BORDER,
            hover_color=RAISED, text_color=TEXT, text_color_disabled=DISABLED, state="disabled",
            command=lambda: self._open_path(str(Path(self.completed_output_path).parent)),
        )
        self.reveal_button.grid(row=0, column=1, padx=(0, 8))
        self.open_workbook_button = ctk.CTkButton(
            footer, text="Open workbook", width=140, fg_color=ACCENT,
            hover_color=ACCENT_HOVER, text_color=ACCENT_ON, state="disabled", command=self._open_workbook,
        )
        self.open_workbook_button.grid(row=0, column=2, padx=(0, 12), pady=10)
        return page

    def _activity_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(0, weight=1)
        panel = self._panel(page)
        panel.grid(row=0, column=0, sticky="nsew", pady=(4, 23))
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(0, weight=1)
        self.activity_text = ctk.CTkTextbox(panel, fg_color=PANEL, text_color=TEXT,
                                            font=font(SIZE_SMALL, mono=True), wrap="word")
        self.activity_text.grid(row=0, column=0, sticky="nsew", padx=15, pady=15)
        self.activity_text.tag_config("error", foreground=ABSENT)
        self.activity_text.tag_config("done", foreground=FOUND)
        self.activity_text.configure(state="disabled")
        return page

    def _settings_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        panel = self._panel(page)
        panel.grid(row=0, column=0, sticky="ew", pady=(4, 23))
        panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(panel, text="Appearance", text_color=TEXT,
                     font=font(SIZE_TITLE, bold=True)).grid(row=0, column=0, sticky="w", padx=22, pady=(20, 12))
        self.saved_skin = load_settings()["skin"]
        self.appearance_selector = ctk.CTkOptionMenu(
            panel, values=list(SKINS.values()), command=self._save_appearance,
            width=300, fg_color=RAISED, button_color=RAISED, button_hover_color=RAISED,
            text_color=TEXT, dropdown_fg_color=PANEL, dropdown_text_color=TEXT,
            dropdown_hover_color=RAISED, font=font(), dropdown_font=font(),
        )
        self.appearance_selector.set(SKINS[self.saved_skin])
        self.appearance_selector.grid(row=1, column=0, sticky="w", padx=22, pady=(0, 12))
        self.appearance_note = ctk.CTkLabel(panel, text="Applies after restart", text_color=MUTED,
                                           font=font(SIZE_BODY))
        self.appearance_note.grid(row=2, column=0, sticky="w", padx=22, pady=(0, 20))
        return page

    def _save_appearance(self, label: str) -> None:
        skin = next(key for key, value in SKINS.items() if value == label)
        try:
            save_skin(skin)
        except OSError:
            self.appearance_selector.set(SKINS[self.saved_skin])
            messagebox.showerror("Appearance", "Could not save your preference. Check access to your settings folder.")
            return
        self.saved_skin = skin
        self.appearance_note.configure(text="Applies after restart")

    # ----------------------------------------------------------------- helpers
    def _panel(self, parent):
        return ctk.CTkFrame(parent, fg_color=PANEL, border_width=1, border_color=BORDER, corner_radius=RADIUS_PANEL)

    def _tab_button(self, parent, name: str, col: int) -> ctk.CTkButton:
        button = ctk.CTkButton(parent, text=name, width=110, fg_color=RAISED if col == 0 else "transparent",
                               hover_color=RAISED, text_color=TEXT, height=34,
                               command=lambda: self._set_result_view(name))
        button.grid(row=0, column=col, padx=(0, 6))
        return button

    def _tree_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Results.Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=TEXT, rowheight=32, borderwidth=0, relief="flat",
                        font=self.table_font)
        style.layout("Results.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Results.Treeview.Heading", background=RAISED, foreground=MUTED,
                        relief="flat", borderwidth=0, bordercolor=RAISED, lightcolor=RAISED,
                        darkcolor=RAISED, font=self.table_heading_font, padding=(6, 6))
        style.map("Results.Treeview", background=[("selected", ACCENT)], foreground=[("selected", ACCENT_ON)])
        style.map("Results.Treeview.Heading", background=[("active", RAISED)])
        for orient in ("Vertical", "Horizontal"):
            name = f"Results.{orient}.TScrollbar"
            style.configure(name, background=RAISED, troughcolor=PANEL, bordercolor=PANEL,
                            lightcolor=RAISED, darkcolor=RAISED, arrowcolor=MUTED, gripcount=0,
                            relief="flat", borderwidth=0)
            style.map(name, background=[("active", BORDER)])

    def _detail_tags(self) -> None:
        box = self.detail_text._textbox  # tags with fonts need the underlying tk Text
        family = self.table_font.actual("family")
        box.tag_configure("verdict", font=(family, 15, "bold"), spacing3=10)
        for tag, color in (("found", FOUND), ("missing", MISSING), ("absent", ABSENT)):
            box.tag_configure(tag, foreground=color)
        box.tag_configure("section", font=(family, 11, "bold"), foreground=MUTED, spacing1=12, spacing3=4)
        box.tag_configure("label", foreground=MUTED, font=(family, 11))
        box.tag_configure("value", font=(family, 13), spacing3=6)
        box.tag_configure("mono", font=(MONO_FAMILY, 12), spacing3=6)
        box.tag_configure("json", font=(MONO_FAMILY, 11), background=BG, lmargin1=8, lmargin2=8,
                          rmargin=8, spacing1=2)
        box.tag_configure("hit", foreground=ACCENT, font=(MONO_FAMILY, 11, "bold"))
        box.tag_configure("muted", foreground=MUTED, font=(family, 13))

    def show_page(self, name: str) -> None:
        if str(self.nav[name].cget("state")) == "disabled":
            return
        for page in self.pages.values():
            page.grid_forget()
        self.pages[name].grid(row=1, column=0, sticky="nsew", padx=28)
        self.active_view = name
        self.page_title.configure(text="Run activity" if name == "Activity" else name)
        self.page_description.configure(text=PAGE_DESCRIPTIONS[name])
        for label, button in self.nav.items():
            button.configure(fg_color=RAISED if label == name else "transparent",
                             text_color=ACCENT if label == name else MUTED)

    def _update_nav(self) -> None:
        if self.summary is None:
            self.nav["Findings"].configure(text="Findings", state="disabled")
            return
        problems = int((self.summary["Status"] != "FOUND").sum()) if "Status" in self.summary else 0
        self.nav["Findings"].configure(state="normal",
                                       text=f"Findings   ·  {problems:,}" if problems else "Findings   ✓")

    def _focus_search(self) -> None:
        if self.summary is not None:
            self.show_page("Findings")
            self.search_entry.focus_set()

    def _clear_search(self, _event=None) -> None:
        self.search_entry.delete(0, "end")
        self.status_menu.set("All")
        self.result_filter = "All"
        self._populate_results()

    # -------------------------------------------------------------- file input
    def _choose_reference(self) -> None:
        if self.busy:
            return
        path = filedialog.askopenfilename(title="Choose CCS reference", filetypes=self._table_types())
        if not path:
            return
        try:
            self.reference = load_reference_file(path)
            self.paths["reference"] = path
            self.file_errors["reference"] = False
            self._invalidate_results()
            if not self.paths["output"]:
                self.paths["output"] = str(self._suggest_output_path(Path(path)))
                self._set_file("output", "Saved beside the reference")
            eligible = self.reference.fillna("")
            eligible_count = int(((eligible["Report event"].astype(str).str.strip() != "") &
                                  (eligible["Signal long name"].astype(str).str.strip() != "")).sum())
            source = "Upload condition" if "Reference trigger source" in self.reference.columns else "Report event"
            self._set_file("reference", f"{plural(len(self.reference), 'row')} · {eligible_count:,} eligible · "
                                        f"triggers from {source}")
            self._log(f"Loaded reference: {Path(path).name} ({plural(eligible_count, 'eligible row')})")
        except Exception as exc:
            self._file_error("reference", exc)
        self._update_readiness()

    def _choose_logs(self) -> None:
        if self.busy:
            return
        path = filedialog.askopenfilename(title="Choose vehicle logs", filetypes=self._table_types())
        if not path:
            return
        try:
            self.logs = load_logs_file(path)
            self.paths["logs"] = path
            self.file_errors["logs"] = False
            self._invalidate_results()
            usable = int((self.logs["triggerOrContext"].fillna("").astype(str).str.strip() != "").sum())
            trigger_source = self.logs.get("Log trigger source")
            if trigger_source is not None:
                column_count = int((trigger_source == "column").sum())
                message_count = int((trigger_source == "message").sum())
                if column_count and message_count:
                    source = f"{column_count:,} from column + {message_count:,} from JSON"
                elif message_count:
                    source = f"{message_count:,} extracted from JSON (DBB)"
                elif column_count:
                    source = "trigger column"
                else:
                    source = "no usable triggers"
            else:
                source = "trigger source unavailable"
            distinct = self.logs["triggerOrContext"].fillna("").astype(str).str.strip()
            distinct = distinct[distinct != ""].nunique()
            self._set_file("logs", f"{plural(len(self.logs), 'row')} · {usable:,} with trigger · "
                                   f"{plural(int(distinct), 'distinct trigger')} · {source}")
            self._log(f"Loaded logs: {Path(path).name} ({usable:,} with trigger)")
        except Exception as exc:
            self._file_error("logs", exc)
        self._update_readiness()

    def _choose_custom(self) -> None:
        if self.busy:
            return
        path = filedialog.askopenfilename(title="Choose vehicle applicability", filetypes=[
            ("Applicability", "*.xml *.csv *.xlsx *.xls *.xlsm *.tsv"), ("All files", "*.*")])
        if not path:
            return
        try:
            self.custom = load_custom_file(path)
            self.paths["custom"] = path
            self.file_errors["custom"] = False
            self._invalidate_results()
            self._set_file("custom", plural(len(self.custom), "applicability row"))
            self._log(f"Loaded applicability: {Path(path).name}")
        except Exception as exc:
            self._file_error("custom", exc)
        self._update_readiness()

    def _choose_output(self) -> None:
        if self.busy:
            return
        suggested = Path(self.paths["output"]) if self.paths["output"] else Path(DEFAULT_OUTPUT_NAME)
        path = filedialog.asksaveasfilename(
            title="Save Excel report", defaultextension=".xlsx",
            initialdir=str(suggested.parent), initialfile=suggested.name,
            filetypes=[("Excel workbook", "*.xlsx")],
        )
        if path:
            if path != self.paths["output"]:
                self._invalidate_results()
            self.paths["output"] = path
            self._set_file("output", "Workbook destination")
            self._update_readiness()

    def _remove_custom(self) -> None:
        if self.busy:
            return
        self.custom = None
        self.paths["custom"] = ""
        self.file_errors["custom"] = False
        self.file_widgets["custom"]["name"].configure(text="No file selected", text_color=MUTED)
        self.file_widgets["custom"]["meta"].configure(text="", text_color=MUTED)
        self._invalidate_results()
        self._refresh_card("custom")
        self._log("Vehicle applicability removed.")

    def _new_check(self) -> None:
        if self.busy:
            return
        if any(self.paths.values()) and not messagebox.askyesno(
            "New check", "Clear the current inputs and findings? The saved workbook will remain on disk."
        ):
            return
        self.reference = self.logs = self.custom = None
        self.paths = {"reference": "", "logs": "", "custom": "", "output": ""}
        self.file_errors = {key: False for key in self.file_errors}
        for widgets in self.file_widgets.values():
            widgets["name"].configure(text="No file selected", text_color=MUTED)
            widgets["meta"].configure(text="", text_color=MUTED)
        self._invalidate_results()
        self.progress.set(0)
        self.top_status.configure(text="", text_color=MUTED)
        self._update_readiness()
        self.show_page("Analysis")
        self._log("Started a new check.")

    def _invalidate_results(self) -> None:
        self.summary = None
        self.debug = None
        self.applicability = None
        self.haystack = {}
        self.completed_output_path = ""
        self.result_view = "Summary"
        self.custom_tab.grid_remove()
        self.custom_tab.configure(fg_color="transparent")
        self.summary_tab.configure(fg_color=RAISED)
        self.status_menu.configure(state="normal")
        self.export_label.configure(text="Run the check to create a new workbook", text_color=MUTED)
        self.open_workbook_button.configure(state="disabled")
        self.reveal_button.configure(state="disabled")
        for label in self.metric_labels.values():
            label.configure(text="—")
        self._reset_metric_subs()
        self._update_nav()
        self._populate_results()

    def _reset_metric_subs(self) -> None:
        for key, text in (("found", "of eligible signals"), ("signal", "under a seen trigger"),
                          ("trigger", "not in these logs"), ("null", "values without data")):
            self.metric_subs[key].configure(text=text)

    @staticmethod
    def _table_types():
        return [("Tables", "*.csv *.tsv *.xlsx *.xls *.xlsm"), ("All files", "*.*")]

    @staticmethod
    def _suggest_output_path(reference_path: Path) -> Path:
        destination = reference_path.with_name(DEFAULT_OUTPUT_NAME)
        if not destination.exists():
            return destination
        for number in range(2, 1000):
            candidate = destination.with_name(f"{destination.stem}-{number}{destination.suffix}")
            if not candidate.exists():
                return candidate
        raise ValueError("Could not find an unused report filename beside the reference.")

    @staticmethod
    def _compact_filename(filename: str, limit: int = 38) -> str:
        if len(filename) <= limit:
            return filename
        tail = filename[-18:]
        return f"{filename[:limit - len(tail) - 1]}…{tail}"

    def _set_file(self, key: str, meta: str) -> None:
        filename = self._compact_filename(Path(self.paths[key]).name)
        self.file_widgets[key]["name"].configure(text=filename, text_color=TEXT)
        self.file_widgets[key]["meta"].configure(text=meta, text_color=MUTED)
        self._refresh_card(key)

    def _file_error(self, key: str, exc: Exception) -> None:
        if key == "reference":
            self.reference = None
        elif key == "logs":
            self.logs = None
        elif key == "custom":
            self.custom = None
        self.paths[key] = ""
        self.file_errors[key] = True
        self._invalidate_results()
        self.file_widgets[key]["name"].configure(text="No file loaded", text_color=MUTED)
        self.file_widgets[key]["meta"].configure(text=f"Could not load: {exc}", text_color=ABSENT)
        self._refresh_card(key)
        self._log(f"{key.capitalize()} load failed: {exc}")

    def _update_readiness(self) -> None:
        loaded = {"reference": self.reference is not None, "logs": self.logs is not None,
                  "output": bool(self.paths["output"])}
        ready = all(loaded.values())
        names = {"reference": "Reference", "logs": "Logs", "output": "Report path"}
        for key, label in self.check_labels.items():
            label.configure(text=f"{'✓' if loaded[key] else '○'}  {names[key]}",
                            text_color=FOUND if loaded[key] else MUTED)
        self.run_button.configure(state="normal" if ready and not self.busy else "disabled")
        for key in self.file_widgets:
            self._refresh_card(key)
        self.new_check_button.configure(state="disabled" if self.busy else "normal")
        if self.busy:
            self.readiness.configure(text="Analysis running…", text_color=ACCENT)
        elif ready:
            self.readiness.configure(text="Inputs ready. Run the check to inspect findings.", text_color=TEXT)
        else:
            missing = [names[key].lower() for key, ok in loaded.items() if not ok]
            self.readiness.configure(text="Add the " + " and ".join(missing) + " to begin.", text_color=MUTED)

    def _preview_or_open(self, key: str) -> None:
        if key == "output":
            if self.paths[key]:
                self._open_path(str(Path(self.paths[key]).parent))
            return
        df = {"reference": self.reference, "logs": self.logs, "custom": self.custom}[key]
        if df is None:
            return
        window = ctk.CTkToplevel(self)
        window.title(f"Preview — {Path(self.paths[key]).name}")
        window.geometry("930x480")
        window.configure(fg_color=BG)
        box = ctk.CTkTextbox(window, fg_color=PANEL, text_color=TEXT,
                             font=font(SIZE_SMALL, mono=True), wrap="none")
        box.pack(fill="both", expand=True, padx=15, pady=15)
        box.insert("1.0", f"{plural(len(df), 'row')} · {plural(len(df.columns), 'column')}\n\n"
                          + df.head(12).to_string(index=False))
        box.configure(state="disabled")

    # ---------------------------------------------------------------- running
    def _run(self) -> None:
        if self.busy:
            return
        if self.reference is None or self.logs is None or not self.paths["output"]:
            self.show_page("Analysis")
            self._update_readiness()
            self.readiness.configure(text_color=MISSING)
            return
        config = CheckConfig(self.paths["reference"], self.paths["logs"], self.paths["output"],
                             self.debug_enabled.get(), self.paths["custom"] or None)
        self._invalidate_results()
        self.busy = True
        self.progress.set(0)
        self.progress_label.configure(text="Starting analysis…", text_color=MUTED)
        self.top_status.configure(text="Running check", text_color=ACCENT)
        self._update_readiness()
        self._log("Analysis started.")
        reference = self.reference.copy()
        logs = self.logs.copy()
        threading.Thread(target=self._run_worker, args=(reference, logs, config), daemon=True).start()

    def _run_worker(self, reference: pd.DataFrame, logs: pd.DataFrame, config: CheckConfig) -> None:
        try:
            summary, debug = run_signal_check(
                reference, logs, config,
                progress_callback=lambda value: self.events.put(("progress", value)),
                log_callback=lambda value: self.events.put(("log", value)),
            )
            applicability = None
            if config.custom_path:
                try:
                    applicability = pd.read_excel(
                        config.output_path,
                        sheet_name="Custom Applicability",
                        dtype=str,
                        keep_default_na=False,
                    )
                except ValueError:
                    applicability = pd.DataFrame()
            self.events.put(("done", (summary, debug, applicability, config.output_path)))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def _process_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "progress":
                    line = str(payload)
                    self.progress_label.configure(text=line, text_color=MUTED)
                    try:
                        fraction = line.split(":", 1)[0].split(" ")[1]
                        done, total = map(int, fraction.split("/"))
                        self.progress.set(done / total if total else 0)
                    except (ValueError, IndexError):
                        pass
                elif kind == "log":
                    self._log(str(payload))
                elif kind == "done":
                    self.summary, self.debug, self.applicability, output = payload
                    self.busy = False
                    self.completed_output_path = output
                    self.progress.set(1)
                    self.progress_label.configure(text=f"Completed · {plural(len(self.summary), 'eligible signal')}",
                                                  text_color=MUTED)
                    self.top_status.configure(text="✓  Check complete", text_color=FOUND)
                    self.export_label.configure(text=f"✓  Workbook saved  ·  {Path(output).name}", text_color=FOUND)
                    self.open_workbook_button.configure(state="normal")
                    self.reveal_button.configure(state="normal")
                    if self.applicability is not None:
                        self.custom_tab.grid()
                    self._update_readiness()
                    self._update_metrics()
                    self._update_nav()
                    self._populate_results()
                    self._log(f"Analysis complete. Workbook: {output}")
                    self.show_page("Findings")
                elif kind == "error":
                    self.busy = False
                    self.top_status.configure(text="✕  Check failed", text_color=ABSENT)
                    self.progress.set(0)
                    self.progress_label.configure(text=f"{payload}  ·  Your inputs are kept; fix the issue and "
                                                       "run again. Details are in Activity.", text_color=ABSENT)
                    self._update_readiness()
                    self._log(f"Analysis failed: {payload}")
        except queue.Empty:
            pass
        self.after(100, self._process_events)

    def _update_metrics(self) -> None:
        if self.summary is None:
            return
        status = self.summary["Status"] if "Status" in self.summary.columns else pd.Series(dtype=str)
        nulls = pd.to_numeric(self.summary.get("Null/Empty Occurrences", pd.Series(dtype=float)),
                              errors="coerce").fillna(0)
        counts = {
            "found": int((status == "FOUND").sum()),
            "signal": int((status == "SIGNAL NOT FOUND").sum()),
            "trigger": int((status == "TRIGGER NOT FOUND").sum()),
            "null": int(nulls.sum()),
        }
        for key, value in counts.items():
            self.metric_labels[key].configure(text=f"{value:,}")
        total = len(self.summary)
        rate = counts["found"] / total * 100 if total else 0
        self.metric_subs["found"].configure(text=f"of {total:,} eligible · {rate:.1f}%")
        self.metric_subs["null"].configure(text=f"in {plural(int((nulls > 0).sum()), 'signal')}")

    # ------------------------------------------------------------ results table
    def _set_result_view(self, name: str) -> None:
        self.result_view = name
        self.sort_column = ""
        self.sort_reverse = False
        self.summary_tab.configure(fg_color=RAISED if name == "Summary" else "transparent")
        self.custom_tab.configure(fg_color=RAISED if name == "Applicability" else "transparent")
        self.status_menu.configure(state="disabled" if name == "Applicability" else "normal")
        self._populate_results()

    def _set_filter(self, value: str) -> None:
        self.result_filter = value
        self._populate_results()

    def _schedule_populate(self, _event=None) -> None:
        if self.search_job is not None:
            self.after_cancel(self.search_job)
        self.search_job = self.after(180, self._populate_results)

    def _status_map(self) -> dict:
        return SUMMARY_STATUS if self.result_view == "Summary" else APPLICABILITY_STATUS

    def _haystack(self, frame: pd.DataFrame, columns: list[str]) -> pd.Series:
        cached = self.haystack.get(self.result_view)
        if cached is not None and len(cached) == len(frame):
            return cached
        labels = frame.get("Status", pd.Series("", index=frame.index)).astype(str).map(
            lambda raw: self._status_map().get(raw, (raw,))[0])
        text = labels
        for column in columns:
            if column in frame.columns:
                text = text + " " + frame[column].astype(str)
        cached = text.str.casefold()
        self.haystack[self.result_view] = cached
        return cached

    def _populate_results(self) -> None:
        self.search_job = None
        frame = self.summary if self.result_view == "Summary" else self.applicability
        self.tree.delete(*self.tree.get_children())
        self._detail_placeholder()
        specs = SUMMARY_COLUMNS if self.result_view == "Summary" else APPLICABILITY_COLUMNS
        columns = [column for column, *_ in specs]
        self.tree.configure(columns=columns)
        for column, heading, width, anchor in specs:
            arrow = ""
            if column == self.sort_column:
                arrow = "  ▼" if self.sort_reverse else "  ▲"
            self.tree.heading(column, text=heading + arrow, anchor=anchor,
                              command=lambda col=column: self._sort_results(col))
            self.tree.column(column, width=width, minwidth=70, anchor=anchor,
                             stretch=column == "Signal long name")
        if frame is None or frame.empty:
            self.table_caption.configure(text="Run an analysis to see findings." if frame is None
                                         else f"No {self.result_view.lower()} rows in this run.")
            return

        mask = pd.Series(True, index=frame.index)
        if self.result_view == "Summary" and self.result_filter != "All":
            mask &= frame["Status"] == FILTER_TO_STATUS[self.result_filter]
        search = self.search_entry.get().strip().casefold()
        if search:
            mask &= self._haystack(frame, columns).str.contains(search, regex=False)
        view = frame[mask]

        status_map = self._status_map()
        if self.sort_column and self.sort_column != "Status" and self.sort_column in view.columns:
            series = view[self.sort_column]
            numeric = pd.to_numeric(series, errors="coerce")
            if self.sort_column in NUMERIC_COLUMNS or numeric.notna().all():
                key = numeric.fillna(float("-inf"))
            else:
                key = series.astype(str).str.casefold()
            order = key.sort_values(ascending=not self.sort_reverse, kind="stable").index
        else:
            # Default and Status sort: problems first, then by long name.
            rank = view.get("Status", pd.Series("", index=view.index)).astype(str).map(
                lambda raw: status_map.get(raw, ("", "", "", 9))[3])
            name = view.get("Signal long name", pd.Series("", index=view.index)).astype(str).str.casefold()
            ordered = pd.DataFrame({"rank": rank, "name": name}).sort_values(["rank", "name"], kind="stable")
            order = ordered.index[::-1] if self.sort_reverse else ordered.index

        for position, index in enumerate(order):
            row = view.loc[index]
            raw_status = str(row.get("Status", ""))
            label, tag, _color, _rank = status_map.get(raw_status, (raw_status, "", "", 9))
            values = [label] + [str(row.get(col, ""))[:130] for col in columns[1:]]
            tags = tuple(t for t in (tag, "odd" if position % 2 else "") if t)
            self.tree.insert("", "end", iid=str(index), values=values, tags=tags)
        self.table_caption.configure(text=f"{len(view):,} of {plural(len(frame), 'row')} · {self.result_view}")

    def _sort_results(self, column: str) -> None:
        self.sort_reverse = not self.sort_reverse if self.sort_column == column else False
        self.sort_column = column
        self._populate_results()

    # ---------------------------------------------------------------- evidence
    def _detail_placeholder(self) -> None:
        self._write_detail([("Select a row to see why it got its status, which JSON key matched, "
                             "and the raw messages behind it.", ("muted",))])

    def _write_detail(self, parts: list[tuple[str, tuple]], highlight: list[str] | None = None) -> None:
        box = self.detail_text._textbox
        self.detail_text.configure(state="normal")
        box.delete("1.0", "end")
        for text, tags in parts:
            box.insert("end", text, tags)
        for key in highlight or []:
            needle = f'"{key}"'
            start = "1.0"
            while True:
                pos = box.search(needle, start, stopindex="end")
                if not pos:
                    break
                end = f"{pos}+{len(needle)}c"
                if "json" in box.tag_names(pos):
                    box.tag_add("hit", pos, end)
                start = end
        self.detail_text.configure(state="disabled")

    @staticmethod
    def _field_parts(fields: list[tuple[str, object, bool]]) -> list[tuple[str, tuple]]:
        parts: list[tuple[str, tuple]] = []
        for label, value, mono in fields:
            text = str(value).strip() if value is not None else ""
            parts.append((f"{label}\n", ("label",)))
            parts.append((f"{text or '—'}\n", ("mono" if mono else "value",)))
        return parts

    @staticmethod
    def _int(value) -> int:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return 0

    def _summary_verdict(self, row: pd.Series) -> str:
        name = str(row.get("Signal short name", "") or row.get("Signal long name", "")).strip() or "this signal"
        trigger = str(row.get("Trigger", "")).strip() or "its trigger"
        triggers = self._int(row.get("Trigger Occurrences"))
        signals = self._int(row.get("Signal Occurrences"))
        nulls = self._int(row.get("Null/Empty Occurrences"))
        status = str(row.get("Status", ""))
        if status == "TRIGGER NOT FOUND":
            return f"Trigger {trigger} never occurred in these logs, so {name} could not be checked."
        if status == "SIGNAL NOT FOUND":
            return f"Trigger {trigger} occurred {triggers:,}×, but {name} never appeared in its data."
        sentence = f"{name} was found {signals:,}× across {plural(triggers, 'occurrence')} of {trigger}."
        if nulls:
            sentence += f" {nulls:,} of those values were null or empty."
        return sentence

    @staticmethod
    def _pretty_message(raw: object) -> str:
        text = "" if raw is None else str(raw)
        try:
            return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except (TypeError, ValueError):
            return text

    def _selected_result(self, _event=None) -> None:
        chosen = self.tree.selection()
        frame = self.summary if self.result_view == "Summary" else self.applicability
        if not chosen or frame is None:
            return
        row = frame.loc[int(chosen[0])]
        raw_status = str(row.get("Status", ""))
        label, tag, _color, _rank = self._status_map().get(raw_status, (raw_status, "", "", 9))
        if self.result_view == "Summary":
            self._summary_detail(row, label, tag)
        else:
            self._applicability_detail(row, label, tag)

    def _summary_detail(self, row: pd.Series, label: str, tag: str) -> None:
        parts: list[tuple[str, tuple]] = [
            (f"{label}\n", ("verdict", tag)),
            (f"{self._summary_verdict(row)}\n", ("value",)),
            ("SIGNAL\n", ("section",)),
        ]
        parts += self._field_parts([
            ("Long name", row.get("Signal long name"), False),
            ("Short name", row.get("Signal short name"), True),
            ("Trigger", row.get("Trigger"), True),
            ("Reference row", row.get("Reference Row"), False),
        ])
        parts.append(("MATCH\n", ("section",)))
        parts += self._field_parts([
            ("Occurrences", f"{self._int(row.get('Signal Occurrences')):,} signal · "
                            f"{self._int(row.get('Trigger Occurrences')):,} trigger · "
                            f"{self._int(row.get('Null/Empty Occurrences')):,} null/empty", False),
            ("Matched key(s)", row.get("Matched Key(s)"), True),
            ("Match strategy", row.get("Match Strategy"), False),
            ("Values seen", row.get("Values Seen"), True),
        ])
        highlight: list[str] = [k.strip() for k in str(row.get("Matched Key(s)", "")).split("|") if k.strip()]
        if self.debug is not None and not self.debug.empty:
            if "Reference Row" in self.debug.columns and "Reference Row" in row.index:
                evidence = self.debug[self.debug["Reference Row"] == row["Reference Row"]]
            else:
                evidence = self.debug
                for key in ("Signal long name", "Signal short name", "Signal name", "Trigger"):
                    if key in evidence.columns:
                        evidence = evidence[evidence[key] == row.get(key, "")]
            parts.append((f"OCCURRENCES  ·  {len(evidence):,}\n", ("section",)))
            for position, (_, item) in enumerate(evidence.head(20).iterrows()):
                matched = str(item.get("Matched Signal", "")) == "YES"
                mark = "●" if matched else "○"
                parts.append((f"{mark}  #{item.get('Occurrence Index')}   ", ("found" if matched else "muted",)))
                parts.append((f"key {item.get('Matched Key') or '—'}   value {item.get('Extracted Value') or '—'}\n",
                              ("mono",)))
                message = self._pretty_message(item.get("Raw Message"))
                if position >= 5:
                    message = message.replace("\n", " ")
                    message = message[:200] + ("…" if len(message) > 200 else "")
                parts.append((message + "\n", ("json",)))
                parts.append(("\n", ()))
            if len(evidence) > 20:
                parts.append(("More occurrences are in the exported Debug sheet.\n", ("muted",)))
        else:
            parts.append(("\nTurn on debug evidence before running to see each trigger occurrence here.\n",
                          ("muted",)))
        self._write_detail(parts, highlight)

    def _applicability_detail(self, row: pd.Series, label: str, tag: str) -> None:
        parts: list[tuple[str, tuple]] = [(f"{label}\n", ("verdict", tag)), ("CUSTOM\n", ("section",))]
        parts += self._field_parts([
            ("Short name", row.get("Custom Signal short name"), True),
            ("Trigger", row.get("Custom Trigger"), True),
            ("Setting", row.get("Custom Setting"), False),
            ("Source file", row.get("Custom Source File"), False),
        ])
        parts.append(("CCS SUMMARY\n", ("section",)))
        parts += self._field_parts([
            ("Signal long name", row.get("Signal long name"), False),
            ("Summary trigger", row.get("Summary Trigger"), True),
            ("Summary status", row.get("Summary Status"), False),
            ("Reference row", row.get("Reference Row"), False),
        ])
        parts.append(("MATCHING RULE\n", ("section",)))
        parts.append(("The custom short name is matched to the CCS. A matching custom trigger selects the closest "
                      "summary row when one exists; a different trigger does not make the signal inapplicable.\n",
                      ("value",)))
        self._write_detail(parts)

    # ------------------------------------------------------------------- misc
    def _log(self, value: str) -> None:
        entry = f"{datetime.now():%H:%M:%S}  {value}"
        self.activity.append(entry)
        lowered = value.casefold()
        tag = "error" if ("failed" in lowered or "error" in lowered) else "done" if "complete" in lowered else None
        self.activity_text.configure(state="normal")
        self.activity_text.insert("end", entry + "\n", tag)
        self.activity_text.see("end")
        self.activity_text.configure(state="disabled")

    def _open_workbook(self) -> None:
        if self.completed_output_path:
            self._open_path(self.completed_output_path)

    def _open_path(self, path: str) -> None:
        if not path or not Path(path).exists():
            messagebox.showinfo("File unavailable", "The file or folder is not available yet.")
            return
        if sys.platform == "darwin":
            subprocess.run(["open", path], check=False)
        elif os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.run(["xdg-open", path], check=False)


if __name__ == "__main__":
    Observatory().mainloop()
