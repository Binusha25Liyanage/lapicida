"""
LAPICIDA — Batch Print
Print many files at once, each with its own settings, with preview and a full activity log.

Run:       python lapicida.py            (or the desktop shortcut)
Debug:     python lapicida.py --debug    (opens WebView dev tools)
Requires:  pip install -r requirements.txt
"""
import os
import sys
import traceback
from datetime import datetime

from core.common import APP_NAME, APP_SUBTITLE, BASE_DIR, LOG_DIR


def crash(text):
    """pythonw has no console — make start-up errors visible."""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, "crash.log"), "a", encoding="utf-8") as f:
            f.write(f"\n==== {datetime.now()} ====\n{text}\n")
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            0, f"{APP_NAME} could not start:\n\n{text[-1500:]}\n\nDetails: {LOG_DIR}\\crash.log",
            f"{APP_NAME} — error", 0x10)
    except Exception:
        print(text)


def main():
    os.chdir(BASE_DIR)
    import webview
    from core import shell, printing
    from app.bridge import Bridge

    shell.set_taskbar_identity()          # own taskbar button + icon (before any window)
    ico = shell.ensure_icon()             # rebuilds the .ico when assets/logo.png changes

    bridge = Bridge(printing)
    window = webview.create_window(
        f"{APP_NAME} — {APP_SUBTITLE}", "web/index.html", js_api=bridge,
        width=1440, height=900, min_size=(1180, 720), background_color="#E9E2D4")
    bridge.attach(window)

    def on_closing():
        if bridge._printing:
            return window.create_confirmation_dialog(APP_NAME, "Printing is in progress. Quit anyway?")
        return True

    window.events.closing += on_closing
    window.events.closed += bridge.shutdown
    webview.start(http_server=True, debug="--debug" in sys.argv, icon=ico)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        crash(traceback.format_exc())
