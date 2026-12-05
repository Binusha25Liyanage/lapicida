"""Reusable Tk widgets."""
import tkinter as tk
from tkinter import ttk

from core.common import FIELD_SPECS, parse_range


class ScrollFrame(ttk.Frame):
    """Vertical scrolling container — put widgets in `.inner`."""

    def __init__(self, parent, width=330):
        super().__init__(parent)
        bg = ttk.Style().lookup("TFrame", "background") or None
        self.canvas = tk.Canvas(self, highlightthickness=0, width=width, bg=bg)
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas.configure(yscrollcommand=vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.inner.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.inner.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120), "units")


def build_override_fields(parent, initial, blank="(Default)", start_row=0):
    """One row per per-file setting. `blank` means 'not set / inherit'.
    Returns get() -> dict of only the values that are set (raises ValueError if invalid)."""
    vars_ = {}
    for r, (key, (label, kind, opts)) in enumerate(FIELD_SPECS.items(), start_row):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", padx=8, pady=3)
        v = tk.StringVar(value=str(initial.get(key, blank)))
        ttk.Combobox(parent, textvariable=v, values=[blank] + list(opts),
                     state="readonly" if kind == "combo" else "normal", width=26)\
            .grid(row=r, column=1, sticky="we", padx=8, pady=3)
        vars_[key] = v

    def get():
        out = {}
        for k, v in vars_.items():
            val = v.get().strip()
            if not val or val == blank:
                continue
            if k in ("copies", "custom_pct"):
                n = int(val)
                if n < 1:
                    raise ValueError(f"{FIELD_SPECS[k][0]} must be 1 or more")
                out[k] = n
            elif k == "pages":
                parse_range(val, 9999)
                out[k] = val
            else:
                out[k] = val
        return out

    return get
