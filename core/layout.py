"""
Sheet composer: turns document pages into finished sheet images.
Used by BOTH printing and preview, so the preview is exactly what prints.
"""
from PIL import Image

from .common import AUTO, PRINTER_SETTING


def mm_to_px(mm, dpi):
    return int(round(float(mm) / 25.4 * dpi))


def best_grid(n, W, H, iw, ih, allow_rotate):
    """Pick cols x rows for n pages per sheet that gives the biggest pages."""
    best, best_scale = (1, n), -1
    for cols in range(1, n + 1):
        if n % cols:
            continue
        rows = n // cols
        cw, ch = W / cols, H / rows
        scale = min(cw / iw, ch / ih)
        if allow_rotate:
            scale = max(scale, min(cw / ih, ch / iw))
        if scale > best_scale:
            best, best_scale = (cols, rows), scale
    return best


def resolve(eff, doc):
    """Turn 'Auto' choices into real values for this document.
    Adds: paper_res (paper name or None = printer's paper), orient_res ('Portrait'/'Landscape')."""
    r = dict(eff)
    paper = eff.get("paper", AUTO)
    if paper == AUTO:
        paper = doc.detected_paper
    elif paper == PRINTER_SETTING:
        paper = None
    r["paper_res"] = paper

    o = eff.get("orientation", AUTO)
    if o == AUTO:
        o = doc.detected_orient or "Portrait"
        if str(eff.get("per_sheet", "1")) == "2":  # 2-up: flip the sheet like Word does
            o = "Landscape" if o == "Portrait" else "Portrait"
    r["orient_res"] = o
    return r


def summary(r):
    scale = r["scaling"] + (f" {r['custom_pct']}" if r["scaling"] == "Custom %" else "")
    parts = [r.get("paper_res") or "Printer paper", r["orient_res"], scale]
    if str(r["per_sheet"]) != "1":
        parts.append(f"{r['per_sheet']}/sheet")
    if r["color"] != PRINTER_SETTING:
        parts.append(r["color"])
    if r["sides"] != PRINTER_SETTING:
        parts.append(r["sides"])
    parts.append(f"{r['copies']} cop{'y' if int(r['copies']) == 1 else 'ies'}")
    if str(r["pages"]).strip().lower() not in ("", "all"):
        parts.append(f"pages {r['pages']}")
    return " · ".join(parts)


def _place(img, src_dpi, cell_w, cell_h, dpi, r, n_up):
    if r["color"] == "Black & white":
        img = img.convert("L")
    elif img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    iw, ih = img.size

    # Auto: rotate a page that doesn't match the cell shape (mixed portrait/landscape files)
    if r.get("orientation") == AUTO and (iw > ih) != (cell_w > cell_h) \
            and abs(iw - ih) > 0.03 * max(iw, ih):
        img = img.transpose(Image.ROTATE_90)
        iw, ih = ih, iw

    fit = min(cell_w / iw, cell_h / ih)
    natural = dpi / float(src_dpi)  # 100 %
    mode = r["scaling"]
    if mode == "Fit to page":
        ratio = fit
    elif mode == "Actual size":
        ratio = natural
    elif mode == "Shrink oversized pages":
        ratio = min(natural, fit)
    else:
        ratio = natural * max(1, int(r.get("custom_pct", 100))) / 100
    if n_up > 1:
        ratio = min(ratio, fit)
    size = (max(1, int(iw * ratio)), max(1, int(ih * ratio)))
    if size != (iw, ih):
        img = img.resize(size, Image.LANCZOS, reducing_gap=3.0)
    return img


def make_sheets(doc, r, canvas_w, canvas_h, dpi, margin_px, stop_event=None):
    """Yield finished sheet images (canvas_w x canvas_h pixels at `dpi`)."""
    n = max(1, int(r["per_sheet"]))
    m = margin_px
    W, H = max(10, canvas_w - 2 * m), max(10, canvas_h - 2 * m)
    gap = mm_to_px(3, dpi) if n > 1 else 0
    mode = "L" if r["color"] == "Black & white" else "RGB"

    def compose(items):
        sheet = Image.new(mode, (canvas_w, canvas_h), "white")
        iw, ih = items[0][0].size
        cols, rows = best_grid(n, W, H, iw, ih, r.get("orientation") == AUTO)
        cw = (W - gap * (cols - 1)) / cols
        ch = (H - gap * (rows - 1)) / rows
        for k, (img, sd) in enumerate(items):
            rr, cc = divmod(k, cols)
            p = _place(img, sd, cw, ch, dpi, r, n)
            if p.mode != mode:
                p = p.convert(mode)
            x = int(m + cc * (cw + gap) + (cw - p.width) / 2)
            y = int(m + rr * (ch + gap) + (ch - p.height) / 2)
            sheet.paste(p, (x, y))
        return sheet

    batch = []
    for item in doc.pages(dpi, r["pages"], r.get("reverse", False)):
        if stop_event is not None and stop_event.is_set():
            return
        batch.append(item)
        if len(batch) == n:
            yield compose(batch)
            batch = []
    if batch:
        yield compose(batch)
