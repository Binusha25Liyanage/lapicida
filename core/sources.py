"""
Documents: reading PDFs / images, converting Office files, and auto-detecting
paper size, orientation and page count.
"""
import os
import tempfile
import threading
import uuid

import pypdfium2 as pdfium
from PIL import Image

from .common import OFFICE_KINDS, kind_of, parse_range, detect_paper

# pdfium is not thread-safe: every pdfium call goes through this lock
PDFIUM_LOCK = threading.RLock()

_convert_lock = threading.Lock()
_convert_cache = {}  # (path, mtime, fit_width) -> temp pdf


def office_to_pdf(path, kind, excel_fit_width=True):
    """Convert a Word/Excel/PowerPoint file to a temp PDF with installed Office."""
    import pythoncom
    import win32com.client

    out = os.path.join(tempfile.gettempdir(), f"lapicida_{uuid.uuid4().hex}.pdf")
    pythoncom.CoInitialize()
    try:
        if kind == "word":
            app = win32com.client.DispatchEx("Word.Application")
            app.Visible = False
            app.DisplayAlerts = 0
            try:
                doc = app.Documents.Open(path, ReadOnly=True, AddToRecentFiles=False,
                                         ConfirmConversions=False)
                doc.ExportAsFixedFormat(out, 17)  # wdExportFormatPDF
                doc.Close(False)
            finally:
                app.Quit()
        elif kind == "excel":
            app = win32com.client.DispatchEx("Excel.Application")
            app.Visible = False
            app.DisplayAlerts = False
            try:
                wb = app.Workbooks.Open(path, ReadOnly=True)
                if excel_fit_width:
                    try:
                        app.PrintCommunication = False
                    except Exception:
                        pass
                    for ws in wb.Worksheets:
                        try:
                            ur = ws.UsedRange
                            ps = ws.PageSetup
                            if ur.Width > ur.Height:
                                ps.Orientation = 2  # xlLandscape for wide tables
                            ps.Zoom = False
                            ps.FitToPagesWide = 1  # all columns on one page width
                            ps.FitToPagesTall = False
                        except Exception:
                            pass
                    try:
                        app.PrintCommunication = True
                    except Exception:
                        pass
                wb.ExportAsFixedFormat(0, out)  # xlTypePDF
                wb.Close(False)
            finally:
                app.Quit()
        elif kind == "powerpoint":
            app = win32com.client.DispatchEx("PowerPoint.Application")
            try:
                pres = app.Presentations.Open(path, ReadOnly=True, WithWindow=False)
                pres.SaveAs(out, 32)  # ppSaveAsPDF
                pres.Close()
            finally:
                app.Quit()
        else:
            raise ValueError("Unsupported file type")
    finally:
        pythoncom.CoUninitialize()
    return out


def convert_cached(path, kind, excel_fit_width=True):
    key = (path, os.path.getmtime(path), bool(excel_fit_width) if kind == "excel" else None)
    with _convert_lock:
        hit = _convert_cache.get(key)
        if hit and os.path.isfile(hit):
            return hit
        out = office_to_pdf(path, kind, excel_fit_width)
        _convert_cache[key] = out
        return out


def cleanup_temp():
    for p in list(_convert_cache.values()):
        try:
            os.remove(p)
        except OSError:
            pass
    _convert_cache.clear()


def _flatten(im):
    if im.mode in ("RGB", "L"):
        return im.copy()
    if im.mode in ("RGBA", "LA", "P", "PA"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


class Document:
    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)
        self.kind = kind_of(path)
        self.pdf_path = path if self.kind == "pdf" else None
        self.page_count = None
        self.detected_paper = None
        self.detected_orient = None
        self.info = "Not analysed"
        self.loaded = False        # page info known
        self.error = None
        self.convert_error = None

    @property
    def is_office(self):
        return self.kind in OFFICE_KINDS

    @property
    def needs_conversion(self):
        return self.is_office and self.pdf_path is None

    def load(self, convert=False, excel_fit_width=True):
        """Analyse the file. Office files are only analysed when convert=True (slow)."""
        self.error = None
        try:
            if self.is_office:
                if not convert:
                    self.info = f"{self.kind.title()} file — detected at preview/print"
                    return
                self.pdf_path = convert_cached(self.path, self.kind, excel_fit_width)
            if self.kind == "image":
                self._load_image()
            else:
                self._load_pdf(self.pdf_path)
            self.loaded = True
        except Exception as e:
            self.error = str(e)
            if self.is_office:
                self.convert_error = str(e)
            self.info = f"Error: {e}"
            raise

    def _load_pdf(self, p):
        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(p)
            try:
                n = len(pdf)
                sizes = []
                for i in range(min(n, 60)):
                    pg = pdf[i]
                    sizes.append(pg.get_size())
                    pg.close()
            finally:
                pdf.close()
        self.page_count = n
        self._detect(sizes)

    def _load_image(self):
        with Image.open(self.path) as im:
            w, h = im.size
            dpi = self._img_dpi(im)
        self.page_count = 1
        self._detect([(w / dpi * 72, h / dpi * 72)])

    @staticmethod
    def _img_dpi(im):
        d = im.info.get("dpi")
        try:
            v = float(d[0])
            if 30 <= v <= 1200:
                return v
        except Exception:
            pass
        return 96.0

    def _detect(self, sizes):
        if not sizes:
            self.info = "Empty"
            return
        self.detected_paper = detect_paper(*sizes[0]) if self.kind != "image" else None
        land = sum(1 for w, h in sizes if w > h)
        self.detected_orient = "Landscape" if land > len(sizes) / 2 else "Portrait"
        mixed = 0 < land < len(sizes)
        bits = [f"{self.page_count} page{'s' if self.page_count != 1 else ''}"]
        if self.kind != "image":
            bits.append(self.detected_paper or "custom size")
        bits.append(self.detected_orient + (" (mixed)" if mixed else ""))
        self.info = " · ".join(bits)

    # ---- pages -> (PIL image, source dpi) ----
    def pages(self, dpi, page_range, reverse=False):
        if self.kind == "image":
            if not parse_range(page_range, 1):
                return
            with Image.open(self.path) as im:
                src = self._img_dpi(im)
                img = _flatten(im)
            yield img, src
            return

        if self.pdf_path is None:
            raise RuntimeError("Document has not been converted yet")
        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(self.pdf_path)
            n = len(pdf)
        try:
            idx = parse_range(page_range, n)
            if reverse:
                idx = idx[::-1]
            for i in idx:
                with PDFIUM_LOCK:
                    pg = pdf[i]
                    img = pg.render(scale=dpi / 72).to_pil()
                    pg.close()
                yield img, dpi
        finally:
            with PDFIUM_LOCK:
                pdf.close()
