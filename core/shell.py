"""
Windows integration: taskbar identity, app icon and desktop / Start Menu shortcuts.

Logo workflow:
  * Put your final logo (square PNG, ideally 1024x1024) at assets/logo.png
  * On next start the app rebuilds assets/lapicida.ico from it automatically.
  * If no logo.png exists, a placeholder stone-tablet logo is drawn.
"""
import ctypes
import os
import sys

from PIL import Image, ImageDraw, ImageFont, ImageFilter

from .common import APP_ID, APP_NAME, APP_SUBTITLE, ASSETS_DIR, MAIN_SCRIPT, BASE_DIR

LOGO_PNG = os.path.join(ASSETS_DIR, "logo.png")
ICON_ICO = os.path.join(ASSETS_DIR, "lapicida.ico")
ICON_SIZES = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64),
              (128, 128), (256, 256)]


def set_taskbar_identity():
    """Gives the app its own taskbar button/icon instead of the Python one."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def _font(size, bold=True):
    for name in (["georgiab.ttf", "timesbd.ttf", "seguisb.ttf", "DejaVuSerif-Bold.ttf"] if bold
                 else ["georgia.ttf", "times.ttf", "segoeui.ttf", "DejaVuSerif.ttf"]):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def draw_placeholder_logo(path, size=1024):
    """Carved stone tablet with a Roman 'L' and a mason's chisel (until the Stitch logo is ready)."""
    S = size
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = S // 16
    # stone block
    d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=S // 9, fill=(84, 78, 70, 255))
    d.rounded_rectangle([pad + S // 40, pad + S // 40, S - pad - S // 40, S - pad - S // 40],
                        radius=S // 10, outline=(196, 182, 156, 255), width=S // 60)
    # carved Roman L (shadow + light edge = engraved look)
    f = _font(int(S * 0.62))
    text = "L"
    bbox = d.textbbox((0, 0), text, font=f)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (S - tw) // 2 - bbox[0] - S // 14
    y = (S - th) // 2 - bbox[1] - S // 30
    d.text((x - S // 120, y - S // 120), text, font=f, fill=(40, 36, 32, 255))
    d.text((x + S // 120, y + S // 120), text, font=f, fill=(222, 208, 180, 255))
    d.text((x, y), text, font=f, fill=(150, 138, 118, 255))
    # chisel (blade + wooden handle), diagonal bottom-right
    ch = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cd = ImageDraw.Draw(ch)
    cx, cy = S // 2, S // 2
    cd.rectangle([cx - S // 40, cy - S // 4, cx + S // 40, cy + S // 30], fill=(205, 205, 210, 255))
    cd.polygon([(cx - S // 40, cy + S // 30), (cx + S // 40, cy + S // 30), (cx, cy + S // 12)],
               fill=(225, 225, 230, 255))
    cd.rounded_rectangle([cx - S // 26, cy - S // 2.4, cx + S // 26, cy - S // 4],
                         radius=S // 60, fill=(140, 86, 44, 255))
    ch = ch.rotate(-38, resample=Image.BICUBIC, center=(cx, cy))
    ch = ch.transform(ch.size, Image.AFFINE, (1, 0, -S * 0.12, 0, 1, -S * 0.06))
    shadow = ch.split()[-1].filter(ImageFilter.GaussianBlur(S // 80))
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 120))
    img.paste(sh, (S // 90, S // 90), shadow)
    img.alpha_composite(ch)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path)


def ensure_icon():
    """Returns the .ico path, rebuilding it from assets/logo.png when the logo changed."""
    os.makedirs(ASSETS_DIR, exist_ok=True)
    if not os.path.isfile(LOGO_PNG):
        draw_placeholder_logo(LOGO_PNG)
    if (not os.path.isfile(ICON_ICO)) or os.path.getmtime(LOGO_PNG) > os.path.getmtime(ICON_ICO):
        with Image.open(LOGO_PNG) as im:
            im = im.convert("RGBA")
            side = max(im.size)
            sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
            sq.save(ICON_ICO, sizes=ICON_SIZES)
    return ICON_ICO


def _launch_target():
    """(target exe, arguments) — runs the script with pythonw so no console window appears."""
    if getattr(sys, "frozen", False):
        return sys.executable, ""
    exe_dir = os.path.dirname(sys.executable)
    pyw = os.path.join(exe_dir, "pythonw.exe")
    return (pyw if os.path.isfile(pyw) else sys.executable), f'"{MAIN_SCRIPT}"'


def _special_folder(csidl):
    from win32com.shell import shell
    return shell.SHGetFolderPath(0, csidl, None, 0)


def shortcut_paths():
    from win32com.shell import shellcon
    name = f"{APP_NAME} {APP_SUBTITLE}.lnk"
    return (os.path.join(_special_folder(shellcon.CSIDL_DESKTOPDIRECTORY), name),
            os.path.join(_special_folder(shellcon.CSIDL_PROGRAMS), name))


def shortcut_exists():
    try:
        return os.path.isfile(shortcut_paths()[0])
    except Exception:
        return False


def create_shortcuts(desktop=True, start_menu=True):
    """Creates .lnk shortcuts carrying the app icon AND the taskbar ID,
    so a pinned taskbar icon groups with the running window."""
    import pythoncom
    from win32com.shell import shell
    from win32com.propsys import propsys, pscon

    ico = ensure_icon()
    target, args = _launch_target()
    desk, start = shortcut_paths()
    made = []
    for path, want in ((desk, desktop), (start, start_menu)):
        if not want:
            continue
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                          pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        link.SetPath(target)
        link.SetArguments(args)
        link.SetWorkingDirectory(BASE_DIR)
        link.SetIconLocation(ico, 0)
        link.SetDescription(f"{APP_NAME} — {APP_SUBTITLE}")
        try:  # taskbar ID on the shortcut, so a pinned icon groups with the running window
            store = link.QueryInterface(propsys.IID_IPropertyStore)
            store.SetValue(pscon.PKEY_AppUserModel_ID,
                           propsys.PROPVARIANTType(APP_ID, pythoncom.VT_LPWSTR))
            store.Commit()
        except Exception:
            pass
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(path, 0)
        made.append(path)
    return made
