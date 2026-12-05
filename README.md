# LAPICIDA — Batch Print

*Lapicida* (Latin): a stone-cutter, a stonemason. Every file is cut to its own paper, orientation and copies.

Prints many files at once, and each file can have its own settings. It includes a print preview, filename rules, grouping by paper size and a full activity log.
The UI is built from the Stitch design (pywebview + HTML), and the print engine is Python.

## Setup (Python 3.12 recommended)
pywebview needs *pythonnet*, which may not support Python 3.14 yet, so use 3.12:
```
cd "D:\projects\Project L A P I C I D A\lapicida"
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python lapicida.py
```
`python lapicida.py --debug` opens the WebView dev tools (F12) for UI debugging.

On first start the app offers to create a **desktop + Start Menu shortcut**. You can also use *Create Desktop Shortcut* in the settings panel, or run `.venv\Scripts\python create_shortcut.py`.
To pin it to the taskbar: right-click the desktop icon → *Show more options* → *Pin to taskbar*.
The shortcut runs `lapicida.py` from this folder, so after an update just reopen the app.

## Structure
```
lapicida.py            entry — opens the pywebview window
app/bridge.py          JS <-> Python API (files, settings, rules, preview, print run, job monitor)
core/common.py         constants, paper sizes, defaults
core/sources.py        PDF / image reading, Office -> PDF conversion, auto-detection
core/layout.py         sheet composer (shared by preview and printing = WYSIWYG)
core/printing.py       printer checks, driver settings (DEVMODE), print job
core/rules.py          filename rules
core/shell.py          icon, taskbar identity, shortcuts
web/index.html         UI (Stitch "Stonemason Workshop" design)
web/js/app.js          UI logic
web/css/app.css        compiled Tailwind CSS (offline)
web/fonts, web/vendor  bundled Cinzel / Inter / JetBrains Mono fonts + Lucide icons (no internet needed)
web/src/               Tailwind source + config (to rebuild the CSS)
assets/                logo.png (app icon art), lapicida.ico, emblem source
docs/                  Stitch prompts + design system
```

## Changing the UI styling
`web/css/app.css` is pre-built. After you add **new** Tailwind classes in `index.html` or `app.js`, rebuild it (needs Node.js):
```
cd web\src
npm install
npm run build        (or: npm run watch while editing)
```

## Logo / icon
`assets/logo.png` is the app icon art. If you replace it, the app rebuilds `assets/lapicida.ico` on its next start.
The emblem in the top bar and splash screen is `web/img/emblem.png`.
Windows caches icons, so if the old icon still shows, run `create_shortcut.py` again.

## Data
Settings, rules and daily logs are stored in `%APPDATA%\Lapicida\`.
