"""Printer access: status checks, DEVMODE (driver settings) and the print job itself."""
import re
import subprocess

import pywintypes
import win32con
import win32gui
import win32print
import win32serviceutil
import win32ui
from PIL import ImageWin

from .common import (INFO, OK, WARN, ERROR, STEP, CREATE_NO_WINDOW, PAPERS, SIDES, COLORS,
                     DMPAPER_TO_NAME)
from .layout import make_sheets, mm_to_px

HORZRES, VERTRES, LOGPIXELSX = 8, 10, 88
DC_PAPERS = 2

PRINTER_STATUS = {
    0x1: "Paused", 0x2: "Error", 0x4: "Pending deletion", 0x8: "Paper jam",
    0x10: "Out of paper", 0x20: "Manual feed", 0x40: "Paper problem", 0x80: "Offline",
    0x100: "I/O active", 0x200: "Busy", 0x400: "Printing", 0x800: "Output bin full",
    0x1000: "Not available", 0x2000: "Waiting", 0x4000: "Processing",
    0x8000: "Initializing", 0x10000: "Warming up", 0x20000: "Toner low",
    0x40000: "No toner", 0x80000: "Page punt", 0x100000: "User intervention required",
    0x200000: "Out of memory", 0x400000: "Door open", 0x800000: "Server unknown",
    0x1000000: "Power save",
}
PRINTER_BAD = (0x1 | 0x2 | 0x8 | 0x10 | 0x40 | 0x80 | 0x800 | 0x1000 | 0x40000 |
               0x100000 | 0x400000 | 0x800000)
ATTR_WORK_OFFLINE = 0x400

JOB_STATUS = {
    0x1: "Paused", 0x2: "Error", 0x4: "Deleting", 0x8: "Spooling", 0x10: "Printing",
    0x20: "Printer offline", 0x40: "Out of paper", 0x80: "Printed", 0x100: "Deleted",
    0x200: "Blocked", 0x400: "User intervention required", 0x800: "Restarting",
    0x1000: "Complete", 0x2000: "Retained",
}
JOB_BAD = 0x1 | 0x2 | 0x20 | 0x40 | 0x200 | 0x400
JOB_DONE = 0x80 | 0x1000


class PrinterConnectionError(Exception):
    pass


class Cancelled(Exception):
    pass


# ---------------- basic queries ----------------
def flags_text(value, table, empty="Ready"):
    return ", ".join(t for bit, t in table.items() if value & bit) or empty


def list_printers():
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    return [p[2] for p in win32print.EnumPrinters(flags)]


def default_printer():
    try:
        return win32print.GetDefaultPrinter()
    except Exception:
        return ""


def spooler_running():
    try:
        return win32serviceutil.QueryServiceStatus("Spooler")[1] == 4
    except Exception:
        return None


def printer_info(printer):
    h = win32print.OpenPrinter(printer)
    try:
        return win32print.GetPrinter(h, 2)
    finally:
        win32print.ClosePrinter(h)


def supported_papers(printer):
    try:
        port = printer_info(printer).get("pPortName") or ""
        return set(win32print.DeviceCapabilities(printer, port, DC_PAPERS))
    except Exception:
        return None


def ping(host):
    try:
        r = subprocess.run(["ping", "-n", "1", "-w", "1500", host], capture_output=True,
                           text=True, creationflags=CREATE_NO_WINDOW, timeout=5)
        return r.returncode == 0 and "TTL=" in r.stdout.upper()
    except Exception:
        return False


