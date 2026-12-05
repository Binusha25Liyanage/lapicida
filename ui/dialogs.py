"""Per-file settings dialog and the Rules manager."""
import copy
import tkinter as tk
from tkinter import ttk, messagebox

from core.common import APP_NAME
from core.rules import describe
from .widgets import build_override_fields


class FileSettingsDialog(tk.Toplevel):
    """Edit settings for one or many selected files. '(Default)' = use the main panel / rules."""

    def __init__(self, parent, items, on_ok):
        super().__init__(parent)
        self.title("File print settings")
        self.transient(parent)
        self.resizable(False, False)
        self.on_ok = on_ok
        self.items = items

        head = (items[0].doc.name if len(items) == 1 else f"{len(items)} files selected")
        ttk.Label(self, text=head, font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=8, pady=(10, 2))
        if len(items) == 1:
            ttk.Label(self, text=f"Detected: {items[0].doc.info}", foreground="#666").grid(
                row=1, column=0, columnspan=2, sticky="w", padx=8)
        ttk.Label(self, text="(Default) = use the main settings panel / rules",
                  foreground="#666").grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 6))

        self.get = build_override_fields(self, dict(items[0].manual), start_row=3)

        btns = ttk.Frame(self)
        btns.grid(row=99, column=0, columnspan=2, sticky="e", padx=8, pady=10)
        ttk.Button(btns, text="Clear all overrides", command=self._clear).pack(side="left", padx=4)
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left", padx=4)
        ttk.Button(btns, text=f"Apply to {len(items)} file(s)", command=self._ok).pack(side="left", padx=4)
        self.grab_set()
        self.focus_set()

    def _ok(self):
        try:
            values = self.get()
        except ValueError as e:
            messagebox.showerror(APP_NAME, f"Invalid value: {e}", parent=self)
            return
        self.on_ok(self.items, values)
        self.destroy()

    def _clear(self):
        self.on_ok(self.items, {})
        self.destroy()


class RuleEditor(tk.Toplevel):
    def __init__(self, parent, rule, on_ok):
        super().__init__(parent)
        self.title("Rule")
        self.transient(parent)
        self.resizable(False, False)
        self.on_ok = on_ok

        self.name_var = tk.StringVar(value=rule.get("name", ""))
        self.pat_var = tk.StringVar(value=rule.get("pattern", ""))
        self.en_var = tk.BooleanVar(value=rule.get("enabled", True))

        ttk.Label(self, text="Rule name").grid(row=0, column=0, sticky="w", padx=8, pady=(10, 3))
        ttk.Entry(self, textvariable=self.name_var, width=30).grid(row=0, column=1, sticky="we", padx=8, pady=(10, 3))
        ttk.Label(self, text="File name matches").grid(row=1, column=0, sticky="w", padx=8, pady=3)
        ttk.Entry(self, textvariable=self.pat_var, width=30).grid(row=1, column=1, sticky="we", padx=8, pady=3)
        ttk.Label(self, text="Text = name contains  ·  .xlsx = extension  ·  *Legal*.pdf = wildcard",
                  foreground="#666").grid(row=2, column=0, columnspan=2, sticky="w", padx=8)
        ttk.Checkbutton(self, text="Enabled", variable=self.en_var).grid(
            row=3, column=1, sticky="w", padx=8, pady=3)
        ttk.Separator(self).grid(row=4, column=0, columnspan=2, sticky="we", pady=6)
        ttk.Label(self, text="Settings this rule applies ((Not set) = leave as is):",
                  foreground="#666").grid(row=5, column=0, columnspan=2, sticky="w", padx=8)
        self.get = build_override_fields(self, rule.get("settings", {}), blank="(Not set)", start_row=6)

        btns = ttk.Frame(self)
        btns.grid(row=99, column=0, columnspan=2, sticky="e", padx=8, pady=10)
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left", padx=4)
        ttk.Button(btns, text="OK", command=self._ok).pack(side="left", padx=4)
        self.grab_set()

    def _ok(self):
        if not self.pat_var.get().strip():
            messagebox.showerror(APP_NAME, "Enter what the file name should match.", parent=self)
            return
        try:
            settings = self.get()
        except ValueError as e:
            messagebox.showerror(APP_NAME, f"Invalid value: {e}", parent=self)
            return
        if not settings:
            messagebox.showerror(APP_NAME, "Choose at least one setting for this rule.", parent=self)
            return
        self.on_ok({"name": self.name_var.get().strip() or self.pat_var.get().strip(),
                    "pattern": self.pat_var.get().strip(),
                    "enabled": self.en_var.get(),
                    "settings": settings})
        self.destroy()


