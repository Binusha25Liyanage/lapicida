"""
JS <-> Python bridge for the LAPICIDA web UI (pywebview js_api).

Every public method here is callable from JavaScript as  window.pywebview.api.<name>(...)
and returns JSON-able data. Background work (printing, job monitoring) pushes events
to the page through `Bridge.emit()` → window.LAP.onEvents([...]).
"""
import base64
import io
import json
import os
import queue
import subprocess
import threading
import time
import traceback
from datetime import datetime

from core.common import (APP_NAME, APP_VERSION, SETTINGS_FILE, LOG_DIR, INFO, OK, WARN, ERROR,
                         STEP, SUPPORTED, AUTO, PAPERS, PAPER_ORDER, PAPER_CHOICES, ORIENT_CHOICES,
                         SIDES, COLORS, SCALING, PER_SHEET, QUALITY, PER_FILE_KEYS, DEFAULTS,
                         parse_range)
from core.layout import resolve, summary, make_sheets, mm_to_px
from core.rules import rule_overrides, describe
from core.sources import Document, cleanup_temp

JOB_STUCK_SECONDS = 90
PREVIEW_DPI = 72
HW_MARGIN_MM = 4
MAX_PREVIEW_SHEETS = 300

EXAMPLE_RULES = [
    {"name": "Legal files", "pattern": "legal", "enabled": True, "settings": {"paper": "Legal"}},
    {"name": "Outlet lists", "pattern": "Active_Outlet_List", "enabled": True,
     "settings": {"paper": "A4", "color": "Black & white"}},
    {"name": "Excel tables", "pattern": ".xlsx", "enabled": True,
     "settings": {"orientation": "Landscape", "scaling": "Fit to page"}},
]


class FileItem:
    _next = 1

    def __init__(self, path):
        self.id = FileItem._next
        FileItem._next += 1
        self.path = path
        self.doc = Document(path)
        self.manual = {}
        self.rule = {}
        self.rule_names = []

    def source(self):
        if self.manual:
            return "Manual"
        if self.rule_names:
            return "Rule: " + ", ".join(self.rule_names)
        return "Default"