def check_printer(printer, log):
    """Full connection check. Logs everything; returns True if printing should work."""
    log(STEP, f"Checking printer '{printer}'")
    sp = spooler_running()
    if sp is False:
        log(ERROR, "Windows 'Print Spooler' service is NOT running. "
                   "Start it: Win+R → services.msc → Print Spooler → Start.")
        return False
    if sp:
        log(OK, "Print Spooler service is running")

    try:
        info = printer_info(printer)
    except Exception as e:
        if getattr(e, "winerror", None) == 1801:
            log(ERROR, f"No printer named '{printer}' exists right now (removed, renamed or re-detected).")
            log(INFO, "Printers Windows has now: " + " | ".join(list_printers()))
        else:
            log(ERROR, f"Cannot connect to the printer driver: {e}")
        return False

    port = info.get("pPortName") or ""
    log(INFO, f"Driver: {info.get('pDriverName')} | Port: {port} | "
              f"Jobs waiting in queue: {info.get('cJobs', 0)}")
    ok = True
    if info.get("Attributes", 0) & ATTR_WORK_OFFLINE:
        log(ERROR, "Printer is set to 'Use Printer Offline'. Open Print Queue → Printer menu → "
                   "untick 'Use Printer Offline'.")
        ok = False
    st = info.get("Status", 0)
    if st & PRINTER_BAD:
        log(ERROR, f"Printer reports: {flags_text(st, PRINTER_STATUS)}")
        ok = False
    else:
        log(OK, f"Printer reports: {flags_text(st, PRINTER_STATUS)}")

    ip = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", port)
    if ip:
        if ping(ip.group(1)):
            log(OK, f"Network printer at {ip.group(1)} is reachable (ping OK)")
        else:
            log(ERROR, f"Network printer at {ip.group(1)} does NOT respond to ping.")
            ok = False
    elif port.upper().startswith("WSD"):
        log(WARN, "WSD network port: Windows may show 'Ready' even when the printer is off.")
    elif port.upper().startswith("USB"):
        log(INFO, "USB printer: make sure the cable is connected and the printer is on.")

    if info.get("cJobs", 0) > 0:
        log(WARN, f"{info['cJobs']} old job(s) waiting in the queue — a stuck job blocks new ones. "
                  "Use 'Open Print Queue' to cancel them.")
    log(OK if ok else ERROR, "Printer check passed ✔" if ok else "Printer check found problems ✖")
    return ok


# ---------------- DEVMODE (driver settings) ----------------
def fresh_devmode(printer):
    h = win32print.OpenPrinter(printer)
    try:
        return win32print.GetPrinter(h, 2)["pDevMode"]
    finally:
        win32print.ClosePrinter(h)


def copy_devmode(printer, base):
    """New driver-validated DEVMODE for `printer`, initialised from `base`."""
    new = fresh_devmode(printer)
    if base is None or new is None:
        return new
    h = win32print.OpenPrinter(printer)
    try:
        win32print.DocumentProperties(0, h, printer, new, base,
                                      win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER)
    finally:
        win32print.ClosePrinter(h)
    return new


def devmode_paper_name(dm):
    try:
        return DMPAPER_TO_NAME.get(dm.PaperSize)
    except Exception:
        return None


def apply_overrides(dm, r):
    """r = resolved settings (see layout.resolve)."""
    if dm is None:
        return
    if r.get("paper_res"):
        dm.PaperSize = PAPERS[r["paper_res"]][0]
        dm.Fields |= win32con.DM_PAPERSIZE
    if r.get("orient_res"):
        dm.Orientation = (win32con.DMORIENT_LANDSCAPE if r["orient_res"] == "Landscape"
                          else win32con.DMORIENT_PORTRAIT)
        dm.Fields |= win32con.DM_ORIENTATION
    duplex = SIDES.get(r.get("sides"))
    if duplex:
        dm.Duplex = duplex
        dm.Fields |= win32con.DM_DUPLEX
    color = COLORS.get(r.get("color"))
    if color:
        dm.Color = color
        dm.Fields |= win32con.DM_COLOR
    dm.Copies = 1  # copies are done by the app so collate works on every printer
    dm.Fields |= win32con.DM_COPIES


