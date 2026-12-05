"""Shared constants, paths and small helpers for LAPICIDA."""
import os
import sys

APP_NAME = "LAPICIDA"
APP_SUBTITLE = "Batch Print"
APP_VERSION = "2.0.0"
APP_ID = "Lakmee.Lapicida.BatchPrint"  # Windows taskbar identity

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
MAIN_SCRIPT = os.path.join(BASE_DIR, "lapicida.py")

DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Lapicida")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
LOG_DIR = os.path.join(DATA_DIR, "logs")

CREATE_NO_WINDOW = 0x08000000

# ---- log levels ----
INFO, OK, WARN, ERROR, STEP = "INFO", "OK", "WARN", "ERROR", "STEP"

# ---- file types ----
PDF_EXT = (".pdf",)
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".gif", ".webp")
WORD_EXT = (".docx", ".doc", ".rtf", ".txt")
EXCEL_EXT = (".xlsx", ".xlsm", ".xls", ".csv")
PPT_EXT = (".pptx", ".ppt")
SUPPORTED = PDF_EXT + IMAGE_EXT + WORD_EXT + EXCEL_EXT + PPT_EXT
OFFICE_KINDS = ("word", "excel", "powerpoint")


def kind_of(path):
    p = path.lower()
    if p.endswith(PDF_EXT):
        return "pdf"
    if p.endswith(IMAGE_EXT):
        return "image"
    if p.endswith(WORD_EXT):
        return "word"
    if p.endswith(EXCEL_EXT):
        return "excel"
    if p.endswith(PPT_EXT):
        return "powerpoint"
    return "other"


# ---- paper sizes: name -> (Windows DMPAPER code, width mm, height mm) ----
PAPERS = {
    "A4": (9, 210.0, 297.0),
    "A3": (8, 297.0, 420.0),
    "A5": (11, 148.0, 210.0),
    "Letter": (1, 215.9, 279.4),
    "Legal": (5, 215.9, 355.6),
}
DMPAPER_TO_NAME = {v[0]: k for k, v in PAPERS.items()}
PAPER_ORDER = list(PAPERS)

AUTO = "Auto (from file)"
PRINTER_SETTING = "Printer setting"

PAPER_CHOICES = [AUTO, PRINTER_SETTING] + list(PAPERS)
ORIENT_CHOICES = [AUTO, "Portrait", "Landscape"]
SIDES = {PRINTER_SETTING: None, "Print one sided": 1,
         "Both sides - long edge": 2, "Both sides - short edge": 3}
COLORS = {PRINTER_SETTING: None, "Color": 2, "Black & white": 1}
SCALING = ["Fit to page", "Actual size", "Shrink oversized pages", "Custom %"]
PER_SHEET = ["1", "2", "4", "6", "9", "16"]
QUALITY = ["150", "300", "600"]

# Settings that can be set per file (or by a rule)
PER_FILE_KEYS = ["pages", "copies", "paper", "orientation", "sides", "color",
                 "scaling", "custom_pct", "per_sheet"]

FIELD_SPECS = {  # key: (label, kind, options)
    "pages": ("Pages", "entry", ["All", "1", "1-2", "2-"]),
    "copies": ("Copies", "entry", ["1", "2", "3", "5"]),
    "paper": ("Paper size", "combo", PAPER_CHOICES),
    "orientation": ("Orientation", "combo", ORIENT_CHOICES),
    "sides": ("Sides", "combo", list(SIDES)),
    "color": ("Color", "combo", list(COLORS)),
    "scaling": ("Scaling", "combo", SCALING),
    "custom_pct": ("Custom %", "entry", ["50", "75", "100", "125", "150"]),
    "per_sheet": ("Pages per sheet", "combo", PER_SHEET),
}

DEFAULTS = {
    # per-file defaults
    "pages": "All",
    "copies": 1,
    "paper": AUTO,
    "orientation": AUTO,
    "sides": PRINTER_SETTING,
    "color": PRINTER_SETTING,
    "scaling": "Fit to page",
    "custom_pct": 100,
    "per_sheet": "1",
    # print-run (global) settings
    "printer": "",
    "collate": True,
    "margin_mm": 0,
    "quality": "300",
    "reverse": False,
    "excel_fit_width": True,
    "group_by_paper": False,
    "pause_between_groups": False,
}


def parse_range(text, total):
    """'All' / '' / '1-3, 5, 8-' -> zero-based page indexes. Raises ValueError if invalid."""
    t = (str(text) if text is not None else "").strip().lower()
    if t in ("", "all"):
        return list(range(total))
    pages = []
    for part in t.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a = int(a) if a else 1
            b = int(b) if b else total
            if a > b:
                raise ValueError(part)
            pages.extend(range(a, b + 1))
        else:
            pages.append(int(part))
    return [p - 1 for p in pages if 1 <= p <= total]


def detect_paper(w_pt, h_pt, tol_mm=5.0):
    """Match a page size (points) to a known paper name, else None."""
    a, b = sorted((w_pt * 25.4 / 72, h_pt * 25.4 / 72))
    for name, (_, pw, ph) in PAPERS.items():
        if abs(a - pw) <= tol_mm and abs(b - ph) <= tol_mm:
            return name
    return None