class RulesDialog(tk.Toplevel):
    """List of filename rules. Top to bottom; later rules win when several match."""

    def __init__(self, parent, rules, on_save):
        super().__init__(parent)
        self.title("Rules — automatic settings by file name")
        self.transient(parent)
        self.geometry("820x420")
        self.rules = copy.deepcopy(rules)
        self.on_save = on_save

        ttk.Label(self, text="Rules run when files are added. If several match, the lower rule wins. "
                             "Manual file settings always win over rules.",
                  foreground="#555").pack(anchor="w", padx=8, pady=(8, 4))
        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=8)
        cols = ("on", "name", "pattern", "settings")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="browse")
        for c, t, w in (("on", "On", 40), ("name", "Name", 150), ("pattern", "Matches", 150),
                        ("settings", "Applies", 440)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w", stretch=(c == "settings"))
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self._edit())

        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=8, pady=8)
        for t, cmd in (("Add", self._add), ("Edit", self._edit), ("Delete", self._delete),
                       ("▲", lambda: self._move(-1)), ("▼", lambda: self._move(1)),
                       ("Examples", self._examples)):
            ttk.Button(btns, text=t, command=cmd, width=8 if len(t) > 1 else 3).pack(side="left", padx=2)
        ttk.Button(btns, text="Save & Apply", command=self._save).pack(side="right", padx=2)
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=2)
        self._redraw()
        self.grab_set()

    def _redraw(self, select=None):
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.rules):
            self.tree.insert("", "end", iid=str(i), values=(
                "✔" if r.get("enabled", True) else "—", r.get("name", ""), r.get("pattern", ""),
                describe(r.get("settings", {}))))
        if select is not None and 0 <= select < len(self.rules):
            self.tree.selection_set(str(select))

    def _sel(self):
        s = self.tree.selection()
        return int(s[0]) if s else None

    def _add(self):
        RuleEditor(self, {}, lambda r: (self.rules.append(r), self._redraw(len(self.rules) - 1)))

    def _edit(self):
        i = self._sel()
        if i is None:
            return

        def done(r):
            self.rules[i] = r
            self._redraw(i)
        RuleEditor(self, self.rules[i], done)

    def _delete(self):
        i = self._sel()
        if i is not None:
            del self.rules[i]
            self._redraw()

    def _move(self, d):
        i = self._sel()
        if i is None or not (0 <= i + d < len(self.rules)):
            return
        self.rules[i], self.rules[i + d] = self.rules[i + d], self.rules[i]
        self._redraw(i + d)

    def _examples(self):
        self.rules += [
            {"name": "Legal files", "pattern": "legal", "enabled": True,
             "settings": {"paper": "Legal"}},
            {"name": "Outlet lists", "pattern": "Active_Outlet_List", "enabled": True,
             "settings": {"paper": "A4", "color": "Black & white"}},
            {"name": "Excel tables", "pattern": ".xlsx", "enabled": True,
             "settings": {"orientation": "Landscape", "scaling": "Fit to page"}},
        ]
        self._redraw()

    def _save(self):
        self.on_save(self.rules)
        self.destroy()