# ---------------- job ----------------
def find_job_id(printer, doc_name):
    try:
        h = win32print.OpenPrinter(printer)
        try:
            jobs = win32print.EnumJobs(h, 0, 999, 1)
        finally:
            win32print.ClosePrinter(h)
        ids = [j["JobId"] for j in jobs if j.get("pDocument") == doc_name]
        return max(ids) if ids else None
    except Exception:
        return None


def open_printer_dc(printer, devmode, log):
    log(INFO, "Connecting to printer driver…")
    try:
        return win32gui.CreateDC("WINSPOOL", printer, devmode)
    except pywintypes.error as e:
        if devmode is None:
            raise PrinterConnectionError(f"{e.winerror}: {e.strerror}") from e
        log(WARN, f"Driver refused these settings ({e.winerror}: {e.strerror}). "
                  "Retrying with the printer's default settings…")
    try:
        return win32gui.CreateDC("WINSPOOL", printer, None)
    except pywintypes.error as e:
        raise PrinterConnectionError(f"{e.winerror}: {e.strerror}") from e


def print_job(job_name, printer, devmode, r, doc, log, stop_event):
    """Prints one document as one Windows job. Returns (job_id, sheet_count)."""
    hdc = open_printer_dc(printer, devmode, log)
    dc = win32ui.CreateDCFromHandle(hdc)
    started = False
    sheet_no = 0
    try:
        pw, ph = dc.GetDeviceCaps(HORZRES), dc.GetDeviceCaps(VERTRES)
        ddpi = dc.GetDeviceCaps(LOGPIXELSX)
        cdpi = min(int(r["quality"]), ddpi)
        cw, ch = max(1, round(pw * cdpi / ddpi)), max(1, round(ph * cdpi / ddpi))
        margin = mm_to_px(r.get("margin_mm", 0), cdpi)
        landscape = pw > ph
        log(OK, f"Printer connected — printable area {pw}×{ph} px @ {ddpi} dpi "
                f"({'landscape' if landscape else 'portrait'})")
        if r.get("orient_res") and landscape != (r["orient_res"] == "Landscape"):
            log(WARN, f"Driver did not switch to {r['orient_res']} — pages are fitted to the paper anyway")
        duplex = devmode is not None and getattr(devmode, "Duplex", 1) in (2, 3)

        def out(sheet):
            nonlocal sheet_no
            if stop_event.is_set():
                raise Cancelled()
            dc.StartPage()
            ImageWin.Dib(sheet).draw(dc.GetHandleOutput(), (0, 0, pw, ph))
            dc.EndPage()
            sheet_no += 1
            log(INFO, f"Sheet {sheet_no} sent to print queue")

        def blank():
            nonlocal sheet_no
            dc.StartPage()
            dc.EndPage()
            sheet_no += 1
            log(INFO, f"Blank sheet {sheet_no} added (duplex copy separator)")

        job_id = dc.StartDoc(job_name)
        started = True
        if not isinstance(job_id, int) or job_id <= 0:
            job_id = None
        log(INFO, f"Print job started{f' (job #{job_id})' if job_id else ''}")

        copies = max(1, int(r["copies"]))
        if r.get("collate", True):
            for c in range(copies):
                count = 0
                for sheet in make_sheets(doc, r, cw, ch, cdpi, margin, stop_event):
                    out(sheet)
                    count += 1
                if duplex and count % 2 == 1 and c < copies - 1:
                    blank()
        else:
            for sheet in make_sheets(doc, r, cw, ch, cdpi, margin, stop_event):
                for _ in range(copies):
                    out(sheet)
        if stop_event.is_set():
            raise Cancelled()

        dc.EndDoc()
        started = False
        if sheet_no == 0:
            log(WARN, "Nothing was printed — check the Pages setting")
        return job_id or find_job_id(printer, job_name), sheet_no
    finally:
        if started:
            log(WARN, "Job aborted — cancelling it in the print queue")
            try:
                dc.AbortDoc()
            except Exception:
                pass
        dc.DeleteDC()
