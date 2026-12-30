"""Neon Observatory desktop workbench for macOS and Windows.

The analysis rules remain in signal_checker_core.py and the stamp logic in stamps.py.
This module owns only the UI ("Inspection stamps" design).
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import warnings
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
import stamps

APP_VERSION = "2.3.0"

from themes import MONO_FONTS, SKINS, UI_FONTS, get_theme, load_settings, pick_family, save_skin

# Resolve once, before any widgets are constructed.
ACTIVE_THEME = get_theme(load_settings()["skin"])
T = ACTIVE_THEME
BG, PANEL, INK, MUTED, LINE = T.BG, T.PANEL, T.INK, T.MUTED, T.LINE
ROW_LINE, SELECT, HOVER, FOCUS = T.ROW_LINE, T.SELECT, T.HOVER, T.FOCUS
FOUND, MISSING, TRIGGER, NULL = T.FOUND, T.MISSING, T.TRIGGER, T.NULL
INK_HOVER = "#2C3448"
SIZE_SMALL, SIZE_BODY, SIZE_LABEL = T.SIZE_SMALL, T.SIZE_BODY, T.SIZE_LABEL
SIZE_TITLE, SIZE_PAGE, SIZE_METRIC = T.SIZE_TITLE, T.SIZE_PAGE, T.SIZE_METRIC

ASSETS = Path(__file__).resolve().parent / "assets" / "ui"

# Platform defaults until the Tk root exists and installed families can be checked.
if sys.platform == "darwin":
    UI_FAMILY, MONO_FAMILY = "Helvetica Neue", "Menlo"
elif os.name == "nt":
    UI_FAMILY, MONO_FAMILY = "Segoe UI", "Consolas"
else:
    UI_FAMILY, MONO_FAMILY = "DejaVu Sans", "DejaVu Sans Mono"

SUMMARY_COLUMNS = [
    # column, heading, width, kind, stretch
    ("Signal long name", "Signal long name", 210, "text", True),
    ("Signal short name", "Short", 96, "mono", False),
    ("Trigger", "Trigger", 120, "mono", False),
    ("Trigger Occurrences", "Trigger occ.", 116, "num", False),
    ("Signal Occurrences", "Signal occ.", 112, "num", False),
    ("Status", "Status", 136, "stamp", False),
]
APPLICABILITY_COLUMNS = [
    ("Custom Signal short name", "Custom short name", 140, "mono", False),
    ("Custom Trigger", "Custom trigger", 130, "mono", False),
    ("Signal long name", "Signal long name", 190, "text", True),
    ("Custom Source File", "Source file", 130, "mono", False),
    ("Status", "Status", 136, "stamp", False),
]
NUMERIC_COLUMNS = {"Trigger Occurrences", "Signal Occurrences", "Null/Empty Occurrences", "Reference Row"}
NAV_PAGES = ("Analysis", "Findings", "Applicability", "Activity")
NAV_ICONS = {"Analysis": "file-input", "Findings": "list-checks", "Applicability": "car",
             "Activity": "activity", "Settings": "settings"}

PAGE_DESCRIPTIONS = {
    "Analysis": "Load a CCS reference and vehicle logs, then check the signals.",
    "Findings": "",
    "Applicability": "",
    "Activity": "Local execution events for this session.",
    "Settings": "Personal preferences for this device.",
}

ctk.set_appearance_mode(ACTIVE_THEME.mode)
# Plain PhotoImages are used on purpose: Pillow is not a runtime dependency.
warnings.filterwarnings("ignore", message=".*is not CTkImage.*")


def plural(count: int, word: str, suffix: str = "s") -> str:
    return f"{count:,} {word}{'' if count == 1 else suffix}"


def font(size: int = SIZE_BODY, bold: bool = False, mono: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(family=MONO_FAMILY if mono else UI_FAMILY, size=size, weight="bold" if bold else "normal")


class Assets:
    """PNG stamps and icons from assets/ui; missing files degrade to text."""

    def __init__(self, root: tk.Misc) -> None:
        self.root = root
        self.cache: dict[str, tk.PhotoImage | None] = {}
        try:
            self.double = ctk.ScalingTracker.get_window_scaling(root) >= 1.5
        except Exception:
            self.double = False

    def get(self, name: str) -> tk.PhotoImage | None:
        if name not in self.cache:
            image = None
            for candidate in ((f"{name}@2x.png", f"{name}.png") if self.double else (f"{name}.png",)):
                path = ASSETS / candidate
                if path.exists():
                    try:
                        image = tk.PhotoImage(master=self.root, file=str(path))
                        break
                    except tk.TclError:
                        image = None
            self.cache[name] = image
        return self.cache[name]

    def stamp(self, key: str, size: str = "sm") -> tk.PhotoImage | None:
        return self.get(f"stamp-{key}-{size}")

    def icon(self, name: str, colour: str) -> tk.PhotoImage | None:
        return self.get(f"icon-{name}-{colour}")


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
        tk.Label(self.tip, text=text, bg=INK, fg=T.ON_INK, padx=8, pady=4, justify="left",
                 wraplength=560, font=(UI_FAMILY, -12)).pack()

    def _hide(self, _event=None) -> None:
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


def _rounded(canvas: tk.Canvas, x1, y1, x2, y2, r, **kwargs) -> int:
    points = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
              x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(points, smooth=True, **kwargs)


class NavItem(tk.Canvas):
    """Sidebar destination: icon + label, white pill when active, keyboard focusable."""

    def __init__(self, parent, app: "Observatory", name: str, label: str, command, height: int = 38) -> None:
        super().__init__(parent, height=height, bg=INK, highlightthickness=0, bd=0, takefocus=1,
                         cursor="hand2")
        self.app, self.name, self.label, self.command = app, name, label, command
        self.active = self.disabled = self.hover = self.focused = False
        self.badge = ""
        for sequence, handler in (("<Configure>", self.draw), ("<Button-1>", self._click),
                                  ("<Return>", self._click), ("<space>", self._click),
                                  ("<Enter>", lambda e: self._set("hover", True)),
                                  ("<Leave>", lambda e: self._set("hover", False)),
                                  ("<FocusIn>", lambda e: self._set("focused", True)),
                                  ("<FocusOut>", lambda e: self._set("focused", False))):
            self.bind(sequence, handler)

    def _set(self, attr: str, value: bool) -> None:
        setattr(self, attr, value)
        self.draw()

    def _click(self, _event=None):
        if not self.disabled:
            self.command()
        return "break"

    def configure_state(self, active: bool | None = None, disabled: bool | None = None,
                        badge: str | None = None) -> None:
        if active is not None:
            self.active = active
        if disabled is not None:
            self.disabled = disabled
            self.configure(cursor="arrow" if disabled else "hand2", takefocus=0 if disabled else 1)
        if badge is not None:
            self.badge = badge
        self.draw()

    def draw(self, _event=None) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1:
            return
        if self.active:
            _rounded(self, 1, 1, w - 1, h - 1, 8, fill=PANEL, outline=PANEL)
            colour, icon_key = INK, "ink"
        elif self.disabled:
            colour, icon_key = T.SIDEBAR_MUTED, "sidebar_muted"
        else:
            colour, icon_key = T.SIDEBAR_TEXT, "sidebar_text"
            if self.hover:
                _rounded(self, 1, 1, w - 1, h - 1, 8, fill="#283048", outline="#283048")
        if self.focused:
            _rounded(self, 1, 1, w - 1, h - 1, 8, fill="", outline=T.LOG_HIGHLIGHT, width=2)
        icon = self.app.assets.icon(NAV_ICONS.get(self.name, "activity"), icon_key)
        x = 12
        if icon is not None:
            self.create_image(x, h / 2, image=icon, anchor="w")
            x += icon.width() + 10
        self.create_text(x, h / 2, text=self.label, anchor="w", fill=colour, font=self.app.f_nav)
        if self.badge:
            self.create_text(w - 12, h / 2, text=self.badge, anchor="e", fill=colour, font=self.app.f_nav_badge)


class SegmentedFilter(tk.Canvas):
    """All / Found / Missing / Trigger / Null. Arrow keys move the selection."""

    def __init__(self, parent, app: "Observatory", options: list[str], command) -> None:
        super().__init__(parent, height=34, bg=PANEL, highlightthickness=0, bd=0, takefocus=1)
        self.app, self.options, self.command = app, options, command
        self.value = options[0]
        self.labels = {option: option for option in options}
        self.focused = False
        self.enabled = True
        self.hit: list[tuple[float, float, str]] = []
        self.bind("<Configure>", self.draw)
        self.bind("<Button-1>", self._click)
        self.bind("<Left>", lambda e: self._step(-1))
        self.bind("<Right>", lambda e: self._step(1))
        self.bind("<FocusIn>", lambda e: self._focus(True))
        self.bind("<FocusOut>", lambda e: self._focus(False))

    def _focus(self, value: bool) -> None:
        self.focused = value
        self.draw()

    def set(self, value: str, notify: bool = False) -> None:
        if value in self.options:
            self.value = value
            self.draw()
            if notify:
                self.command(value)

    def get(self) -> str:
        return self.value

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(takefocus=1 if enabled else 0)
        self.draw()

    def set_label(self, option: str, text: str) -> None:
        self.labels[option] = text
        self.draw()

    def _step(self, delta: int) -> str:
        if self.enabled:
            index = (self.options.index(self.value) + delta) % len(self.options)
            self.set(self.options[index], notify=True)
        return "break"

    def _click(self, event) -> None:
        if not self.enabled:
            return
        self.focus_set()
        for x1, x2, option in self.hit:
            if x1 <= event.x <= x2:
                self.set(option, notify=True)

    def natural_width(self) -> int:
        return int(sum(self.app.f_seg.measure(self.labels[o]) + 22 for o in self.options)) + 2

    def draw(self, _event=None) -> None:
        self.delete("all")
        f = self.app.f_seg
        widths = [f.measure(self.labels[o]) + 22 for o in self.options]
        total = sum(widths)
        self.configure(width=total + 2)
        h = int(self.cget("height"))
        x = 1
        self.hit = []
        _rounded(self, 1, 1, total + 1, h - 1, 8, fill=PANEL, outline=FOCUS if self.focused else LINE,
                 width=2 if self.focused else 1)
        for option, width in zip(self.options, widths):
            selected = option == self.value
            if selected:
                if option == self.options[0]:
                    _rounded(self, x + 1, 2, x + width, h - 2, 7, fill=INK, outline=INK)
                    self.create_rectangle(x + 8, 2, x + width, h - 2, fill=INK, outline=INK)
                elif option == self.options[-1]:
                    _rounded(self, x, 2, x + width - 1, h - 2, 7, fill=INK, outline=INK)
                    self.create_rectangle(x, 2, x + width - 8, h - 2, fill=INK, outline=INK)
                else:
                    self.create_rectangle(x, 2, x + width, h - 2, fill=INK, outline=INK)
            colour = T.ON_INK if selected else (INK if self.enabled else MUTED)
            self.create_text(x + width / 2, h / 2, text=self.labels[option], fill=colour, font=f)
            if option != self.options[-1]:
                self.create_line(x + width, 1, x + width, h - 1, fill=LINE)
            self.hit.append((x, x + width, option))
            x += width


class StampTable(tk.Frame):
    """Virtualised results table drawn on a Canvas so each status can be a stamp image."""

    def __init__(self, parent, app: "Observatory", on_select, on_sort) -> None:
        super().__init__(parent, bg=PANEL, highlightthickness=0, bd=0)
        self.app, self.on_select, self.on_sort = app, on_select, on_sort
        self.columns: list[tuple] = []
        self.rows: list[tuple[str, list[str], str]] = []
        self.index_of: dict[str, int] = {}
        self.selected: str | None = None
        self.hover_row = -1
        self.sort_column = ""
        self.sort_reverse = False
        self.empty_text = ""
        self.widths: list[int] = []
        self._fit_cache: dict[tuple, str] = {}
        self.pad = 14
        self.row_h = max(app.f_table.metrics("linespace") + 22, 44)
        self.head_h = app.f_head.metrics("linespace") + 20
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.header = tk.Canvas(self, height=self.head_h, bg=PANEL, highlightthickness=0, bd=0)
        self.header.grid(row=0, column=0, sticky="ew")
        self.body = tk.Canvas(self, bg=PANEL, bd=0, takefocus=1, highlightthickness=2,
                              highlightbackground=PANEL, highlightcolor=FOCUS,
                              yscrollincrement=self.row_h, xscrollincrement=20)
        self.body.grid(row=1, column=0, sticky="nsew")
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self._yview, style="Stamp.Vertical.TScrollbar")
        self.vbar.grid(row=0, column=1, rowspan=2, sticky="ns")
        self.hbar = ttk.Scrollbar(self, orient="horizontal", command=self._xview,
                                  style="Stamp.Horizontal.TScrollbar")
        self.hbar.grid(row=2, column=0, sticky="ew")
        self.body.configure(yscrollcommand=self._yscrolled, xscrollcommand=self._xscrolled)
        self.header.configure(xscrollcommand=lambda *a: None)
        self.body.bind("<Configure>", lambda e: self.refresh())
        self.body.bind("<Button-1>", self._click)
        self.body.bind("<Motion>", self._motion)
        self.body.bind("<Leave>", lambda e: self._set_hover(-1))
        self.header.bind("<Button-1>", self._header_click)
        for key, delta in (("<Up>", -1), ("<Down>", 1), ("<Prior>", -10), ("<Next>", 10)):
            self.body.bind(key, lambda e, d=delta: self._move(d))
        self.body.bind("<Home>", lambda e: self._move_to(0))
        self.body.bind("<End>", lambda e: self._move_to(len(self.rows) - 1))
        for widget in (self.body, self.header):
            widget.bind("<Enter>", self._bind_wheel)
            widget.bind("<Leave>", self._unbind_wheel, add="+")

    # -- public API
    def set_columns(self, columns: list[tuple], sort_column: str, sort_reverse: bool) -> None:
        self.columns, self.sort_column, self.sort_reverse = columns, sort_column, sort_reverse

    def set_rows(self, rows: list[tuple[str, list[str], str]], empty_text: str = "") -> None:
        self.rows = rows
        self.index_of = {iid: i for i, (iid, _v, _s) in enumerate(rows)}
        self.empty_text = empty_text
        if self.selected not in self.index_of:
            self.selected = None
        self.body.yview_moveto(0)
        self.refresh()

    def row_count(self) -> int:
        return len(self.rows)

    def get_children(self) -> list[str]:
        return [iid for iid, _v, _s in self.rows]

    def selection(self) -> str | None:
        return self.selected

    def select(self, iid: str | None, notify: bool = True) -> None:
        self.selected = iid if iid in self.index_of else None
        if self.selected is not None:
            self._ensure_visible(self.index_of[self.selected])
        self.draw_body()
        if notify and self.selected is not None:
            self.on_select(self.selected)

    # -- geometry
    def _layout(self) -> None:
        available = max(self.body.winfo_width() - 4, 1)
        widths = [spec[2] for spec in self.columns]
        extra = available - sum(widths)
        if extra > 0:
            stretch = [i for i, spec in enumerate(self.columns) if spec[4]] or [len(widths) - 1]
            for i in stretch:
                widths[i] += extra // len(stretch)
        self.widths = widths

    def refresh(self) -> None:
        self._layout()
        total_w = max(sum(self.widths), 1)
        self.body.configure(scrollregion=(0, 0, total_w, max(len(self.rows) * self.row_h, 1)))
        self.header.configure(scrollregion=(0, 0, total_w, self.head_h))
        self.draw_header()
        self.draw_body()

    def _fit(self, text: str, fnt: tkfont.Font, width: int) -> str:
        key = (text, str(fnt), width)
        cached = self._fit_cache.get(key)
        if cached is not None:
            return cached
        if fnt.measure(text) <= width:
            result = text
        else:
            low, high = 0, len(text)
            while low < high:
                mid = (low + high + 1) // 2
                if fnt.measure(text[:mid] + "…") <= width:
                    low = mid
                else:
                    high = mid - 1
            result = text[:low] + "…" if low else "…"
        if len(self._fit_cache) > 20000:
            self._fit_cache.clear()
        self._fit_cache[key] = result
        return result

    def draw_header(self) -> None:
        c = self.header
        c.delete("all")
        total = max(sum(self.widths), c.winfo_width())
        x = 0
        for (column, heading, _w, kind, _s), width in zip(self.columns, self.widths):
            arrow = 14 if column == self.sort_column else 0
            label = self._fit(heading, self.app.f_head, width - 2 * self.pad - arrow)
            c.create_text(x + self.pad, self.head_h / 2, text=label, anchor="w", fill=MUTED, font=self.app.f_head)
            if column == self.sort_column:
                tx = x + self.pad + self.app.f_head.measure(label) + 7
                cy = self.head_h / 2
                points = (tx, cy + 3, tx + 8, cy + 3, tx + 4, cy - 3) if not self.sort_reverse else \
                    (tx, cy - 3, tx + 8, cy - 3, tx + 4, cy + 3)
                c.create_polygon(points, fill=MUTED, outline=MUTED)
            x += width
        c.create_line(0, self.head_h - 1, total, self.head_h - 1, fill=INK, width=2)

    def draw_body(self) -> None:
        c = self.body
        c.delete("all")
        width = max(sum(self.widths), c.winfo_width())
        if not self.rows:
            if self.empty_text:
                c.create_text(max(c.winfo_width(), 200) / 2, 56, text=self.empty_text, fill=MUTED,
                              font=self.app.f_body, width=max(c.winfo_width() - 60, 160), justify="center")
            return
        top = c.canvasy(0)
        first = max(int(top // self.row_h), 0)
        last = min(int((top + c.winfo_height()) // self.row_h) + 1, len(self.rows))
        for i in range(first, last):
            iid, values, stamp_key = self.rows[i]
            y = i * self.row_h
            if iid == self.selected:
                c.create_rectangle(0, y, width, y + self.row_h, fill=SELECT, outline="")
            elif i == self.hover_row:
                c.create_rectangle(0, y, width, y + self.row_h, fill=HOVER, outline="")
            c.create_line(0, y + self.row_h - 1, width, y + self.row_h - 1, fill=ROW_LINE)
            x = 0
            for (column, _h, _w, kind, _s), col_w, value in zip(self.columns, self.widths, values):
                cy = y + self.row_h / 2
                if kind == "stamp":
                    image = self.app.assets.stamp(stamp_key, "sm")
                    if image is not None:
                        c.create_image(x + self.pad - 2, cy, image=image, anchor="w")
                    else:
                        stamp = stamps.stamp_for(stamp_key)
                        c.create_text(x + self.pad, cy, text=stamp.word, anchor="w", fill=stamp.color,
                                      font=self.app.f_head)
                else:
                    fnt = self.app.f_table_mono if kind == "mono" else self.app.f_table
                    text = self._fit(value, fnt, col_w - 2 * self.pad)
                    c.create_text(x + self.pad, cy, text=text, anchor="w", fill=INK, font=fnt)
                x += col_w

    # -- scrolling
    def _yview(self, *args) -> None:
        self.body.yview(*args)
        self.draw_body()

    def _xview(self, *args) -> None:
        self.body.xview(*args)
        self.header.xview_moveto(self.body.xview()[0])

    @staticmethod
    def _autohide(bar: ttk.Scrollbar, first, last) -> None:
        bar.set(first, last)
        if float(first) <= 0.0 and float(last) >= 1.0:
            bar.grid_remove()
        else:
            bar.grid()

    def _yscrolled(self, first, last) -> None:
        self._autohide(self.vbar, first, last)

    def _xscrolled(self, first, last) -> None:
        self._autohide(self.hbar, first, last)
        self.header.xview_moveto(first)

    def _bind_wheel(self, _event=None) -> None:
        self.bind_all("<MouseWheel>", self._wheel)
        self.bind_all("<Shift-MouseWheel>", self._wheel_x)
        self.bind_all("<Button-4>", lambda e: self._scroll(-1))
        self.bind_all("<Button-5>", lambda e: self._scroll(1))

    def _unbind_wheel(self, _event=None) -> None:
        for sequence in ("<MouseWheel>", "<Shift-MouseWheel>", "<Button-4>", "<Button-5>"):
            self.unbind_all(sequence)

    def _wheel(self, event) -> None:
        delta = event.delta if sys.platform == "darwin" else event.delta / 120
        self._scroll(-1 if delta > 0 else 1 if delta < 0 else 0)

    def _wheel_x(self, event) -> None:
        self.body.xview_scroll(-1 if event.delta > 0 else 1, "units")

    def _scroll(self, rows: int) -> None:
        if rows:
            self.body.yview_scroll(rows, "units")
            self.draw_body()

    def _ensure_visible(self, index: int) -> None:
        top = self.body.canvasy(0)
        height = self.body.winfo_height()
        y = index * self.row_h
        total = max(len(self.rows) * self.row_h, 1)
        if y < top:
            self.body.yview_moveto(y / total)
        elif y + self.row_h > top + height:
            self.body.yview_moveto(max(y + self.row_h - height, 0) / total)

    # -- interaction
    def _row_at(self, event) -> int:
        index = int(self.body.canvasy(event.y) // self.row_h)
        return index if 0 <= index < len(self.rows) else -1

    def _click(self, event) -> None:
        self.body.focus_set()
        index = self._row_at(event)
        if index >= 0:
            self.select(self.rows[index][0])

    def _motion(self, event) -> None:
        self._set_hover(self._row_at(event))

    def _set_hover(self, index: int) -> None:
        if index != self.hover_row:
            self.hover_row = index
            self.draw_body()

    def _move(self, delta: int) -> str:
        if self.rows:
            current = self.index_of.get(self.selected, -1)
            target = 0 if current < 0 else min(max(current + delta, 0), len(self.rows) - 1)
            self.select(self.rows[target][0])
        return "break"

    def _move_to(self, index: int) -> str:
        if self.rows:
            self.select(self.rows[max(index, 0)][0])
        return "break"

    def _header_click(self, event) -> None:
        x = self.header.canvasx(event.x)
        edge = 0
        for (column, *_rest), width in zip(self.columns, self.widths):
            if edge <= x < edge + width:
                self.on_sort(column)
                return
            edge += width


class Observatory(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Neon Observatory")
        self.geometry("1440x900")
        self.minsize(960, 680)
        self.configure(fg_color=BG)
        self._resolve_fonts()
        self.assets = Assets(self)

        self.reference: pd.DataFrame | None = None
        self.logs: pd.DataFrame | None = None
        self.custom: pd.DataFrame | None = None
        self.summary: pd.DataFrame | None = None
        self.debug: pd.DataFrame | None = None
        self.applicability: pd.DataFrame | None = None
        self.completed_output_path = ""
        self.completed_sheets: list[str] = []
        self.paths = {"reference": "", "logs": "", "custom": "", "output": ""}
        self.file_errors = {"reference": False, "logs": False, "custom": False, "output": False}
        self.logs_format = ""
        self.busy = False
        self.demo_data = False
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
        self.categories: dict[str, pd.Series] = {}
        self.debug_enabled = ctk.BooleanVar(value=True)

        self._ttk_styles()
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._sidebar()
        self.content = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(2, weight=1)
        self._topbar()
        self._app_menu()
        self.pages = {
            "Analysis": self._analysis_page(),
            "Findings": self._findings_page(),
            "Activity": self._activity_page(),
            "Settings": self._settings_page(),
        }
        self.pages["Applicability"] = self.pages["Findings"]
        self._update_files_summary()
        self.show_page("Analysis")
        self._update_nav()
        self._log("Ready for a new analysis.")
        self.after(100, self._process_events)

    # ------------------------------------------------------------------ fonts
    def _resolve_fonts(self) -> None:
        global UI_FAMILY, MONO_FAMILY
        families = set(tkfont.families(self))
        UI_FAMILY = pick_family(families, UI_FONTS, tkfont.nametofont("TkDefaultFont").actual("family"))
        MONO_FAMILY = pick_family(families, MONO_FONTS, tkfont.nametofont("TkFixedFont").actual("family"))
        try:
            scale = ctk.ScalingTracker.get_widget_scaling(self)
        except Exception:
            scale = 1.0
        px = lambda size: -round(size * scale)
        self.f_body = tkfont.Font(self, family=UI_FAMILY, size=px(13))
        self.f_table = tkfont.Font(self, family=UI_FAMILY, size=px(14))
        self.f_table_mono = tkfont.Font(self, family=MONO_FAMILY, size=px(12.5))
        self.f_head = tkfont.Font(self, family=UI_FAMILY, size=px(12), weight="bold")
        self.f_nav = tkfont.Font(self, family=UI_FAMILY, size=px(14))
        self.f_nav_badge = tkfont.Font(self, family=MONO_FAMILY, size=px(12))
        self.f_seg = tkfont.Font(self, family=UI_FAMILY, size=px(13), weight="bold")
        self.f_mono = tkfont.Font(self, family=MONO_FAMILY, size=px(12.5))
        self.f_log = tkfont.Font(self, family=MONO_FAMILY, size=px(12))
        self.f_json = tkfont.Font(self, family=MONO_FAMILY, size=px(11.5))
        self.f_json_hit = tkfont.Font(self, family=MONO_FAMILY, size=px(11.5), weight="bold")
        self.f_para = tkfont.Font(self, family=UI_FAMILY, size=px(13.5))
        self.f_key = tkfont.Font(self, family=UI_FAMILY, size=px(13.5))
        self.f_section = tkfont.Font(self, family=UI_FAMILY, size=px(12), weight="bold")
        self.f_small = tkfont.Font(self, family=UI_FAMILY, size=px(12))
        self.f_pad = tkfont.Font(self, family=MONO_FAMILY, size=px(5))
        self.px_scale = scale

    def _ttk_styles(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        for orient in ("Vertical", "Horizontal"):
            name = f"Stamp.{orient}.TScrollbar"
            style.configure(name, background=LINE, troughcolor=PANEL, bordercolor=PANEL,
                            lightcolor=LINE, darkcolor=LINE, arrowcolor=MUTED, gripcount=0,
                            relief="flat", borderwidth=0, arrowsize=12)
            style.map(name, background=[("active", MUTED)])

    # ------------------------------------------------------------------ chrome
    def _sidebar(self) -> None:
        side = tk.Frame(self, width=220, bg=INK, highlightthickness=0, bd=0)
        side.grid(row=0, column=0, sticky="nsew")
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(6, weight=1)
        brand = tk.Frame(side, bg=INK)
        brand.grid(row=0, column=0, sticky="ew", padx=22, pady=(20, 24))
        seal = self.assets.get("seal")
        if seal is not None:
            tk.Label(brand, image=seal, bg=INK, bd=0).pack(side="left", padx=(0, 10))
        name = tk.Frame(brand, bg=INK)
        name.pack(side="left")
        tk.Label(name, text="Neon\nObservatory", justify="left", anchor="w", bg=INK, fg=T.ON_INK,
                 font=(UI_FAMILY, -round(16 * self.px_scale), "bold")).pack(anchor="w")
        self.version_label = tk.Label(name, text=f"Version {APP_VERSION}", anchor="w", bg=INK, fg=T.SIDEBAR_TEXT,
                                      font=self.f_small)
        self.version_label.pack(anchor="w", pady=(2, 0))
        self.nav: dict[str, NavItem] = {}
        for row, label in enumerate(NAV_PAGES, start=1):
            item = NavItem(side, self, label, label, command=lambda name=label: self.show_page(name))
            item.grid(row=row, column=0, sticky="ew", padx=14, pady=1)
            self.nav[label] = item
        files = tk.Frame(side, bg=INK)
        files.grid(row=7, column=0, sticky="ew", padx=14, pady=(0, 8))
        files.grid_columnconfigure(0, weight=1)
        tk.Frame(files, bg=T.SIDEBAR_LINE, height=1).grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.files_summary = tk.Label(files, text="", justify="left", anchor="w", bg=INK, fg=T.SIDEBAR_MUTED,
                                      font=self.f_small, wraplength=184)
        self.files_summary.grid(row=1, column=0, sticky="ew", padx=8)
        self.nav["Settings"] = NavItem(side, self, "Settings", "Settings", height=34,
                                       command=lambda: self.show_page("Settings"))
        self.nav["Settings"].grid(row=8, column=0, sticky="ew", padx=14, pady=(0, 2))
        tk.Label(side, text="Local analysis", bg=INK, fg=T.SIDEBAR_MUTED, anchor="w",
                 font=self.f_small).grid(row=9, column=0, sticky="ew", padx=22, pady=(0, 16))

    def _button(self, parent, text: str, command, primary: bool = False, icon: str | None = None,
                width: int = 0, ghost: bool = False) -> ctk.CTkButton:
        image = None
        if icon:
            image = self.assets.icon(icon, "on_ink" if primary else "ink")
        button = ctk.CTkButton(
            parent, text=text, command=command, height=36, corner_radius=T.RADIUS_BUTTON,
            width=width or 0, border_width=0 if primary else 1,
            fg_color=INK if primary else PANEL, hover_color=INK_HOVER if primary else HOVER,
            border_color=LINE if ghost else INK, text_color=T.ON_INK if primary else INK,
            text_color_disabled="#C9CCD4" if primary else "#9A9EAA",
            font=font(SIZE_LABEL, bold=True), image=image, compound="left",
        )
        button.primary = primary  # type: ignore[attr-defined]
        return button

    @staticmethod
    def _set_button_state(button: ctk.CTkButton, enabled: bool) -> None:
        primary = getattr(button, "primary", False)
        if primary:
            button.configure(fg_color=INK if enabled else "#7C8190")
        button.configure(state="normal" if enabled else "disabled")

    def _topbar(self) -> None:
        bar = ctk.CTkFrame(self.content, fg_color=PANEL, height=74, corner_radius=0)
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_propagate(False)
        bar.grid_columnconfigure(2, weight=1)
        bar.grid_rowconfigure((0, 1), weight=1)
        self.page_title = ctk.CTkLabel(bar, text="Analysis", font=font(SIZE_PAGE, bold=True), text_color=INK,
                                       anchor="w")
        self.page_title.grid(row=0, column=0, rowspan=2, sticky="w", padx=(28, 14))
        self.demo_frame = ctk.CTkFrame(bar, fg_color=PANEL, border_color=LINE, border_width=1, corner_radius=4)
        self.demo_tag = ctk.CTkLabel(self.demo_frame, text="SYNTHETIC DEMO DATA", font=font(11, bold=True),
                                     text_color=MUTED, height=20)
        self.demo_tag.pack(padx=8, pady=1)
        self.page_description = ctk.CTkLabel(bar, text="", font=font(SIZE_BODY), text_color=MUTED, anchor="w")
        self.page_description.grid(row=0, column=2, rowspan=2, sticky="w")
        self.top_status = ctk.CTkLabel(bar, text="", text_color=MUTED, font=font(SIZE_BODY))
        self.top_status.grid(row=0, column=3, rowspan=2, sticky="e", padx=(12, 0))
        self.new_check_button = self._button(bar, "New check", self._new_check, icon="rotate-ccw")
        self.new_check_button.grid(row=0, column=4, rowspan=2, sticky="e", padx=(14, 0))
        self.open_workbook_button = self._button(bar, "Open workbook", self._open_workbook, primary=True,
                                                 icon="sheet")
        self.open_workbook_button.grid(row=0, column=5, rowspan=2, sticky="e", padx=(14, 28))
        self._set_button_state(self.open_workbook_button, False)
        ctk.CTkFrame(self.content, fg_color=LINE, height=1, corner_radius=0).grid(row=1, column=0, sticky="ew")

    def set_demo_data(self, demo: bool) -> None:
        """Label the screen when it shows generated example inputs rather than real logs."""
        self.demo_data = demo
        if demo:
            self.demo_frame.grid(row=0, column=1, rowspan=2, sticky="w", padx=(0, 14))
        else:
            self.demo_frame.grid_remove()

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
        for number, page in enumerate(NAV_PAGES + ("Settings",), start=1):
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

        scroll = ctk.CTkScrollableFrame(page, fg_color=BG, corner_radius=0, scrollbar_button_color=LINE,
                                        scrollbar_button_hover_color=MUTED)
        scroll.grid(row=0, column=0, sticky="nsew", pady=(20, 0))
        scroll.grid_columnconfigure(0, weight=1)
        inputs = ctk.CTkFrame(scroll, fg_color="transparent")
        inputs.grid(row=0, column=0, sticky="ew")
        inputs.grid_columnconfigure((0, 1), weight=1, uniform="file_columns")
        self._file_card(inputs, "reference", "CCS reference", "Required · CSV, TSV, or Excel",
                        0, 0, self._choose_reference)
        self._file_card(inputs, "logs", "Vehicle logs", "Required · standard or DBB format",
                        0, 1, self._choose_logs)
        self._file_card(inputs, "custom", "Vehicle applicability", "Optional · exact car XML or table",
                        1, 0, self._choose_custom)
        self._file_card(inputs, "output", "Excel report", "Summary sheet, plus optional debug evidence",
                        1, 1, self._choose_output)

        # Sticky run bar: always visible below the scrolling inputs.
        run_panel = self._panel(page)
        run_panel.grid(row=1, column=0, sticky="ew", pady=(12, 20))
        run_panel.grid_columnconfigure(0, weight=1)
        checklist = ctk.CTkFrame(run_panel, fg_color="transparent")
        checklist.grid(row=0, column=0, sticky="w", padx=20, pady=(16, 2))
        self.check_labels: dict[str, ctk.CTkLabel] = {}
        self.check_dots: dict[str, tk.Canvas] = {}
        for key, label in (("reference", "Reference"), ("logs", "Logs"), ("output", "Report path")):
            dot = tk.Canvas(checklist, width=12, height=12, bg=PANEL, highlightthickness=0, bd=0)
            dot.pack(side="left", padx=(0, 7))
            item = ctk.CTkLabel(checklist, text=label, text_color=MUTED, font=font(SIZE_BODY, bold=True))
            item.pack(side="left", padx=(0, 20))
            self.check_labels[key] = item
            self.check_dots[key] = dot
        self.readiness = ctk.CTkLabel(run_panel, text="", text_color=MUTED, anchor="w", font=font(SIZE_BODY),
                                      wraplength=680, justify="left")
        self.readiness.grid(row=1, column=0, sticky="ew", padx=20, pady=(2, 4))
        self.progress = ctk.CTkProgressBar(run_panel, progress_color=INK, fg_color=LINE, height=6)
        self.progress.grid(row=2, column=0, sticky="ew", padx=20, pady=(6, 4))
        self.progress.set(0)
        self.progress_label = ctk.CTkLabel(run_panel, text="", text_color=MUTED, anchor="w",
                                           font=font(SIZE_SMALL), wraplength=680, justify="left")
        self.progress_label.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 14))
        self.run_button = self._button(run_panel, "Run check", self._run, primary=True, icon="play", width=150)
        self.run_button.configure(height=42)
        self.run_button.grid(row=0, column=1, rowspan=4, padx=20, pady=18)
        self._update_readiness()
        return page

    def _file_card(self, parent: ctk.CTkFrame, key: str, title: str, subtitle: str,
                   row: int, col: int, choose) -> None:
        card = self._panel(parent)
        card.grid(row=row, column=col, sticky="nsew", padx=(0, 8) if col == 0 else (8, 0), pady=(0, 16))
        card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(card, text=title, font=font(SIZE_TITLE, bold=True),
                     text_color=INK).grid(row=0, column=0, sticky="w", padx=20, pady=(18, 2))
        chip_frame = ctk.CTkFrame(card, fg_color=PANEL, border_color=LINE, border_width=1, corner_radius=4)
        chip_frame.grid(row=0, column=1, sticky="e", padx=(8, 18), pady=(18, 2))
        chip = ctk.CTkLabel(chip_frame, text="", font=font(11, bold=True), text_color=MUTED, height=20)
        chip.pack(padx=8, pady=1)
        ctk.CTkLabel(card, text=subtitle, text_color=MUTED,
                     font=font(SIZE_SMALL)).grid(row=1, column=0, columnspan=2, sticky="w", padx=20)
        name = ctk.CTkLabel(card, text="No file selected", text_color=MUTED, anchor="w",
                            font=font(SIZE_BODY, mono=True))
        name.grid(row=2, column=0, columnspan=2, sticky="ew", padx=20, pady=(16, 2))
        Tooltip(name, lambda k=key: self.paths[k])
        meta = ctk.CTkLabel(card, text="", text_color=MUTED, anchor="w", font=font(SIZE_SMALL),
                            wraplength=420, justify="left")
        meta.grid(row=3, column=0, columnspan=2, sticky="ew", padx=20, pady=(0, 12))
        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.grid(row=4, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 18))
        choose_button = self._button(actions, "Choose file" if key != "output" else "Save as…", choose)
        choose_button.configure(height=32, font=font(SIZE_BODY, bold=True))
        choose_button.pack(side="left", padx=(0, 8))
        secondary = self._button(actions, "Preview" if key != "output" else "Open folder",
                                 lambda k=key: self._preview_or_open(k), ghost=True)
        secondary.configure(height=32, font=font(SIZE_BODY, bold=True))
        secondary.pack(side="left")
        widgets = {"card": card, "chip": chip, "chip_frame": chip_frame, "name": name, "meta": meta,
                   "choose": choose_button, "secondary": secondary}
        if key == "custom":
            widgets["remove"] = ctk.CTkButton(actions, text="Remove", width=75, height=32,
                                              fg_color="transparent", hover_color=HOVER,
                                              text_color=MUTED, text_color_disabled="#A9ADB7",
                                              font=font(SIZE_BODY, bold=True), command=self._remove_custom)
            widgets["remove"].pack(side="left", padx=(8, 0))
        if key == "output":
            ctk.CTkSwitch(card, text="Include debug evidence (one row per trigger occurrence)",
                          variable=self.debug_enabled, text_color=INK, progress_color=INK,
                          fg_color=LINE, button_color="#FFFFFF", button_hover_color="#FFFFFF",
                          border_width=3, border_color=INK, switch_width=40, switch_height=22,
                          font=font(SIZE_SMALL)).grid(row=5, column=0, columnspan=2, sticky="w",
                                                      padx=20, pady=(0, 18))
        self.file_widgets[key] = widgets
        self._refresh_card(key)

    def _refresh_card(self, key: str) -> None:
        widgets = self.file_widgets[key]
        loaded = bool(self.paths[key])
        optional = key == "custom"
        if self.file_errors[key]:
            border, chip_text, chip_color = MISSING, "ERROR", MISSING
        elif loaded:
            border, chip_text, chip_color = LINE, "READY", FOUND
        elif optional:
            border, chip_text, chip_color = LINE, "OPTIONAL", MUTED
        else:
            border, chip_text, chip_color = LINE, "REQUIRED", MUTED
        widgets["card"].configure(border_color=border)
        widgets["chip"].configure(text=chip_text, text_color=chip_color)
        widgets["chip_frame"].configure(border_color=chip_color if chip_color != MUTED else LINE)
        idle = not self.busy
        self._set_button_state(widgets["choose"], idle)
        self._set_button_state(widgets["secondary"], loaded and idle)
        if "remove" in widgets:
            widgets["remove"].configure(state="normal" if loaded and idle else "disabled")

    # ---------------------------------------------------------------- findings
    def _findings_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self.metric_row = ctk.CTkFrame(page, fg_color="transparent")
        self.metric_row.grid(row=0, column=0, sticky="ew", pady=(20, 0))
        self.metric_row.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="metrics")
        self.metric_labels: dict[str, ctk.CTkLabel] = {}
        self.metric_subs: dict[str, ctk.CTkLabel] = {}
        self.metric_stamps: dict[str, tk.Label] = {}
        for idx, key in enumerate(("found", "missing", "trigger", "null")):
            stamp = stamps.SUMMARY_STAMPS[key]
            card = self._panel(self.metric_row)
            card.grid(row=0, column=idx, sticky="nsew", padx=(0, 16) if idx < 3 else 0)
            card.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(card, text=stamp.title, text_color=MUTED, font=font(SIZE_BODY, bold=True),
                         anchor="w").grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(14, 0))
            value = ctk.CTkLabel(card, text="—", text_color=INK, font=font(SIZE_METRIC, bold=True), anchor="w",
                                 height=40)
            value.grid(row=1, column=0, sticky="w", padx=16)
            sub = ctk.CTkLabel(card, text="", text_color=MUTED, font=font(SIZE_SMALL), anchor="w", height=16,
                               justify="left")
            sub.grid(row=2, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 13))
            mark = tk.Label(card, bg=PANEL, bd=0, highlightthickness=0)
            mark.grid(row=1, column=1, sticky="e", padx=(4, 14))
            card.bind("<Configure>", lambda e, k=key: self._fit_metric_stamp(k, e.width))
            self.metric_labels[key] = value
            self.metric_subs[key] = sub
            self.metric_stamps[key] = mark
            self._fit_metric_stamp(key, 400)
        self._reset_metric_subs()

        work = ctk.CTkFrame(page, fg_color="transparent")
        work.grid(row=1, column=0, sticky="nsew", pady=20)
        work.grid_columnconfigure(0, weight=1, minsize=320)
        work.grid_columnconfigure(1, weight=0, minsize=300)
        work.grid_rowconfigure(0, weight=1)
        table_panel = self._panel(work)
        table_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 20))
        table_panel.grid_columnconfigure(0, weight=1)
        table_panel.grid_rowconfigure(2, weight=1)

        tools = ctk.CTkFrame(table_panel, fg_color="transparent")
        tools.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 12))
        tools.grid_columnconfigure(0, weight=1)
        search_box = ctk.CTkFrame(tools, fg_color=PANEL, border_color=LINE, border_width=1,
                                  corner_radius=T.RADIUS_BUTTON, height=34)
        search_box.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        search_box.grid_columnconfigure(1, weight=1)
        icon = self.assets.icon("search", "muted")
        if icon is not None:
            tk.Label(search_box, image=icon, bg=PANEL, bd=0).grid(row=0, column=0, padx=(10, 0))
        shortcut = "⌘F" if sys.platform == "darwin" else "Ctrl+F"
        self.search_entry = ctk.CTkEntry(search_box, placeholder_text=f"Search signal or trigger…   ({shortcut})",
                                         fg_color=PANEL, border_width=0, text_color=INK,
                                         placeholder_text_color=MUTED, font=font(SIZE_LABEL), height=30)
        self.search_entry.grid(row=0, column=1, sticky="ew", padx=(4, 6), pady=1)
        self.search_entry.bind("<KeyRelease>", self._schedule_populate)
        self.search_entry.bind("<Escape>", self._clear_search)
        self.search_entry.bind("<FocusIn>", lambda e: search_box.configure(border_color=FOCUS, border_width=2))
        self.search_entry.bind("<FocusOut>", lambda e: search_box.configure(border_color=LINE, border_width=1))
        self.status_filter = SegmentedFilter(tools, self, list(stamps.FILTERS), self._set_filter)
        self.status_filter.grid(row=0, column=1, sticky="e")
        tools.bind("<Configure>", self._fit_tools)
        ctk.CTkFrame(table_panel, fg_color=LINE, height=1, corner_radius=0).grid(row=1, column=0, sticky="ew",
                                                                               padx=1)

        self.table = StampTable(table_panel, self, self._selected_result, self._sort_results)
        self.table.grid(row=2, column=0, sticky="nsew", padx=1)

        footer = ctk.CTkFrame(table_panel, fg_color="transparent")
        footer.grid(row=4, column=0, sticky="ew", padx=14, pady=(0, 8))
        footer.grid_columnconfigure(1, weight=1)
        ctk.CTkFrame(table_panel, fg_color=LINE, height=1, corner_radius=0).grid(row=3, column=0, sticky="ew",
                                                                               padx=1, pady=(0, 8))
        self.export_icon = tk.Label(footer, bg=PANEL, bd=0)
        self.export_icon.grid(row=0, column=0, padx=(0, 8))
        self.export_label = ctk.CTkLabel(footer, text="No workbook yet", text_color=MUTED,
                                         anchor="w", font=font(SIZE_SMALL))
        self.export_label.grid(row=0, column=1, sticky="ew")
        Tooltip(self.export_label, lambda: self.completed_output_path)
        self.reveal_button = self._button(footer, "Reveal", lambda: self._open_path(
            str(Path(self.completed_output_path).parent)), icon="folder-open", ghost=True)
        self.reveal_button.configure(height=28, font=font(SIZE_SMALL, bold=True))
        self.reveal_button.grid(row=0, column=2, padx=(8, 0))
        self._set_button_state(self.reveal_button, False)

        self.detail = self._panel(work)
        self.detail.configure(width=340)
        self.detail.grid(row=0, column=1, sticky="nsew")
        self.detail.grid_propagate(False)
        self.detail.grid_columnconfigure(0, weight=1)
        self.detail.grid_rowconfigure(1, weight=1)
        work.bind("<Configure>", self._fit_detail_width)
        head = ctk.CTkFrame(self.detail, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 4))
        head.grid_columnconfigure(0, weight=1)
        self.detail_title = ctk.CTkLabel(head, text="Evidence", text_color=INK, font=font(SIZE_TITLE, bold=True),
                                         anchor="w", justify="left", wraplength=200)
        self.detail_title.grid(row=0, column=0, sticky="w")
        self.detail_stamp = tk.Label(head, bg=PANEL, bd=0)
        self.detail_stamp.grid(row=0, column=1, sticky="e", padx=(8, 0))
        body = tk.Frame(self.detail, bg=PANEL)
        body.grid(row=1, column=0, sticky="nsew", padx=(18, 12), pady=(4, 14))
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self.detail_text = tk.Text(body, bg=PANEL, fg=INK, wrap="word", bd=0, highlightthickness=0,
                                   relief="flat", padx=0, pady=0, font=self.f_para, cursor="arrow",
                                   insertwidth=0, selectbackground=SELECT, selectforeground=INK,
                                   tabs=(round(110 * self.px_scale),), takefocus=0)
        self.detail_text.grid(row=0, column=0, sticky="nsew")
        detail_scroll = ttk.Scrollbar(body, orient="vertical", command=self.detail_text.yview,
                                      style="Stamp.Vertical.TScrollbar")
        detail_scroll.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        self.detail_text.configure(yscrollcommand=lambda a, b: StampTable._autohide(detail_scroll, a, b))
        self._detail_tags()
        self._detail_placeholder()
        return page

    def _fit_tools(self, event) -> None:
        """Keep the search field usable: stack the status filter under it on narrow windows."""
        if self.result_view != "Summary":
            return
        stacked = event.width < self.status_filter.natural_width() + 280
        if stacked:
            self.status_filter.grid_configure(row=1, column=0, sticky="w", pady=(8, 0))
        else:
            self.status_filter.grid_configure(row=0, column=1, sticky="e", pady=0)

    def _fit_detail_width(self, event) -> None:
        width = 340 if event.width >= 900 else 300
        if int(self.detail.cget("width")) != width:
            self.detail.configure(width=width)
        self.detail_title.configure(wraplength=width - 150)

    def _fit_metric_stamp(self, key: str, width: int) -> None:
        size = "lg" if width >= 250 else "sm"
        self.metric_subs[key].configure(wraplength=max(width - 40, 80))
        image = self.assets.stamp(key, size)
        label = self.metric_stamps[key]
        if image is not None:
            label.configure(image=image, text="")
        else:
            stamp = stamps.SUMMARY_STAMPS[key]
            label.configure(text=stamp.word, fg=stamp.color, font=self.f_head)

    def _activity_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(0, weight=1)
        panel = self._panel(page)
        panel.grid(row=0, column=0, sticky="nsew", pady=20)
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(0, weight=1)
        self.activity_text = ctk.CTkTextbox(panel, fg_color=PANEL, text_color=INK,
                                            font=font(SIZE_BODY, mono=True), wrap="word",
                                            scrollbar_button_color=LINE, scrollbar_button_hover_color=MUTED)
        self.activity_text.grid(row=0, column=0, sticky="nsew", padx=15, pady=15)
        self.activity_text.tag_config("error", foreground=MISSING)
        self.activity_text.tag_config("done", foreground=FOUND)
        self.activity_text.configure(state="disabled")
        return page

    def _settings_page(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        page.grid_columnconfigure(0, weight=1)
        panel = self._panel(page)
        panel.grid(row=0, column=0, sticky="ew", pady=20)
        panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(panel, text="Appearance", text_color=INK,
                     font=font(SIZE_TITLE, bold=True)).grid(row=0, column=0, sticky="w", padx=22, pady=(20, 12))
        self.saved_skin = load_settings()["skin"]
        self.appearance_selector = ctk.CTkOptionMenu(
            panel, values=list(SKINS.values()), command=self._save_appearance,
            width=300, fg_color=PANEL, button_color=PANEL, button_hover_color=HOVER,
            text_color=INK, dropdown_fg_color=PANEL, dropdown_text_color=INK,
            dropdown_hover_color=HOVER, font=font(), dropdown_font=font(),
        )
        self.appearance_selector.set(SKINS[self.saved_skin])
        self.appearance_selector.grid(row=1, column=0, sticky="w", padx=22, pady=(0, 12))
        self.appearance_note = ctk.CTkLabel(
            panel, text="Inspection stamps is the only appearance in this version; the earlier dark skins "
                        "were retired with the redesign.", text_color=MUTED, font=font(SIZE_BODY),
            wraplength=640, justify="left")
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
        self.appearance_note.configure(text="Saved.")

    # ----------------------------------------------------------------- helpers
    def _panel(self, parent):
        return ctk.CTkFrame(parent, fg_color=PANEL, border_width=1, border_color=LINE,
                            corner_radius=T.RADIUS_PANEL)

    def _detail_tags(self) -> None:
        box = self.detail_text
        log = dict(background=INK, foreground=T.LOG_TEXT, lmargin1=12, lmargin2=12, rmargin=12)
        box.tag_configure("key", foreground=MUTED, font=self.f_key, spacing3=7)
        box.tag_configure("value", foreground=INK, font=self.f_mono, spacing3=7)
        box.tag_configure("text", foreground=INK, font=self.f_para, spacing3=7)
        box.tag_configure("log", font=self.f_log, spacing1=3, spacing3=3, **log)
        box.tag_configure("logpad", font=self.f_pad, **log)
        box.tag_configure("loghl", foreground=T.LOG_HIGHLIGHT)
        box.tag_configure("para", foreground=MUTED, font=self.f_para, spacing1=12, spacing3=4, lmargin1=0)
        box.tag_configure("section", foreground=INK, font=self.f_section, spacing1=18, spacing3=8)
        box.tag_configure("json", font=self.f_json, spacing1=1, **log)
        box.tag_configure("hit", foreground=T.LOG_HIGHLIGHT, font=self.f_json_hit)
        box.tag_configure("muted", foreground=MUTED, font=self.f_para)
        box.tag_configure("gap", font=self.f_pad)

    def show_page(self, name: str) -> None:
        if self.nav[name].disabled:
            return
        for page in set(self.pages.values()):
            page.grid_forget()
        self.pages[name].grid(row=2, column=0, sticky="nsew", padx=28)
        self.active_view = name
        if name in ("Findings", "Applicability"):
            view = "Applicability" if name == "Applicability" else "Summary"
            if view != self.result_view:
                self._set_result_view(view)
        self.page_title.configure(text="Run activity" if name == "Activity" else name)
        self.page_description.configure(text=PAGE_DESCRIPTIONS[name])
        for label, item in self.nav.items():
            item.configure_state(active=label == name)
        results_page = name in ("Findings", "Applicability", "Activity")
        if results_page:
            self.open_workbook_button.grid()
        else:
            self.open_workbook_button.grid_remove()
        self.new_check_button.grid_configure(padx=(14, 0) if results_page else (14, 28))

    def _update_nav(self) -> None:
        if self.summary is None:
            self.nav["Findings"].configure_state(disabled=True, badge="")
        else:
            problems = int((self.summary["Status"] != "FOUND").sum()) if "Status" in self.summary else 0
            self.nav["Findings"].configure_state(disabled=False, badge=f"{problems:,}" if problems else "")
        has_custom = self.applicability is not None
        self.nav["Applicability"].configure_state(
            disabled=not has_custom, badge=f"{len(self.applicability):,}" if has_custom else "")

    def _update_files_summary(self) -> None:
        lines = []
        if self.paths["reference"]:
            lines.append(f"Reference: {self._compact_filename(Path(self.paths['reference']).name, 30)}")
        if self.paths["logs"]:
            suffix = f" ({self.logs_format})" if self.logs_format else ""
            lines.append(f"Logs: {self._compact_filename(Path(self.paths['logs']).name, 26)}{suffix}")
        if self.paths["custom"]:
            lines.append(f"Applicability: {self._compact_filename(Path(self.paths['custom']).name, 22)}")
        if self.paths["output"]:
            lines.append(f"Output: {self._compact_filename(Path(self.paths['output']).name, 30)}")
        self.files_summary.configure(text="\n".join(lines) if lines else "No inputs loaded yet.")

    def _focus_search(self) -> None:
        if self.summary is not None:
            if self.active_view not in ("Findings", "Applicability"):
                self.show_page("Findings")
            self.search_entry.focus_set()

    def _clear_search(self, _event=None) -> None:
        self.search_entry.delete(0, "end")
        self.status_filter.set("All")
        self.result_filter = "All"
        self._populate_results()

    # -------------------------------------------------------------- file input
    def _choose_reference(self) -> None:
        if self.busy:
            return
        path = filedialog.askopenfilename(title="Choose CCS reference", filetypes=self._table_types())
        if not path:
            return
        self._load_reference(path)

    def _load_reference(self, path: str) -> None:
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
        self._load_logs(path)

    def _load_logs(self, path: str) -> None:
        try:
            self.logs = load_logs_file(path)
            self.paths["logs"] = path
            self.file_errors["logs"] = False
            self._invalidate_results()
            usable = int((self.logs["triggerOrContext"].fillna("").astype(str).str.strip() != "").sum())
            trigger_source = self.logs.get("Log trigger source")
            self.logs_format = ""
            if trigger_source is not None:
                column_count = int((trigger_source == "column").sum())
                message_count = int((trigger_source == "message").sum())
                if column_count and message_count:
                    source = f"{column_count:,} from column + {message_count:,} from JSON"
                    self.logs_format = "mixed"
                elif message_count:
                    source = f"{message_count:,} extracted from JSON (DBB)"
                    self.logs_format = "DBB"
                elif column_count:
                    source = "trigger column"
                    self.logs_format = "standard"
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
        self._update_files_summary()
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
        self.logs_format = ""
        for widgets in self.file_widgets.values():
            widgets["name"].configure(text="No file selected", text_color=MUTED)
            widgets["meta"].configure(text="", text_color=MUTED)
        self._invalidate_results()
        self.progress.set(0)
        self.progress_label.configure(text="")
        self.top_status.configure(text="", text_color=MUTED)
        self.set_demo_data(False)
        self._update_readiness()
        self._update_files_summary()
        self.show_page("Analysis")
        self._log("Started a new check.")

    def _invalidate_results(self) -> None:
        self.summary = None
        self.debug = None
        self.applicability = None
        self.haystack = {}
        self.categories = {}
        self.completed_output_path = ""
        self.completed_sheets = []
        self.result_view = "Summary"
        self.status_filter.set_enabled(True)
        self.export_label.configure(text="Run the check to create a new workbook", text_color=MUTED)
        self.export_icon.configure(image="")
        self._set_button_state(self.open_workbook_button, False)
        self._set_button_state(self.reveal_button, False)
        for label in self.metric_labels.values():
            label.configure(text="—")
        self._reset_metric_subs()
        self._update_filter_labels()
        self._update_nav()
        self._populate_results()
        if self.active_view in ("Findings", "Applicability"):
            self.show_page("Analysis")

    def _reset_metric_subs(self) -> None:
        for key, text in (("found", "of eligible signals"), ("missing", "trigger seen, no value"),
                          ("trigger", "not in these logs"), ("null", "found, value null or empty")):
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
        tail = filename[-(limit // 2):]
        return f"{filename[:limit - len(tail) - 1]}…{tail}"

    def _set_file(self, key: str, meta: str) -> None:
        filename = self._compact_filename(Path(self.paths[key]).name)
        self.file_widgets[key]["name"].configure(text=filename, text_color=INK)
        self.file_widgets[key]["meta"].configure(text=meta, text_color=MUTED)
        self._refresh_card(key)
        self._update_files_summary()

    def _file_error(self, key: str, exc: Exception) -> None:
        if key == "reference":
            self.reference = None
        elif key == "logs":
            self.logs = None
            self.logs_format = ""
        elif key == "custom":
            self.custom = None
        self.paths[key] = ""
        self.file_errors[key] = True
        self._invalidate_results()
        self.file_widgets[key]["name"].configure(text="No file loaded", text_color=MUTED)
        self.file_widgets[key]["meta"].configure(text=f"Could not load: {exc}", text_color=MISSING)
        self._refresh_card(key)
        self._update_files_summary()
        self._log(f"{key.capitalize()} load failed: {exc}")

    def _update_readiness(self) -> None:
        loaded = {"reference": self.reference is not None, "logs": self.logs is not None,
                  "output": bool(self.paths["output"])}
        ready = all(loaded.values())
        names = {"reference": "Reference", "logs": "Logs", "output": "Report path"}
        for key, label in self.check_labels.items():
            label.configure(text=names[key], text_color=FOUND if loaded[key] else MUTED)
            dot = self.check_dots[key]
            dot.delete("all")
            if loaded[key]:
                dot.create_oval(1, 1, 11, 11, fill=FOUND, outline=FOUND)
            else:
                dot.create_oval(1.5, 1.5, 10.5, 10.5, outline=MUTED, width=1.5)
        self._set_button_state(self.run_button, ready and not self.busy)
        for key in self.file_widgets:
            self._refresh_card(key)
        self._set_button_state(self.new_check_button, not self.busy)
        if self.busy:
            self.readiness.configure(text="Analysis running…", text_color=INK)
        elif ready:
            self.readiness.configure(text="Inputs ready. Run the check to inspect findings.", text_color=INK)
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
        box = ctk.CTkTextbox(window, fg_color=PANEL, text_color=INK, border_color=LINE, border_width=1,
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
        self.top_status.configure(text="Running check…", text_color=INK)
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
            sheets: list[str] = []
            try:
                from openpyxl import load_workbook
                workbook = load_workbook(config.output_path, read_only=True)
                sheets = list(workbook.sheetnames)
                workbook.close()
            except Exception:
                sheets = []
            self.events.put(("done", (summary, debug, applicability, config.output_path, sheets)))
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
                    self.summary, self.debug, self.applicability, output, sheets = payload
                    self.busy = False
                    self.completed_output_path = output
                    self.completed_sheets = sheets
                    self.progress.set(1)
                    self.progress_label.configure(text=f"Completed · {plural(len(self.summary), 'eligible signal')}",
                                                  text_color=MUTED)
                    self.top_status.configure(text="", text_color=MUTED)
                    sheet_text = f"  ·  {', '.join(sheets)}" if sheets else ""
                    self.export_label.configure(text=f"Saved: {Path(output).name}{sheet_text}", text_color=MUTED)
                    icon = self.assets.icon("circle-check", "found")
                    if icon is not None:
                        self.export_icon.configure(image=icon)
                    self._set_button_state(self.open_workbook_button, True)
                    self._set_button_state(self.reveal_button, True)
                    self._update_readiness()
                    self._update_metrics()
                    self._update_filter_labels()
                    self._update_nav()
                    self._populate_results()
                    self._log(f"Analysis complete. Workbook: {output}")
                    self.show_page("Findings")
                    children = self.table.get_children()
                    if children:
                        self.table.select(children[0])
                elif kind == "error":
                    self.busy = False
                    self.top_status.configure(text="Check failed", text_color=MISSING)
                    self.progress.set(0)
                    self.progress_label.configure(text=f"{payload}  ·  Your inputs are kept; fix the issue and "
                                                       "run again. Details are in Activity.", text_color=MISSING)
                    self._update_readiness()
                    self._log(f"Analysis failed: {payload}")
        except queue.Empty:
            pass
        self.after(100, self._process_events)

    def _update_metrics(self) -> None:
        if self.summary is None:
            return
        counts = stamps.tally(self.summary)
        for key, value in counts.items():
            self.metric_labels[key].configure(text=f"{value:,}")
        total = len(self.summary)
        self.metric_subs["found"].configure(text=f"of {plural(total, 'eligible signal')}")
        nulls = pd.to_numeric(self.summary.get("Null/Empty Occurrences", pd.Series(dtype=float)),
                              errors="coerce").fillna(0)
        self.metric_subs["null"].configure(text=f"{plural(int(nulls.sum()), 'null value')} · FOUND in workbook")

    def _update_filter_labels(self) -> None:
        total = 0 if self.summary is None else len(self.summary)
        self.status_filter.set_label("All", f"All {total:,}" if self.summary is not None else "All")

    # ------------------------------------------------------------ results table
    def _set_result_view(self, name: str) -> None:
        self.result_view = name
        self.sort_column = ""
        self.sort_reverse = False
        self.status_filter.set_enabled(name == "Summary")
        if name == "Applicability":
            self.status_filter.grid_remove()
        else:
            self.status_filter.grid()
        self._populate_results()

    def _set_filter(self, value: str) -> None:
        self.result_filter = value
        self._populate_results()

    def _schedule_populate(self, _event=None) -> None:
        if self.search_job is not None:
            self.after_cancel(self.search_job)
        self.search_job = self.after(180, self._populate_results)

    def _view_categories(self, frame: pd.DataFrame) -> pd.Series:
        cached = self.categories.get(self.result_view)
        if cached is not None and len(cached) == len(frame):
            return cached
        if self.result_view == "Summary":
            categories = stamps.summary_categories(frame)
        else:
            categories = stamps.applicability_categories(frame)
        self.categories[self.result_view] = categories
        return categories

    def _haystack(self, frame: pd.DataFrame, columns: list[str]) -> pd.Series:
        cached = self.haystack.get(self.result_view)
        if cached is not None and len(cached) == len(frame):
            return cached
        cached = stamps.search_haystack(frame, self._view_categories(frame), columns)
        self.haystack[self.result_view] = cached
        return cached

    def _populate_results(self) -> None:
        self.search_job = None
        frame = self.summary if self.result_view == "Summary" else self.applicability
        previous = self.table.selection()
        specs = SUMMARY_COLUMNS if self.result_view == "Summary" else APPLICABILITY_COLUMNS
        columns = [column for column, *_ in specs]
        self.table.set_columns(specs, self.sort_column, self.sort_reverse)
        if frame is None or frame.empty:
            self.table.set_rows([], "Run an analysis to see findings." if frame is None
                                else f"No {self.result_view.lower()} rows in this run.")
            self._detail_placeholder()
            return

        categories = self._view_categories(frame)
        search = self.search_entry.get()
        filter_name = self.result_filter if self.result_view == "Summary" else "All"
        mask = stamps.filter_mask(categories, filter_name, self._haystack(frame, columns), search)
        view = frame[mask]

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
            rank = categories[view.index].map(lambda key: stamps.stamp_for(key).rank)
            name = view.get("Signal long name", pd.Series("", index=view.index)).astype(str).str.casefold()
            ordered = pd.DataFrame({"rank": rank, "name": name}).sort_values(["rank", "name"], kind="stable")
            order = ordered.index[::-1] if self.sort_reverse else ordered.index

        rows = []
        for index in order:
            row = view.loc[index]
            values = [str(row.get(col, ""))[:200] for col in columns]
            rows.append((str(index), values, categories[index]))
        empty = "No rows match this search and filter. Press Esc to clear." if not rows else ""
        self.table.set_rows(rows, empty)
        if previous is not None and previous in self.table.index_of:
            self.table.select(previous)
        else:
            self._detail_placeholder()

    def _sort_results(self, column: str) -> None:
        self.sort_reverse = not self.sort_reverse if self.sort_column == column else False
        self.sort_column = column
        self._populate_results()

    # ---------------------------------------------------------------- evidence
    def _detail_placeholder(self) -> None:
        self.detail_title.configure(text="Evidence")
        self.detail_stamp.configure(image="", text="")
        message = ("Select a row to see why it got its stamp, which JSON key matched, and the raw messages "
                   "behind it." if self.summary is not None else
                   "Run an analysis, then select a row to see the evidence behind its stamp.")
        self._write_detail([(message, ("muted",))])

    def _write_detail(self, parts: list[tuple[str, tuple]], highlight: list[str] | None = None) -> None:
        box = self.detail_text
        box.configure(state="normal")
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
        box.configure(state="disabled")
        box.yview_moveto(0)

    @staticmethod
    def _field_parts(fields: list[tuple[str, object, bool]]) -> list[tuple[str, tuple]]:
        parts: list[tuple[str, tuple]] = []
        for label, value, mono in fields:
            text = str(value).strip() if value is not None else ""
            if text.lower() == "nan":
                text = ""
            parts.append((f"{label}\t", ("key",)))
            parts.append((f"{text or '—'}\n", ("value" if mono else "text",)))
        return parts

    @staticmethod
    def _log_block(lines: list[tuple[str, bool]]) -> list[tuple[str, tuple]]:
        parts: list[tuple[str, tuple]] = [("\n", ("logpad",))]
        for text, highlighted in lines:
            parts.append((text + "\n", ("log", "loghl") if highlighted else ("log",)))
        parts.append(("\n", ("logpad",)))
        return parts

    @staticmethod
    def _int(value) -> int:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return 0

    def _summary_verdict(self, row: pd.Series) -> str:
        category = stamps.summary_category(row.get("Status", ""), row.get("Null/Empty Occurrences", 0))
        return stamps.explanation(category, row)

    @staticmethod
    def _pretty_message(raw: object) -> str:
        text = "" if raw is None else str(raw)
        try:
            return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except (TypeError, ValueError):
            return text

    def _selected_result(self, iid: str | None = None) -> None:
        chosen = iid or self.table.selection()
        frame = self.summary if self.result_view == "Summary" else self.applicability
        if not chosen or frame is None:
            return
        row = frame.loc[int(chosen)]
        categories = self._view_categories(frame)
        category = categories.get(int(chosen), "unknown")
        image = self.assets.stamp(category, "sm")
        stamp = stamps.stamp_for(category)
        if image is not None:
            self.detail_stamp.configure(image=image, text="")
        else:
            self.detail_stamp.configure(image="", text=stamp.word, fg=stamp.color, font=self.f_head)
        if self.result_view == "Summary":
            self._summary_detail(row, category)
        else:
            self._applicability_detail(row, category)

    def _evidence_rows(self, row: pd.Series) -> pd.DataFrame | None:
        if self.debug is None or self.debug.empty:
            return None
        if "Reference Row" in self.debug.columns and "Reference Row" in row.index:
            return self.debug[self.debug["Reference Row"] == row["Reference Row"]]
        evidence = self.debug
        for key in ("Signal long name", "Signal short name", "Signal name", "Trigger"):
            if key in evidence.columns:
                evidence = evidence[evidence[key] == row.get(key, "")]
        return evidence

    def _summary_detail(self, row: pd.Series, category: str) -> None:
        self.detail_title.configure(text=str(row.get("Signal long name", "")).strip() or "Signal")
        short = str(row.get("Signal short name", "")).strip() or "signal"
        trigger = str(row.get("Trigger", "")).strip()
        triggers = self._int(row.get("Trigger Occurrences"))
        signals = self._int(row.get("Signal Occurrences"))
        nulls = self._int(row.get("Null/Empty Occurrences"))
        times = lambda n: f"{n:,} time" + ("" if n == 1 else "s")
        fields = [
            ("Short name", short, True),
            ("Trigger", f"{trigger} · {times(triggers)}" if trigger else "—", True),
            ("Signal seen", times(signals), True),
        ]
        if nulls:
            fields.append(("Null/empty", times(nulls), True))
        if self.paths["logs"]:
            fields.append(("Source", Path(self.paths["logs"]).name, True))
        fields.append(("Reference row", row.get("Reference Row"), True))
        parts = self._field_parts(fields)

        evidence = self._evidence_rows(row)
        lines: list[tuple[str, bool]] = []
        if category == "trigger":
            source = Path(self.paths["logs"]).name if self.paths["logs"] else "these logs"
            lines.append((f"— {trigger or 'trigger'} not found in {source} —", True))
        elif evidence is not None and not evidence.empty:
            for _, item in evidence.head(6).iterrows():
                index = item.get("Occurrence Index", "")
                if str(item.get("Matched Signal", "")) == "YES":
                    value = str(item.get("Extracted Value", ""))
                    value = value if value.strip() else "(empty)"
                    key = str(item.get("Matched Key", "")) or short
                    lines.append((f"#{index:<3} {key} = {value[:60]}", str(item.get("Is Null / Empty")) == "YES"))
                else:
                    lines.append((f"#{index:<3} {trigger}", False))
                    lines.append((f"     — no {short} value in this message —", True))
            if len(evidence) > 6:
                lines.append((f"… {len(evidence) - 6:,} more occurrences below", False))
        if lines:
            parts.append(("\n", ("gap",)))
            parts += self._log_block(lines)
        parts.append((self._summary_verdict(row) + "\n", ("para",)))

        parts.append(("Match details\n", ("section",)))
        parts += self._field_parts([
            ("Matched key(s)", row.get("Matched Key(s)"), True),
            ("Strategy", row.get("Match Strategy"), False),
            ("Values seen", str(row.get("Values Seen", "") or "")[:600], True),
        ])
        highlight: list[str] = [k.strip() for k in str(row.get("Matched Key(s)", "")).split("|") if k.strip()]
        if evidence is not None:
            parts.append((f"Raw messages · {len(evidence):,}\n", ("section",)))
            for position, (_, item) in enumerate(evidence.head(20).iterrows()):
                matched = str(item.get("Matched Signal", "")) == "YES"
                parts.append((f"#{item.get('Occurrence Index')}  {'matched' if matched else 'no match'}  ·  "
                               f"key {item.get('Matched Key') or '—'}  ·  value {item.get('Extracted Value') or '—'}\n",
                               ("key",)))
                message = self._pretty_message(item.get("Raw Message"))
                if position >= 5:
                    message = message.replace("\n", " ")
                    message = message[:200] + ("…" if len(message) > 200 else "")
                parts.append(("\n", ("logpad",)))
                parts.append((message + "\n", ("json",)))
                parts.append(("\n", ("logpad",)))
                parts.append(("\n", ("gap",)))
            if len(evidence) > 20:
                parts.append(("More occurrences are in the exported Debug sheet.\n", ("muted",)))
        else:
            parts.append(("\nTurn on debug evidence before running to see each trigger occurrence here.\n",
                          ("para",)))
        self._write_detail(parts, highlight)

    def _applicability_detail(self, row: pd.Series, category: str) -> None:
        self.detail_title.configure(text=str(row.get("Custom Signal short name", "")).strip() or "Applicability")
        parts: list[tuple[str, tuple]] = [("Custom\n", ("section",))]
        parts += self._field_parts([
            ("Short name", row.get("Custom Signal short name"), True),
            ("Trigger", row.get("Custom Trigger"), True),
            ("Setting", row.get("Custom Setting"), False),
            ("Source file", row.get("Custom Source File"), True),
        ])
        parts.append(("CCS summary\n", ("section",)))
        parts += self._field_parts([
            ("Long name", row.get("Signal long name"), False),
            ("Trigger", row.get("Summary Trigger"), True),
            ("Status", row.get("Summary Status"), True),
            ("Reference row", row.get("Reference Row"), True),
        ])
        parts.append(("The custom short name is matched to the CCS. A matching custom trigger selects the closest "
                      "summary row when one exists; a different trigger does not make the signal inapplicable.\n",
                      ("para",)))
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