class Bridge:
    def __init__(self, printing_module):
        self._P = printing_module            # core.printing (injectable for tests)
        self._window = None
        self._items = []
        self._lock = threading.RLock()
        self._settings = dict(DEFAULTS)
        self._saved = {}
        self._rules = []
        self._devmodes = {}
        self._printing = False
        self._stop = threading.Event()
        self._events = queue.Queue()
        self._jobs = {}
        self._jobs_lock = threading.Lock()
        self._answers = {}
        self._pcache = {}             # item id -> {"sig", "sheets", "info"}
        self._plock = threading.Lock()
        self._load_settings()

    # ==================================================================
    #  plumbing
    # ==================================================================
    def attach(self, window):
        self._window = window
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self._monitor_loop, daemon=True).start()

    def emit(self, kind, **data):
        self._events.put({"type": kind, **data})

    def log(self, level, msg):
        self.emit("log", ts=datetime.now().strftime("%H:%M:%S"), level=level, msg=str(msg))

    def _pump(self):
        """Sends queued events to the page in small batches and writes the daily log file."""
        while True:
            batch = [self._events.get()]
            time.sleep(0.08)
            try:
                while len(batch) < 200:
                    batch.append(self._events.get_nowait())
            except queue.Empty:
                pass
            logs = [e for e in batch if e["type"] == "log"]
            if logs:
                try:
                    os.makedirs(LOG_DIR, exist_ok=True)
                    fn = os.path.join(LOG_DIR, datetime.now().strftime("%Y-%m-%d") + ".log")
                    with open(fn, "a", encoding="utf-8") as f:
                        for e in logs:
                            f.write(f"{e['ts']}  {e['level']:<5}  {e['msg']}\n")
                except Exception:
                    pass
            if self._window is not None:
                try:
                    self._window.evaluate_js(f"window.LAP && LAP.onEvents({json.dumps(batch)})")
                except Exception:
                    pass

    # ==================================================================
    #  settings
    # ==================================================================
    def _load_settings(self):
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                s = json.load(f)
        except Exception:
            return
        self._saved = s
        self._rules = s.get("rules", [])
        for k in DEFAULTS:
            if k in s:
                self._settings[k] = s[k]

    def _write_saved(self):
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(self._saved, f, indent=2)

    def _coerce(self, key, value):
        d = DEFAULTS.get(key)
        if isinstance(d, bool):
            return bool(value)
        if isinstance(d, int):
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                return d
        return "" if value is None else str(value)

    # ==================================================================
    #  rows for the file table
    # ==================================================================
    def effective(self, item, base=None):
        return {**(base or self._settings), **item.rule, **item.manual}

    @staticmethod
    def _disp(val, detected, doc):
        if val != AUTO:
            return val
        if detected:
            return f"Auto → {detected}"
        return "Auto (document)" if doc.needs_conversion else "Auto → printer"

    def _row(self, i, it, base):
        e = self.effective(it, base)
        d = it.doc
        orient = d.detected_orient
        if orient and e["orientation"] == AUTO and str(e["per_sheet"]) == "2":
            orient = "Landscape" if orient == "Portrait" else "Portrait"
        pages = str(d.page_count) if d.page_count else "?"
        if str(e["pages"]).strip().lower() not in ("", "all"):
            pages += f" ({e['pages']})"
        scaling = e["scaling"] if e["scaling"] != "Custom %" else f"Custom {e['custom_pct']}%"
        color = {"Black & white": "Black & white", "Color": "Color"}.get(e["color"], "Printer")
        kind = "error" if d.error else ("manual" if it.manual else ("rule" if it.rule_names else "default"))
        return {
            "id": it.id, "n": i + 1, "name": d.name, "type": os.path.splitext(d.name)[1][1:].upper(),
            "pages": pages,
            "paper": self._disp(e["paper"], d.detected_paper if d.kind != "image" else None, d),
            "orient": self._disp(e["orientation"], orient, d),
            "scaling": scaling, "copies": e["copies"], "color": color, "sheet": e["per_sheet"],
            "by": it.source(), "kind": kind, "info": d.info, "error": d.error or "",
        }

    def rows(self):
        with self._lock:
            base = dict(self._settings)
            return [self._row(i, it, base) for i, it in enumerate(self._items)]

    def _push_rows(self):
        self.emit("files", rows=self.rows())

    def _find(self, ids):
        ids = set(int(i) for i in (ids or []))
        return [it for it in self._items if it.id in ids]

    # ==================================================================
    #  JS API — startup
    # ==================================================================
    def init(self):
        printers = self._printers()
        if self._settings.get("printer") not in printers:
            d = self._P.default_printer()
            self._settings["printer"] = d if d in printers else (printers[0] if printers else "")
        return {
            "app": APP_NAME, "version": APP_VERSION,
            "settings": self._settings,
            "choices": {"paper": PAPER_CHOICES, "orientation": ORIENT_CHOICES, "sides": list(SIDES),
                        "color": list(COLORS), "scaling": SCALING, "per_sheet": PER_SHEET,
                        "quality": QUALITY},
            "perFileKeys": PER_FILE_KEYS,
            "printers": printers,
            "devmodeCustom": self._settings["printer"] in self._devmodes,
            "rows": self.rows(),
            "askShortcut": not self._saved.get("shortcut_asked"),
        }

    def startup_check(self):
        """Quick check for the splash screen + top-bar chip."""
        self.log(STEP, f"{APP_NAME} v{APP_VERSION} started")
        if self._P.spooler_running() is False:
            self.log(ERROR, "Print Spooler service is NOT running — nothing can print until it is started.")
        return self.printer_status()

    def printer_status(self, name=None):
        name = name or self._settings.get("printer")
        if not name:
            return {"name": "No printer", "text": "Not found", "level": "error"}
        try:
            info = self._P.printer_info(name)
            st = info.get("Status", 0)
            if info.get("Attributes", 0) & self._P.ATTR_WORK_OFFLINE:
                return {"name": name, "text": "Offline", "level": "error"}
            if st & self._P.PRINTER_BAD:
                return {"name": name, "text": self._P.flags_text(st, self._P.PRINTER_STATUS), "level": "error"}
            jobs = info.get("cJobs", 0)
            if jobs:
                return {"name": name, "text": f"Ready · {jobs} in queue", "level": "warn"}
            return {"name": name, "text": "Ready", "level": "ok"}
        except Exception:
            return {"name": name, "text": "Not connected", "level": "error"}

    # ==================================================================
    #  JS API — settings panel
    # ==================================================================
    def set_setting(self, key, value):
        if key not in DEFAULTS:
            return self.rows()
        with self._lock:
            self._settings[key] = self._coerce(key, value)
        if key == "printer":
            self.log(INFO, f"Printer selected: {value}")
        return self.rows()

    def save_defaults(self):
        try:
            self._saved.update(self._settings)
            self._saved["rules"] = self._rules
            self._write_saved()
            self.log(OK, "Settings saved as default")
            return True
        except Exception as e:
            self.log(ERROR, f"Could not save settings: {e}")
            return False

    def reset_defaults(self):
        p = self._settings.get("printer")
        with self._lock:
            self._settings = dict(DEFAULTS)
            self._settings["printer"] = p
        self._devmodes.pop(p, None)
        self.log(INFO, "Settings reset")
        return {"settings": self._settings, "rows": self.rows(), "devmodeCustom": False}

    # ==================================================================
    #  JS API — printers
    # ==================================================================
    def _printers(self):
        try:
            return self._P.list_printers()
        except Exception:
            return []

    def refresh_printers(self):
        printers = self._printers()
        self.log(INFO, "Printers found: " + (" | ".join(printers) or "none"))
        if self._settings.get("printer") not in printers:
            d = self._P.default_printer()
            self._settings["printer"] = d if d in printers else (printers[0] if printers else "")
        return {"printers": printers, "printer": self._settings["printer"],
                "devmodeCustom": self._settings["printer"] in self._devmodes}

    def printer_properties(self):
        printer = self._settings.get("printer")
        if not printer:
            return False
        try:
            import win32con
            import win32gui
            import win32print
            base = self._devmodes.get(printer) or self._P.fresh_devmode(printer)
            out = self._P.fresh_devmode(printer)
            hwnd = win32gui.FindWindow(None, self._window.title) if self._window else 0
            h = win32print.OpenPrinter(printer)
            try:
                ret = win32print.DocumentProperties(
                    hwnd, h, printer, out, base,
                    win32con.DM_IN_PROMPT | win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER)
            finally:
                win32print.ClosePrinter(h)
            if ret == 1:
                self._devmodes[printer] = out
                self.log(OK, f"Printer properties saved for '{printer}' (paper 'Printer setting' uses these)")
                return True
        except Exception as e:
            self.log(ERROR, f"Could not open printer properties: {e}")
        return printer in self._devmodes

    def check_printer(self):
        printer = self._settings.get("printer")
        if not printer or printer not in self._printers():
            self.log(ERROR, f"Printer '{printer}' is not installed (removed or renamed).")
            self.log(INFO, "Installed printers: " + (" | ".join(self._printers()) or "none"))
            return self.printer_status()
        self._P.check_printer(printer, self.log)
        return self.printer_status()

    def open_queue(self):
        p = self._settings.get("printer")
        if p:
            subprocess.Popen(["rundll32", "printui.dll,PrintUIEntry", "/o", "/n", p])
            self.log(INFO, f"Opened print queue for '{p}'")

    # ==================================================================
    #  JS API — files
    # ==================================================================
    def _dialog(self, kind, **kw):
        import webview
        return self._window.create_file_dialog(getattr(webview.FileDialog, kind), **kw)

    def add_files(self):
        exts = ";".join("*" + e for e in SUPPORTED)
        paths = self._dialog("OPEN", allow_multiple=True,
                             file_types=(f"Printable files ({exts})", "PDF files (*.pdf)", "All files (*.*)"))
        return self._add(paths or [])

    def add_folder(self):
        res = self._dialog("FOLDER")
        if not res:
            return self.rows()
        folder = res[0] if isinstance(res, (list, tuple)) else res
        return self._add(sorted(os.path.join(folder, f) for f in os.listdir(folder)
                                if os.path.isfile(os.path.join(folder, f))))

    def add_paths(self, paths):
        """For drag & drop of full paths (and tests)."""
        return self._add(paths or [])

    def _add(self, paths):
        new = []
        with self._lock:
            existing = {it.path for it in self._items}
            for p in paths:
                p = os.path.normpath(p)
                name = os.path.basename(p)
                if p.lower().endswith(SUPPORTED) and p not in existing and not name.startswith("~$"):
                    it = FileItem(p)
                    it.rule, it.rule_names = rule_overrides(self._rules, name)
                    self._items.append(it)
                    existing.add(p)
                    new.append(it)
        if new:
            ruled = sum(1 for it in new if it.rule_names)
            self.log(INFO, f"Added {len(new)} file(s)" + (f" — {ruled} matched rules" if ruled else ""))
            threading.Thread(target=self._analyse, args=(new,), daemon=True).start()
        return self.rows()

    def _analyse(self, items):
        for it in items:
            try:
                it.doc.load(convert=False)
            except Exception as e:
                self.log(ERROR, f"Cannot read {it.doc.name}: {e}")
        self._push_rows()

    def remove(self, ids):
        with self._lock:
            drop = set(int(i) for i in ids or [])
            self._items = [it for it in self._items if it.id not in drop]
        return self.rows()

    def clear(self):
        with self._lock:
            self._items = []
        return self.rows()

    def sort_files(self):
        with self._lock:
            self._items.sort(key=lambda it: it.doc.name.lower())
        return self.rows()

    def move(self, ids, d):
        with self._lock:
            sel = set(int(i) for i in ids or [])
            idx = [i for i, it in enumerate(self._items) if it.id in sel]
            if d > 0:
                idx = idx[::-1]
            for i in idx:
                j = i + d
                if 0 <= j < len(self._items) and self._items[j].id not in sel:
                    self._items[i], self._items[j] = self._items[j], self._items[i]
        return self.rows()

    def get_files(self, ids):
        with self._lock:
            sel = self._find(ids)
            if not sel:
                return None
            return {"count": len(sel), "name": sel[0].doc.name, "info": sel[0].doc.info,
                    "manual": dict(sel[0].manual)}

    def edit_files(self, ids, values):
        clean = {}
        for k, v in (values or {}).items():
            if k not in PER_FILE_KEYS or v in (None, ""):
                continue
            if k in ("copies", "custom_pct"):
                n = int(v)
                if n < 1:
                    raise ValueError(f"{k} must be 1 or more")
                clean[k] = n
            elif k == "pages":
                parse_range(v, 9999)
                clean[k] = str(v)
            else:
                clean[k] = str(v)
        with self._lock:
            sel = self._find(ids)
            for it in sel:
                it.manual = dict(clean)
        self.log(INFO, f"Own settings {'set' if clean else 'cleared'} for {len(sel)} file(s)"
                       + (f": {describe(clean)}" if clean else ""))
        return self.rows()

    def reset_files(self, ids):
        return self.edit_files(ids, {})

    # ==================================================================
    #  JS API — rules
    # ==================================================================
    def get_rules(self):
        return self._rules

    def example_rules(self):
        return EXAMPLE_RULES

    def save_rules(self, rules):
        self._rules = rules or []
        self._saved["rules"] = self._rules
        try:
            self._write_saved()
        except Exception as e:
            self.log(ERROR, f"Could not save rules: {e}")
        with self._lock:
            for it in self._items:
                it.rule, it.rule_names = rule_overrides(self._rules, it.doc.name)
            hit = sum(1 for it in self._items if it.rule_names)
        self.log(OK, f"Rules saved ({len(self._rules)}) — {hit} file(s) in the list match")
        return self.rows()

    # ==================================================================
    #  JS API — preview
    # ==================================================================
    def _fallback_paper(self):
        p = self._settings.get("printer")
        dm = self._devmodes.get(p)
        try:
            dm = dm or self._P.fresh_devmode(p)
        except Exception:
            dm = None
        return self._P.devmode_paper_name(dm) if dm is not None else None

    def preview_prepare(self, item_id):
        """Renders all sheets of one file at preview resolution. Returns count + info."""
        with self._lock:
            found = self._find([item_id])
            if not found:
                return {"error": "File no longer in the list"}
            it = found[0]
            eff = self.effective(it)
        try:
            doc = it.doc
            if not doc.loaded:
                doc.load(convert=True, excel_fit_width=eff["excel_fit_width"])
                self._push_rows()
            r = resolve(eff, doc)
            fallback = self._fallback_paper()
            paper = r["paper_res"] or fallback or "A4"
            sig = json.dumps([eff, paper], sort_keys=True, default=str)
            with self._plock:
                hit = self._pcache.get(it.id)
            if not hit or hit["sig"] != sig:
                _, w_mm, h_mm = PAPERS[paper]
                if r["orient_res"] == "Landscape":
                    w_mm, h_mm = h_mm, w_mm
                dpi = PREVIEW_DPI
                pw, ph = mm_to_px(w_mm, dpi), mm_to_px(h_mm, dpi)
                hw = mm_to_px(HW_MARGIN_MM, dpi)
                margin = mm_to_px(r.get("margin_mm", 0), dpi)
                sheets = []
                from PIL import Image, ImageDraw
                for k, sheet in enumerate(make_sheets(doc, r, pw - 2 * hw, ph - 2 * hw, dpi, margin)):
                    if k >= MAX_PREVIEW_SHEETS:
                        break
                    page = Image.new("RGB", (pw, ph), "white")
                    page.paste(sheet.convert("RGB"), (hw, hw))
                    dr = ImageDraw.Draw(page)
                    for x in range(hw, pw - hw, 6):               # faint dashed printable edge
                        dr.line([(x, hw), (min(x + 3, pw - hw), hw)], fill=(205, 200, 190))
                        dr.line([(x, ph - hw - 1), (min(x + 3, pw - hw), ph - hw - 1)], fill=(205, 200, 190))
                    for y in range(hw, ph - hw, 6):
                        dr.line([(hw, y), (hw, min(y + 3, ph - hw))], fill=(205, 200, 190))
                        dr.line([(pw - hw - 1, y), (pw - hw - 1, min(y + 3, ph - hw))], fill=(205, 200, 190))
                    sheets.append(page)
                hit = {"sig": sig, "sheets": sheets}
                with self._plock:
                    self._pcache[it.id] = hit
            return {
                "count": len(hit["sheets"]), "more": len(hit["sheets"]) >= MAX_PREVIEW_SHEETS,
                "info": f"{doc.info} → {summary(r)}",
                "by": it.source(), "kind": "manual" if it.manual else ("rule" if it.rule_names else "default"),
                "paper": paper, "assumed": not r["paper_res"],
                "printer": self._settings.get("printer", ""), "dpi": self._settings.get("quality"),
                "landscape": r["orient_res"] == "Landscape",
            }
        except Exception as e:
            return {"error": str(e)}

    def preview_sheet(self, item_id, n, thumb=False):
        with self._plock:
            hit = self._pcache.get(int(item_id))
        if not hit or not (0 <= int(n) < len(hit["sheets"])):
            return None
        img = hit["sheets"][int(n)]
        if thumb:
            img = img.copy()
            img.thumbnail((160, 160))
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=False)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    # ==================================================================
    #  JS API — logging helpers
    # ==================================================================
    def copy_text(self, text):
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception:
            return False

    def save_log(self, text):
        res = self._dialog("SAVE", save_filename=f"lapicida_log_{datetime.now():%Y%m%d_%H%M}.txt",
                           file_types=("Text files (*.txt)",))
        if not res:
            return False
        path = res[0] if isinstance(res, (list, tuple)) else res
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        self.log(OK, f"Log saved: {path}")
        return True

    def open_log_folder(self):
        os.makedirs(LOG_DIR, exist_ok=True)
        os.startfile(LOG_DIR)

    def ui_log(self, level, msg):
        self.log(level, msg)

    # ==================================================================
    #  JS API — shortcut
    # ==================================================================
    def create_shortcut(self):
        from core import shell
        try:
            made = shell.create_shortcuts()
            self.log(OK, "Shortcut created: " + " | ".join(made))
            return True
        except Exception as e:
            self.log(ERROR, f"Could not create shortcut: {e}")
            return False

    def shortcut_answered(self):
        self._saved["shortcut_asked"] = True
        try:
            self._write_saved()
        except Exception:
            pass

    # ==================================================================
    #  Job monitor
    # ==================================================================
    def _watch_job(self, printer, job_id, name):
        with self._jobs_lock:
            self._jobs[(printer, job_id)] = {"name": name, "last": None, "start": time.time(), "stuck": False}

    def _monitor_loop(self):
        import pywintypes
        import win32print
        while True:
            time.sleep(1.5)
            with self._jobs_lock:
                items = list(self._jobs.items())
            for (printer, jid), j in items:
                name = j["name"]
                try:
                    h = win32print.OpenPrinter(printer)
                    try:
                        try:
                            job = win32print.GetJob(h, jid, 1)
                        except pywintypes.error:
                            job = None
                    finally:
                        win32print.ClosePrinter(h)
                except Exception as e:
                    self.log(ERROR, f"Job #{jid} '{name}': lost connection to printer ({e})")
                    with self._jobs_lock:
                        self._jobs.pop((printer, jid), None)
                    continue
                if job is None:
                    self.log(OK, f"Job #{jid} '{name}': accepted by the printer ✔")
                    with self._jobs_lock:
                        self._jobs.pop((printer, jid), None)
                    self.emit("chip", status=self.printer_status())
                    continue
                st = job.get("Status", 0)
                text = self._P.flags_text(st, self._P.JOB_STATUS, empty="Waiting in queue")
                if job.get("pStatus"):
                    text += f" — {job['pStatus']}"
                if text != j["last"]:
                    self.log(ERROR if st & self._P.JOB_BAD else INFO,
                             f"Job #{jid} '{name}': {text} "
                             f"({job.get('PagesPrinted', 0)}/{job.get('TotalPages', 0)} pages)")
                    j["last"] = text
                if st & self._P.JOB_DONE:
                    self.log(OK, f"Job #{jid} '{name}': printed ✔")
                    with self._jobs_lock:
                        self._jobs.pop((printer, jid), None)
                    continue
                if not j["stuck"] and time.time() - j["start"] > JOB_STUCK_SECONDS:
                    j["stuck"] = True
                    self.log(WARN, f"Job #{jid} '{name}' still in the queue after {JOB_STUCK_SECONDS}s — "
                                   "printer off/disconnected or blocked by an older job.")

    # ==================================================================
    #  JS API — printing
    # ==================================================================
    def print_precheck(self, ids):
        """Validates the batch and runs the printer check. JS then asks the user to confirm."""
        printer = self._settings.get("printer")
        printers = self._printers()
        if not printer or printer not in printers:
            self.log(ERROR, f"Printer '{printer}' is not installed (removed or renamed).")
            self.log(INFO, "Installed printers: " + (" | ".join(printers) or "none"))
            r = self.refresh_printers()
            return {"ok": False, "error": "The selected printer no longer exists. The list was refreshed — "
                                          "pick the printer and press Print again.", "printers": r}
        with self._lock:
            targets = self._find(ids) if ids else list(self._items)
            if not targets:
                return {"ok": False, "error": "No files to print."}
            for it in targets:
                e = self.effective(it)
                try:
                    parse_range(e["pages"], 9999)
                    int(e["copies"])
                except (ValueError, TypeError):
                    return {"ok": False, "error": f"Invalid pages / copies for {it.doc.name}"}
        good = self._P.check_printer(printer, self.log)
        return {"ok": True, "printerOk": good, "count": len(targets), "printer": printer,
                "selected": bool(ids)}

    def print_start(self, ids):
        if self._printing:
            return False
        printer = self._settings.get("printer")
        with self._lock:
            base = dict(self._settings)
            targets = self._find(ids) if ids else list(self._items)
            jobs = [(it, self.effective(it, base)) for it in targets]
        try:
            base_dm = self._P.copy_devmode(printer, self._devmodes.get(printer))
        except Exception as e:
            self.log(ERROR, f"Could not read printer settings: {e}")
            return False
        self._printing = True
        self._stop.clear()
        self.emit("printing", active=True, total=len(jobs))
        threading.Thread(target=self._worker, args=(jobs, printer, base_dm, base), daemon=True).start()
        return True

    def stop(self):
        if self._printing:
            self._stop.set()
            self.log(WARN, "Stop requested — finishing the current sheet then stopping…")

    def answer(self, token, ok):
        ev = self._answers.get(token)
        if ev:
            ev["ok"] = bool(ok)
            ev["event"].set()

    def _ask(self, title, message, paper):
        token = f"ask{time.time_ns()}"
        ev = {"event": threading.Event(), "ok": False}
        self._answers[token] = ev
        self.emit("ask", token=token, title=title, message=message, paper=paper or "")
        ev["event"].wait()
        self._answers.pop(token, None)
        return ev["ok"]

    def _worker(self, jobs, printer, base_dm, base):
        import pythoncom
        import win32api
        P = self._P
        log = self.log
        pythoncom.CoInitialize()
        errors, sent = [], 0
        t0 = time.time()
        try:
            log(STEP, f"=== Print run: {len(jobs)} file(s) → '{printer}' ===")
            supported = P.supported_papers(printer)

            prepared = []
            for k, (it, e) in enumerate(jobs, 1):
                d = it.doc
                fallback = False
                if d.is_office and d.needs_conversion:
                    app = d.kind.title()
                    log(INFO, f"Converting {d.name} with Microsoft {app}"
                              + (" (fit columns to width)" if d.kind == "excel" and e["excel_fit_width"] else "") + "…")
                    self.emit("progress", value=0, max=len(jobs), label=f"Converting {d.name}…")
                    try:
                        d.load(convert=True, excel_fit_width=e["excel_fit_width"])
                        log(OK, f"Converted — {d.info}")
                    except Exception as ex:
                        log(WARN, f"{app} conversion failed ({ex}) — using the default app; settings will NOT apply.")
                        fallback = True
                elif not d.loaded:
                    try:
                        d.load()
                    except Exception as ex:
                        log(ERROR, f"Cannot read {d.name}: {ex}")
                prepared.append((it, resolve(e, d), fallback))
            self._push_rows()

            if base["group_by_paper"]:
                order = {name: i for i, name in enumerate(PAPER_ORDER)}
                prepared.sort(key=lambda t: order.get(t[1]["paper_res"], -1))
                groups = []
                for _, r, _ in prepared:
                    g = r["paper_res"] or "printer paper"
                    if g not in groups:
                        groups.append(g)
                log(INFO, "Grouped by paper: " + " → ".join(groups))

            prev_paper = object()
            total = len(prepared)
            for n, (it, r, fallback) in enumerate(prepared, 1):
                if self._stop.is_set():
                    log(WARN, f"Stopped — {total - n + 1} file(s) not printed")
                    break
                name = it.doc.name
                paper = r["paper_res"]
                if base["group_by_paper"] and base["pause_between_groups"] and n > 1 and paper != prev_paper:
                    count = sum(1 for _, rr, _ in prepared[n - 1:] if rr["paper_res"] == paper)
                    log(STEP, f"Paper change → {paper or 'printer paper'} — waiting for you")
                    if not self._ask(f"Load {paper or 'default'} paper",
                                     f"Next: {count} file(s) on {paper or 'the printer default'} paper. "
                                     "Load that paper, then press OK. Cancel stops printing.", paper):
                        log(WARN, "Stopped at paper change by user")
                        break
                prev_paper = paper

                self.emit("progress", value=n - 1, max=total, label=f"Printing {n}/{total}: {name}")
                log(STEP, f"[{n}/{total}] {name}")
                log(INFO, f"{summary(r)}   (set by: {it.source()})")
                if paper and supported and PAPERS[paper][0] not in supported:
                    log(WARN, f"This printer's driver does not list {paper} paper — it may print on the default paper.")
                try:
                    if fallback:
                        for _ in range(max(1, int(r["copies"]))):
                            win32api.ShellExecute(0, "print", it.path, None, ".", 0)
                            time.sleep(2)
                        log(INFO, "Handed to the default app (default printer, can't be tracked)")
                        sent += 1
                    else:
                        dm = P.copy_devmode(printer, base_dm)
                        P.apply_overrides(dm, r)
                        jid, sheets = P.print_job(name, printer, dm, r, it.doc, log, self._stop)
                        sent += 1
                        if jid:
                            log(OK, f"Spooled as job #{jid} ({sheets} sheet(s)) — tracking it")
                            self._watch_job(printer, jid, name)
                        else:
                            log(OK, f"Sent to spooler ({sheets} sheet(s))")
                except P.Cancelled:
                    log(WARN, f"{name}: cancelled")
                    break
                except P.PrinterConnectionError as ex:
                    errors.append(f"{name}: cannot connect to printer ({ex})")
                    log(ERROR, f"Cannot connect to the printer driver: {ex}")
                    log(ERROR, "Windows cannot talk to this printer — run stopped. Clear the queue / restart "
                               "the Print Spooler, power-cycle the printer, then Check Printer.")
                    break
                except Exception as ex:
                    errors.append(f"{name}: {ex}")
                    log(ERROR, f"FAILED: {ex}")
                    for line in traceback.format_exc().strip().splitlines()[-4:]:
                        log(ERROR, "    " + line.strip())
                self.emit("progress", value=n, max=total, label=f"Printing {n}/{total}: {name}")
        except Exception as ex:
            errors.append(str(ex))
            log(ERROR, f"Run failed: {ex}")
        finally:
            pythoncom.CoUninitialize()
            self._printing = False
        log(STEP if not errors else WARN,
            f"=== Run finished in {time.time() - t0:.1f}s: {sent} sent, {len(errors)} failed ===")
        self.emit("printing", active=False, sent=sent, errors=errors[:15])
        self.emit("chip", status=self.printer_status())

    # ==================================================================
    def shutdown(self):
        cleanup_temp()
