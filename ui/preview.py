"""Print preview — uses the same sheet composer as printing, so what you see is what prints."""
import threading
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from core.common import PAPERS
from core.layout import make_sheets, resolve, summary, mm_to_px

PREVIEW_DPI = 60          # render resolution for the preview
HW_MARGIN_MM = 4          # typical non-printable edge of office printers
MAX_SHEETS = 300


class PreviewWindow(tk.Toplevel):
    def __init__(self, app, items, start=0):
        super().__init__(app)
        self.app = app
        self.items = items
        self.idx = max(0, min(start, len(items) - 1))
        self.sheets = []
        self.sheet_i = 0
        self.token = 0
        self._photo = None

        self.title("Print Preview")
        self.geometry("900x900")
        self.minsize(600, 500)

        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=6)
        ttk.Button(top, text="◀ File", command=lambda: self.go_file(-1)).pack(side="left")
        self.file_cb = ttk.Combobox(top, state="readonly", width=60,
                                    values=[f"{i + 1}. {it.doc.name}" for i, it in enumerate(items)])
        self.file_cb.pack(side="left", padx=6, fill="x", expand=True)
        self.file_cb.bind("<<ComboboxSelected>>", lambda e: self.load(self.file_cb.current()))
        ttk.Button(top, text="File ▶", command=lambda: self.go_file(1)).pack(side="left")
        ttk.Button(top, text="↻ Refresh", command=lambda: self.load(self.idx)).pack(side="left", padx=(12, 0))

        self.info = ttk.Label(self, text="", foreground="#444")
        self.info.pack(fill="x", padx=10)

        self.canvas = tk.Canvas(self, bg="#5a5650", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=8, pady=6)
        self.canvas.bind("<Configure>", lambda e: self.show())

        nav = ttk.Frame(self)
        nav.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(nav, text="◀ Sheet", command=lambda: self.go_sheet(-1)).pack(side="left")
        self.sheet_lbl = ttk.Label(nav, text="", width=24, anchor="center")
        self.sheet_lbl.pack(side="left", padx=8)
        ttk.Button(nav, text="Sheet ▶", command=lambda: self.go_sheet(1)).pack(side="left")
        ttk.Label(nav, text="Shown on the paper with a 4 mm printer edge. Copies are not repeated in preview.",
                  foreground="#777").pack(side="right")

        for key, fn in (("<Left>", lambda e: self.go_sheet(-1)), ("<Right>", lambda e: self.go_sheet(1)),
                        ("<Prior>", lambda e: self.go_file(-1)), ("<Next>", lambda e: self.go_file(1))):
            self.bind(key, fn)
        self.load(self.idx)

    # ---------- navigation ----------
    def go_file(self, d):
        j = self.idx + d
        if 0 <= j < len(self.items):
            self.load(j)

    def go_sheet(self, d):
        j = self.sheet_i + d
        if 0 <= j < len(self.sheets):
            self.sheet_i = j
            self.show()

    # ---------- rendering ----------
    def load(self, i):
        self.idx = i
        self.file_cb.current(i)
        self.sheets, self.sheet_i = [], 0
        self.token += 1
        token = self.token
        item = self.items[i]
        eff = self.app.effective(item)
        fallback = self.app.fallback_paper()
        fit_w = self.app.vars["excel_fit_width"].get()
        self.info.config(text=f"Preparing {item.doc.name}…")
        self.sheet_lbl.config(text="")
        self.show()
        threading.Thread(target=self._render, args=(token, item, eff, fallback, fit_w),
                         daemon=True).start()

    def _render(self, token, item, eff, fallback, fit_w):
        try:
            doc = item.doc
            if not doc.loaded:
                doc.load(convert=True, excel_fit_width=fit_w)
            r = resolve(eff, doc)
            paper = r["paper_res"] or fallback or "A4"
            _, w_mm, h_mm = PAPERS[paper]
            if r["orient_res"] == "Landscape":
                w_mm, h_mm = h_mm, w_mm
            dpi = PREVIEW_DPI
            pw, ph = mm_to_px(w_mm, dpi), mm_to_px(h_mm, dpi)
            hw = mm_to_px(HW_MARGIN_MM, dpi)
            margin = mm_to_px(r.get("margin_mm", 0), dpi)
            sheets = []
            for k, sheet in enumerate(make_sheets(doc, r, pw - 2 * hw, ph - 2 * hw, dpi, margin)):
                if token != self.token or k >= MAX_SHEETS:
                    break
                paper_img = Image.new("RGB", (pw, ph), "white")
                paper_img.paste(sheet.convert("RGB"), (hw, hw))
                d = ImageDraw.Draw(paper_img)
                d.rectangle([hw, hw, pw - hw - 1, ph - hw - 1], outline=(225, 225, 225))
                sheets.append(paper_img)
            label = (f"{doc.info}   →   {summary(r)}"
                     + ("" if r["paper_res"] else f"   (printer paper shown as {paper})")
                     + f"   ·   set by: {item.source()}")
            self.after(0, self._loaded, token, sheets, label)
        except Exception as e:
            self.after(0, self._loaded, token, [], f"Cannot preview: {e}")

    def _loaded(self, token, sheets, label):
        if token != self.token or not self.winfo_exists():
            return
        self.sheets, self.sheet_i = sheets, 0
        self.info.config(text=label)
        self.app.refresh_table()  # detection results may be new (Office files)
        self.show()

    def show(self):
        c = self.canvas
        c.delete("all")
        cw, ch = max(50, c.winfo_width()), max(50, c.winfo_height())
        if not self.sheets:
            c.create_text(cw // 2, ch // 2, text="Nothing to show" if self.info.cget("text") and
                          not self.info.cget("text").startswith("Preparing") else "Rendering…",
                          fill="white", font=("Segoe UI", 12))
            self.sheet_lbl.config(text="")
            return
        img = self.sheets[self.sheet_i]
        scale = min((cw - 30) / img.width, (ch - 30) / img.height)
        size = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
        shown = img.resize(size, Image.LANCZOS)
        self._photo = ImageTk.PhotoImage(shown)
        x, y = cw // 2, ch // 2
        c.create_rectangle(x - size[0] // 2 + 5, y - size[1] // 2 + 5,
                           x + size[0] // 2 + 5, y + size[1] // 2 + 5, fill="#3c3935", outline="")
        c.create_image(x, y, image=self._photo)
        more = "+" if len(self.sheets) >= MAX_SHEETS else ""
        self.sheet_lbl.config(text=f"Sheet {self.sheet_i + 1} of {len(self.sheets)}{more}")
