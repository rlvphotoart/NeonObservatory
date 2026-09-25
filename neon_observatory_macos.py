"""Neon Observatory desktop workbench for macOS and Windows.

The analysis rules remain in signal_checker_core.py. This module owns only the UI.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from tkinter import Menu, filedialog, messagebox, ttk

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


BG = "#0B1117"
PANEL = "#121B24"
RAISED = "#192631"
BORDER = "#2D414C"
TEXT = "#E9F2F5"
MUTED = "#A8BCC5"
ACCENT = "#58D6D1"
FOUND = "#75D6AC"
MISSING = "#F2C879"
ABSENT = "#F58F8F"

ctk.set_appearance_mode("dark")


class Observatory(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Neon Observatory")
        self.geometry("1360x880")
        self.minsize(960, 680)
        self.configure(fg_color=BG)

        self.reference: pd.DataFrame | None = None
        self.logs: pd.DataFrame | None = None
        self.custom: pd.DataFrame | None = None
        self.summary: pd.DataFrame | None = None
        self.debug: pd.DataFrame | None = None
        self.applicability: pd.DataFrame | None = None
        self.completed_output_path = ""
        self.paths = {"reference": "", "logs": "", "custom": "", "output": ""}
        self.busy = False
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.activity: list[str] = []
        self.file_widgets: dict[str, dict[str, ctk.CTkLabel | ctk.CTkButton]] = {}
        self.active_view = "Analysis"
        self.result_view = "Summary"
        self.result_filter = "All"
        self.sort_column = ""
        self.sort_reverse = False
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
        }
        self.show_page("Analysis")
        self._log("Ready for a new analysis.")
        self.after(100, self._process_events)

    def _sidebar(self) -> None:
        side = ctk.CTkFrame(self, width=222, fg_color=PANEL, corner_radius=0)
        side.grid(row=0, column=0, sticky="nsew")
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(6, weight=1)
        ctk.CTkLabel(side, text="◈", font=ctk.CTkFont(size=31), text_color=ACCENT).grid(
            row=0, column=0, sticky="w", padx=24, pady=(24, 0)
        )
        ctk.CTkLabel(side, text="NEON\nOBSERVATORY", justify="left", anchor="w",
                     font=ctk.CTkFont(size=18, weight="bold"), text_color=TEXT).grid(
            row=1, column=0, sticky="ew", padx=24, pady=(0, 34)
        )
        self.nav: dict[str, ctk.CTkButton] = {}
        for row, label in enumerate(("Analysis", "Findings", "Activity"), start=2):
            self.nav[label] = ctk.CTkButton(
                side, text=label, anchor="w", height=43, corner_radius=9,
                fg_color="transparent", hover_color=RAISED, text_color=MUTED,
                font=ctk.CTkFont(size=15), command=lambda name=label: self.show_page(name),
            )
            self.nav[label].grid(row=row, column=0, sticky="ew", padx=13, pady=3)
        ctk.CTkLabel(side, text="LOCAL DESKTOP ANALYSIS", font=ctk.CTkFont(size=11),
                     text_color=MUTED).grid(row=7, column=0, sticky="w", padx=23, pady=(0, 24))

    def _topbar(self) -> None:
        bar = ctk.CTkFrame(self.content, fg_color=BG, height=68, corner_radius=0)
        bar.grid(row=0, column=0, sticky="ew", padx=28)
        bar.grid_columnconfigure(0, weight=1)
        bar.grid_propagate(False)
        self.page_title = ctk.CTkLabel(bar, text="Analysis", font=ctk.CTkFont(size=24, weight="bold"),
                                       text_color=TEXT)
        self.page_title.grid(row=0, column=0, sticky="w", pady=16)
        self.top_status = ctk.CTkLabel(bar, text="No analysis running", text_color=MUTED,
                                       font=ctk.CTkFont(size=13))
        self.top_status.grid(row=0, column=1, sticky="e", pady=16)
        self.new_check_button = ctk.CTkButton(
            bar, text="New check", width=100, height=31, fg_color=RAISED,
            hover_color=BORDER, text_color=TEXT, command=self._new_check,
        )
        self.new_check_button.grid(row=0, column=2, sticky="e", padx=(15, 0), pady=16)

    def _app_menu(self) -> None:
        menu = Menu(self)
        file_menu = Menu(menu, tearoff=0)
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
        menu.add_cascade(label="File", menu=file_menu)
        self.configure(menu=menu)
        self.bind_all(f"<{modifier}-n>", lambda _event: self._new_check())
        self.bind_all(f"<{modifier}-o>", lambda _event: self._choose_reference())
        self.bind_all(f"<{modifier}-Shift-O>", lambda _event: self._choose_logs())
        self.bind_all(f"<{modifier}-Shift-S>", lambda _event: self._choose_output())
        self.bind_all(f"<{modifier}-r>", lambda _event: self._run())

    def _analysis_page(self) -> ctk.CTkScrollableFrame:
        page = ctk.CTkScrollableFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        self._heading(page, "New analysis", "Load a CCS reference and vehicle logs, then check the signals.", 0)

        inputs = ctk.CTkFrame(page, fg_color="transparent")
        inputs.grid(row=1, column=0, sticky="ew", pady=(9, 18))
        inputs.grid_columnconfigure((0, 1), weight=1, uniform="file_columns")
        self._file_card(inputs, "reference", "1  CCS reference", "Required · CSV, TSV, or Excel",
                        0, 0, self._choose_reference)
        self._file_card(inputs, "logs", "2  Vehicle logs", "Required · standard or DBB format",
                        0, 1, self._choose_logs)
        self._file_card(inputs, "custom", "3  Vehicle applicability", "Optional · exact car XML or table",
                        1, 0, self._choose_custom)
        self._file_card(inputs, "output", "4  Excel report", "Summary and optional debug evidence",
                        1, 1, self._choose_output)

        options = self._panel(page)
        options.grid(row=2, column=0, sticky="ew", pady=(0, 18))
        options.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(options, text="Run options", font=ctk.CTkFont(size=17, weight="bold"),
                     text_color=TEXT).grid(row=0, column=0, sticky="w", padx=21, pady=(18, 3))
        ctk.CTkLabel(options, text="Include a Debug sheet with one row for each trigger occurrence.",
                     text_color=MUTED, font=ctk.CTkFont(size=13)).grid(row=1, column=0, sticky="w", padx=21)
        ctk.CTkSwitch(options, text="Include debug evidence", variable=self.debug_enabled,
                      text_color=TEXT, progress_color=ACCENT).grid(row=2, column=0, sticky="w", padx=21, pady=(16, 19))

        run_panel = self._panel(page)
        run_panel.grid(row=3, column=0, sticky="ew", pady=(0, 24))
        run_panel.grid_columnconfigure(0, weight=1)
        self.readiness = ctk.CTkLabel(run_panel, text="Add the two required files to begin.", text_color=MUTED,
                                       anchor="w", font=ctk.CTkFont(size=14))
        self.readiness.grid(row=0, column=0, sticky="ew", padx=21, pady=(19, 5))
        self.progress = ctk.CTkProgressBar(run_panel, progress_color=ACCENT, fg_color=BORDER, height=7)
        self.progress.grid(row=1, column=0, sticky="ew", padx=21, pady=(9, 6))
        self.progress.set(0)
        self.progress_label = ctk.CTkLabel(run_panel, text="Ready when files are loaded", text_color=MUTED,
                                           anchor="w", font=ctk.CTkFont(size=12))
        self.progress_label.grid(row=2, column=0, sticky="ew", padx=21)
        self.run_button = ctk.CTkButton(run_panel, text="Run check", width=160, height=43,
                                        fg_color=ACCENT, hover_color="#78E9E2", text_color=BG,
                                        font=ctk.CTkFont(size=15, weight="bold"), command=self._run)
        self.run_button.grid(row=0, column=1, rowspan=3, padx=21, pady=20)
        self._update_readiness()
        return page

    def _file_card(self, parent: ctk.CTkFrame, key: str, title: str, subtitle: str,
                   row: int, col: int, choose) -> None:
        card = self._panel(parent)
        card.grid(row=row, column=col, sticky="nsew", padx=(0, 8) if col == 0 else (8, 0), pady=(0, 16))
        card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=17, weight="bold"),
                     text_color=TEXT).grid(row=0, column=0, sticky="w", padx=20, pady=(17, 3))
        ctk.CTkLabel(card, text=subtitle, text_color=MUTED,
                     font=ctk.CTkFont(size=12)).grid(row=1, column=0, sticky="w", padx=20)
        name = ctk.CTkLabel(card, text="No file selected", text_color=MUTED, anchor="w",
                            font=ctk.CTkFont(size=14, weight="bold"))
        name.grid(row=2, column=0, sticky="ew", padx=20, pady=(17, 3))
        meta = ctk.CTkLabel(card, text="", text_color=MUTED, anchor="w",
                            font=ctk.CTkFont(size=12))
        meta.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 13))
        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="w", padx=20, pady=(0, 18))
        choose_button = ctk.CTkButton(actions, text="Choose file" if key != "output" else "Save as…", width=104,
                                      height=32, fg_color=RAISED, hover_color=BORDER, text_color=TEXT,
                                      command=choose)
        choose_button.pack(side="left", padx=(0, 7))
        ctk.CTkButton(actions, text="Preview" if key != "output" else "Open folder", width=96,
                      height=32, fg_color="transparent", border_width=1, border_color=BORDER,
                      hover_color=RAISED, text_color=TEXT,
                      command=lambda k=key: self._preview_or_open(k)).pack(side="left")
        if key == "custom":
            remove_button = ctk.CTkButton(actions, text="Remove", width=75, height=32,
                                          fg_color="transparent", hover_color=RAISED,
                                          text_color=MUTED, command=self._remove_custom)
            remove_button.pack(side="left", padx=(7, 0))
        self.file_widgets[key] = {"name": name, "meta": meta, "choose": choose_button}
        if key == "custom":
            self.file_widgets[key]["remove"] = remove_button

    def _findings_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(3, weight=1)
        self._heading(page, "Findings", "Inspect each result and its matching evidence before sharing the workbook.", 0)
        metric_row = ctk.CTkFrame(page, fg_color="transparent")
        metric_row.grid(row=1, column=0, sticky="ew", pady=(8, 16))
        metric_row.grid_columnconfigure((0, 1, 2, 3), weight=1)
        self.metric_labels: dict[str, ctk.CTkLabel] = {}
        for idx, (key, title, color) in enumerate((
            ("found", "Found", FOUND), ("signal", "Signal missing", MISSING),
            ("trigger", "Trigger absent", ABSENT), ("null", "Null / empty values", MUTED),
        )):
            card = self._panel(metric_row)
            card.grid(row=0, column=idx, sticky="ew", padx=(0, 8) if idx < 3 else 0)
            ctk.CTkLabel(card, text=title, text_color=MUTED, font=ctk.CTkFont(size=12)).pack(
                anchor="w", padx=17, pady=(14, 3))
            value = ctk.CTkLabel(card, text="—", text_color=color,
                                 font=ctk.CTkFont(size=26, weight="bold"))
            value.pack(anchor="w", padx=17, pady=(0, 2 if idx == 0 else 15))
            self.metric_labels[key] = value
            if idx == 0:
                self.found_rate = ctk.CTkLabel(card, text="", text_color=MUTED,
                                               font=ctk.CTkFont(size=11))
                self.found_rate.pack(anchor="w", padx=17, pady=(0, 7))

        toolbar = ctk.CTkFrame(page, fg_color="transparent")
        toolbar.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        toolbar.grid_columnconfigure(2, weight=1)
        self.summary_tab = self._tab_button(toolbar, "Summary", 0)
        self.custom_tab = self._tab_button(toolbar, "Applicability", 1)
        self.custom_tab.configure(state="disabled")
        self.search_entry = ctk.CTkEntry(toolbar, placeholder_text="Search signal or trigger…",
                                         fg_color=PANEL, border_color=BORDER, text_color=TEXT, width=250)
        self.search_entry.grid(row=0, column=2, sticky="e", padx=(8, 10))
        self.search_entry.bind("<KeyRelease>", lambda _event: self._populate_results())
        self.status_menu = ctk.CTkOptionMenu(toolbar, values=["All", "Found", "Signal missing", "Trigger absent"],
                                             fg_color=RAISED, button_color=BORDER, text_color=TEXT,
                                             command=self._set_filter, width=145)
        self.status_menu.grid(row=0, column=3, sticky="e")

        body = ctk.CTkFrame(page, fg_color="transparent")
        body.grid(row=3, column=0, sticky="nsew", pady=(0, 18))
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(0, weight=1)
        table_panel = self._panel(body)
        table_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 9))
        table_panel.grid_columnconfigure(0, weight=1)
        table_panel.grid_rowconfigure(1, weight=1)
        self.table_caption = ctk.CTkLabel(table_panel, text="Run an analysis to see findings.",
                                           text_color=MUTED, anchor="w", font=ctk.CTkFont(size=13))
        self.table_caption.grid(row=0, column=0, sticky="ew", padx=15, pady=(13, 8))
        table_frame = ctk.CTkFrame(table_panel, fg_color="transparent")
        table_frame.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        table_frame.grid_rowconfigure(0, weight=1)
        table_frame.grid_columnconfigure(0, weight=1)
        self._tree_style()
        self.tree = ttk.Treeview(table_frame, show="headings", selectmode="browse", style="Results.Treeview")
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", self._selected_result)
        scroll_y = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        scroll_y.grid(row=0, column=1, sticky="ns")
        scroll_x = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        scroll_x.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        self.detail = self._panel(body)
        self.detail.grid(row=0, column=1, sticky="nsew", padx=(9, 0))
        self.detail.grid_columnconfigure(0, weight=1)
        self.detail.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(self.detail, text="Evidence", text_color=TEXT,
                     font=ctk.CTkFont(size=17, weight="bold")).grid(row=0, column=0, sticky="w", padx=17, pady=(15, 8))
        self.detail_text = ctk.CTkTextbox(self.detail, fg_color=PANEL, text_color=TEXT, wrap="word",
                                          border_width=0, font=ctk.CTkFont(size=13))
        self.detail_text.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 14))
        self._set_detail("Select a row to inspect its trigger, values, and match evidence.")

        footer = ctk.CTkFrame(page, fg_color="transparent")
        footer.grid(row=4, column=0, sticky="ew", pady=(0, 17))
        footer.grid_columnconfigure(0, weight=1)
        self.export_label = ctk.CTkLabel(footer, text="No workbook yet", text_color=MUTED,
                                         anchor="w", font=ctk.CTkFont(size=12))
        self.export_label.grid(row=0, column=0, sticky="ew")
        self.open_workbook_button = ctk.CTkButton(
            footer, text="Open workbook", width=140, fg_color=ACCENT,
            hover_color="#78E9E2", text_color=BG, state="disabled",
            command=lambda: self._open_path(self.completed_output_path),
        )
        self.open_workbook_button.grid(row=0, column=1)
        return page

    def _activity_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self._heading(page, "Run activity", "Local execution events for this session.", 0)
        panel = self._panel(page)
        panel.grid(row=1, column=0, sticky="nsew", pady=(12, 23))
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(0, weight=1)
        self.activity_text = ctk.CTkTextbox(panel, fg_color=PANEL, text_color=TEXT,
                                             font=ctk.CTkFont(family="Menlo", size=12), wrap="word")
        self.activity_text.grid(row=0, column=0, sticky="nsew", padx=15, pady=15)
        self.activity_text.configure(state="disabled")
        return page

    def _panel(self, parent):
        return ctk.CTkFrame(parent, fg_color=PANEL, border_width=1, border_color=BORDER, corner_radius=13)

    def _heading(self, parent, title: str, description: str, row: int) -> None:
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.grid(row=row, column=0, sticky="ew", pady=(3, 9))
        ctk.CTkLabel(box, text=title, text_color=TEXT,
                     font=ctk.CTkFont(size=27, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(box, text=description, text_color=MUTED,
                     font=ctk.CTkFont(size=14)).pack(anchor="w", pady=(3, 0))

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
                        foreground=TEXT, rowheight=34, borderwidth=0, font=("Helvetica", 12))
        style.configure("Results.Treeview.Heading", background=RAISED, foreground=TEXT,
                        relief="flat", font=("Helvetica", 11, "bold"))
        style.map("Results.Treeview", background=[("selected", BORDER)], foreground=[("selected", TEXT)])
        style.map("Results.Treeview.Heading", background=[("active", BORDER)])

    def show_page(self, name: str) -> None:
        for page in self.pages.values():
            page.grid_forget()
        self.pages[name].grid(row=1, column=0, sticky="nsew", padx=28)
        self.active_view = name
        self.page_title.configure(text=name)
        for label, button in self.nav.items():
            button.configure(fg_color=RAISED if label == name else "transparent",
                             text_color=ACCENT if label == name else MUTED)

    def _choose_reference(self) -> None:
        if self.busy:
            return
        path = filedialog.askopenfilename(title="Choose CCS reference", filetypes=self._table_types())
        if not path:
            return
        try:
            self.reference = load_reference_file(path)
            self.paths["reference"] = path
            self._invalidate_results()
            if not self.paths["output"]:
                self.paths["output"] = str(self._suggest_output_path(Path(path)))
                self._set_file("output", "Save beside reference")
            eligible = self.reference.fillna("")
            eligible_count = int(((eligible["Report event"].astype(str).str.strip() != "") &
                                  (eligible["Signal long name"].astype(str).str.strip() != "")).sum())
            source = "Upload condition" if "Reference trigger source" in self.reference.columns else "Report event"
            self._set_file("reference", f"{len(self.reference):,} rows · {eligible_count:,} eligible · {source}")
            self._log(f"Loaded reference: {Path(path).name} ({eligible_count} eligible rows)")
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
            self._invalidate_results()
            usable = int((self.logs["triggerOrContext"].fillna("").astype(str).str.strip() != "").sum())
            trigger_source = self.logs.get("Log trigger source")
            if trigger_source is not None:
                column_count = int((trigger_source == "column").sum())
                message_count = int((trigger_source == "message").sum())
                if column_count and message_count:
                    source = f"{column_count:,} column + {message_count:,} JSON"
                elif message_count:
                    source = f"{message_count:,} JSON extracted"
                elif column_count:
                    source = "Trigger column"
                else:
                    source = "No usable triggers"
            else:
                source = "Trigger source unavailable"
            self._set_file("logs", f"{len(self.logs):,} rows · {usable:,} with trigger · {source}")
            self._log(f"Loaded logs: {Path(path).name} ({usable} rows with trigger)")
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
            self._invalidate_results()
            self._set_file("custom", f"{len(self.custom):,} applicability rows")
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
        self.file_widgets["custom"]["name"].configure(text="No file selected", text_color=MUTED)
        self.file_widgets["custom"]["meta"].configure(text="", text_color=MUTED)
        self._invalidate_results()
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
        for widgets in self.file_widgets.values():
            widgets["name"].configure(text="No file selected", text_color=MUTED)
            widgets["meta"].configure(text="", text_color=MUTED)
        self._invalidate_results()
        self.progress.set(0)
        self.progress_label.configure(text="Ready when files are loaded", text_color=MUTED)
        self.top_status.configure(text="No analysis running", text_color=MUTED)
        self._update_readiness()
        self.show_page("Analysis")
        self._log("Started a new check.")

    def _invalidate_results(self) -> None:
        self.summary = None
        self.debug = None
        self.applicability = None
        self.completed_output_path = ""
        self.result_view = "Summary"
        self.custom_tab.configure(state="disabled", fg_color="transparent")
        self.summary_tab.configure(fg_color=RAISED)
        self.status_menu.configure(state="normal")
        self.export_label.configure(text="Run the check to create a new workbook")
        self.open_workbook_button.configure(state="disabled")
        for label in self.metric_labels.values():
            label.configure(text="—")
        self.found_rate.configure(text="")
        self._populate_results()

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

    def _file_error(self, key: str, exc: Exception) -> None:
        if key == "reference":
            self.reference = None
        elif key == "logs":
            self.logs = None
        elif key == "custom":
            self.custom = None
        self.paths[key] = ""
        self._invalidate_results()
        self.file_widgets[key]["name"].configure(text="No file selected", text_color=MUTED)
        self.file_widgets[key]["meta"].configure(text=f"Could not load: {exc}", text_color=ABSENT)
        self._log(f"{key.capitalize()} load failed: {exc}")

    def _update_readiness(self) -> None:
        missing = [name for key, name in (("reference", "CCS reference"), ("logs", "vehicle logs"),
                                          ("output", "Excel report path")) if not self.paths[key]]
        ready = self.reference is not None and self.logs is not None and bool(self.paths["output"])
        self.run_button.configure(state="normal" if ready and not self.busy else "disabled")
        for widgets in self.file_widgets.values():
            widgets["choose"].configure(state="disabled" if self.busy else "normal")
        self.file_widgets["custom"]["remove"].configure(state="disabled" if self.busy else "normal")
        self.new_check_button.configure(state="disabled" if self.busy else "normal")
        if self.busy:
            self.readiness.configure(text="Analysis running…", text_color=ACCENT)
        elif ready:
            self.readiness.configure(text="Inputs ready. Run the check to inspect findings.", text_color=FOUND)
        else:
            self.readiness.configure(text="Add " + ", ".join(missing) + " to begin.", text_color=MUTED)

    def _preview_or_open(self, key: str) -> None:
        if key == "output":
            if self.paths[key]:
                self._open_path(str(Path(self.paths[key]).parent))
            return
        df = {"reference": self.reference, "logs": self.logs, "custom": self.custom}[key]
        if df is None:
            messagebox.showinfo("No file", "Choose a file first.")
            return
        window = ctk.CTkToplevel(self)
        window.title(f"Preview — {Path(self.paths[key]).name}")
        window.geometry("930x480")
        box = ctk.CTkTextbox(window, fg_color=BG, text_color=TEXT,
                              font=ctk.CTkFont(family="Menlo", size=12), wrap="none")
        box.pack(fill="both", expand=True, padx=15, pady=15)
        box.insert("1.0", f"{len(df):,} rows · {len(df.columns)} columns\n\n" + df.head(12).to_string(index=False))
        box.configure(state="disabled")

    def _run(self) -> None:
        if self.busy:
            return
        if self.reference is None or self.logs is None:
            messagebox.showwarning("Missing files", "Load both the CCS reference and vehicle logs first.")
            return
        if not self.paths["output"]:
            messagebox.showwarning("Missing output", "Choose where to save the Excel report.")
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
                    self.progress_label.configure(text=line)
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
                    self.progress_label.configure(text=f"Completed · {len(self.summary):,} eligible signals")
                    self.top_status.configure(text="Check complete", text_color=FOUND)
                    self.export_label.configure(text=f"Saved: {output}")
                    self.open_workbook_button.configure(state="normal")
                    self.custom_tab.configure(state="normal" if self.applicability is not None else "disabled")
                    self._update_readiness()
                    self._update_metrics()
                    self._populate_results()
                    self._log(f"Analysis complete. Workbook: {output}")
                    self.show_page("Findings")
                elif kind == "error":
                    self.busy = False
                    self.top_status.configure(text="Check failed", text_color=ABSENT)
                    self.progress_label.configure(text=str(payload), text_color=ABSENT)
                    self._update_readiness()
                    self._log(f"Analysis failed: {payload}")
                    messagebox.showerror("Analysis failed", str(payload))
        except queue.Empty:
            pass
        self.after(100, self._process_events)

    def _update_metrics(self) -> None:
        if self.summary is None:
            return
        status = self.summary["Status"] if "Status" in self.summary.columns else pd.Series(dtype=str)
        counts = {
            "found": int((status == "FOUND").sum()),
            "signal": int((status == "SIGNAL NOT FOUND").sum()),
            "trigger": int((status == "TRIGGER NOT FOUND").sum()),
            "null": int(pd.to_numeric(self.summary.get("Null/Empty Occurrences", pd.Series(dtype=float)),
                                      errors="coerce").fillna(0).sum()),
        }
        for key, value in counts.items():
            self.metric_labels[key].configure(text=str(value))
        total = len(self.summary)
        rate = counts["found"] / total * 100 if total else 0
        self.found_rate.configure(text=f"{counts['found']} / {total} eligible · {rate:.1f}%")

    def _set_result_view(self, name: str) -> None:
        self.result_view = name
        self.summary_tab.configure(fg_color=RAISED if name == "Summary" else "transparent")
        self.custom_tab.configure(fg_color=RAISED if name == "Applicability" else "transparent")
        if name == "Applicability":
            self.status_menu.configure(state="disabled")
        else:
            self.status_menu.configure(state="normal")
        self._populate_results()

    def _set_filter(self, value: str) -> None:
        self.result_filter = value
        self._populate_results()

    def _populate_results(self) -> None:
        frame = self.summary if self.result_view == "Summary" else self.applicability
        self.tree.delete(*self.tree.get_children())
        self._set_detail("Select a row to inspect its trigger, values, and match evidence.")
        if frame is None:
            self.table_caption.configure(text="Run an analysis to see findings.")
            return
        if self.result_view == "Summary":
            columns = ["Status", "Signal long name", "Signal short name", "Trigger", "Trigger Occurrences",
                       "Signal Occurrences", "Null/Empty Occurrences", "Values Seen"]
        else:
            columns = ["Status", "Custom Signal short name", "Custom Trigger", "Signal long name",
                       "Summary Status", "Custom Source File"]
        self.tree.configure(columns=columns)
        for name in columns:
            self.tree.heading(name, text=name, command=lambda col=name: self._sort_results(col))
            width = 210 if name in {"Status", "Signal long name", "Values Seen"} else 145
            self.tree.column(name, width=width, minwidth=90, anchor="w", stretch=name in {"Signal long name", "Values Seen"})
        search = self.search_entry.get().strip().casefold()
        matched = []
        for index, row in frame.iterrows():
            if self.result_view == "Summary":
                status = str(row.get("Status", ""))
                if self.result_filter != "All" and status != {
                    "Found": "FOUND", "Signal missing": "SIGNAL NOT FOUND",
                    "Trigger absent": "TRIGGER NOT FOUND"}[self.result_filter]:
                    continue
            if search and search not in " ".join(str(row.get(col, "")) for col in columns).casefold():
                continue
            matched.append((index, row))
        if self.sort_column in columns:
            matched.sort(key=lambda item: str(item[1].get(self.sort_column, "")).casefold(),
                         reverse=self.sort_reverse)
        for index, row in matched:
            values = [str(row.get(col, ""))[:130] for col in columns]
            self.tree.insert("", "end", iid=str(index), values=values)
        self.table_caption.configure(text=f"{len(matched):,} of {len(frame):,} rows · {self.result_view}")

    def _sort_results(self, column: str) -> None:
        self.sort_reverse = not self.sort_reverse if self.sort_column == column else False
        self.sort_column = column
        self._populate_results()

    def _selected_result(self, _event=None) -> None:
        chosen = self.tree.selection()
        frame = self.summary if self.result_view == "Summary" else self.applicability
        if not chosen or frame is None:
            return
        row = frame.loc[int(chosen[0])]
        if self.result_view == "Summary":
            fields = ["Reference Row", "Status", "Signal long name", "Signal short name", "Signal name", "Trigger",
                      "Trigger Occurrences", "Signal Occurrences", "Null/Empty Occurrences",
                      "Matched Key(s)", "Match Strategy", "Values Seen"]
            lines = [f"{name}\n{row.get(name, '—')}\n" for name in fields]
            if self.debug is not None and not self.debug.empty:
                if "Reference Row" in self.debug.columns and "Reference Row" in row.index:
                    evidence = self.debug[self.debug["Reference Row"] == row["Reference Row"]]
                else:
                    evidence = self.debug
                    for key in ("Signal long name", "Signal short name", "Signal name", "Trigger"):
                        if key in evidence.columns:
                            evidence = evidence[evidence[key] == row.get(key, "")]
                lines.append(f"Debug evidence\n{len(evidence)} trigger occurrence rows")
                for _, item in evidence.head(20).iterrows():
                    lines.append(f"#{item.get('Occurrence Index')} · matched {item.get('Matched Signal')} · "
                                 f"key {item.get('Matched Key')} · value {item.get('Extracted Value')}\n"
                                 f"Raw message: {item.get('Raw Message')}")
                if len(evidence) > 20:
                    lines.append("Additional rows are available in the exported Debug sheet.")
        else:
            fields = ["Reference Row", "Status", "Custom Signal short name", "Custom Trigger", "Custom Setting",
                      "Signal long name", "Summary Trigger", "Summary Status", "Custom Source File"]
            lines = [f"{name}\n{row.get(name, '—')}\n" for name in fields]
            lines.append("Matching rule\nCustom short name matches CCS. A matching custom trigger selects the "
                         "closest summary row when available; a different trigger does not reject applicability.")
        self._set_detail("\n".join(lines))

    def _set_detail(self, value: str) -> None:
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", value)
        self.detail_text.configure(state="disabled")

    def _log(self, value: str) -> None:
        entry = f"{datetime.now():%H:%M:%S}  {value}"
        self.activity.append(entry)
        self.activity_text.configure(state="normal")
        self.activity_text.insert("end", entry + "\n")
        self.activity_text.see("end")
        self.activity_text.configure(state="disabled")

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
