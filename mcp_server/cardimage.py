"""Pictures with words in Telugu, Hindi and English: today's menu card for a WhatsApp group.

Indic letters join and reorder (a conjunct is several letters drawn as one shape), so text is shaped
by HarfBuzz and each glyph drawn by FreeType onto a Pillow image. A run of text uses the first font
that has its letters, so "Avakaya · ₹400 / కిలో" draws in one line with the right shapes.

Fonts come from the machine: MENU_FONT_REGULAR and MENU_FONT_BOLD (path, or path#index for a
collection), else Noto Sans (the server image installs it), else Nirmala UI on Windows.
"""
from __future__ import annotations

import io
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

W, H = 1080, 1350
NEELAM, HALDI, HALDI_INK, WHITE, INK, INK2, MIST = (29, 58, 138), (255, 194, 26), (94, 65, 0), (255, 255, 255), (26, 22, 17), (86, 78, 69), (230, 236, 250)

NOTO = "/usr/share/fonts/truetype/noto/"
CANDIDATES = {
    "regular": [NOTO + "NotoSans-Regular.ttf", NOTO + "NotoSansTelugu-Regular.ttf", NOTO + "NotoSansDevanagari-Regular.ttf",
                r"C:\Windows\Fonts\Nirmala.ttc#0", r"C:\Windows\Fonts\segoeui.ttf"],
    "bold": [NOTO + "NotoSans-Bold.ttf", NOTO + "NotoSansTelugu-Bold.ttf", NOTO + "NotoSansDevanagari-Bold.ttf",
             r"C:\Windows\Fonts\Nirmala.ttc#1", r"C:\Windows\Fonts\segoeuib.ttf"],
}


class NoFont(RuntimeError):
    """No font on this machine can draw the card."""


@dataclass(frozen=True)
class FontFile:
    path: str
    index: int


def _parse(spec: str) -> FontFile:
    path, _, index = spec.partition("#")
    return FontFile(path, int(index or 0))


@lru_cache(maxsize=4)
def fonts(weight: str) -> tuple[FontFile, ...]:
    """The fonts to try, in order, for one weight."""
    own = os.environ.get(f"MENU_FONT_{weight.upper()}")
    specs = ([own] if own else []) + CANDIDATES[weight]
    found = tuple(f for f in (_parse(s) for s in specs) if Path(f.path).exists())
    if not found:
        raise NoFont("No font for the menu card. Install fonts-noto-core, or set MENU_FONT_REGULAR and MENU_FONT_BOLD.")
    return found


@lru_cache(maxsize=16)
def _ft(font: FontFile) -> Any:
    import freetype
    return freetype.Face(font.path, font.index)


@lru_cache(maxsize=16)
def _hb(font: FontFile) -> Any:
    import uharfbuzz as hb
    blob = hb.Blob(Path(font.path).read_bytes())
    face = hb.Face(blob, font.index)
    f = hb.Font(face)
    f.scale = (face.upem, face.upem)
    return f, face.upem


def _has(font: FontFile, ch: str) -> bool:
    return ch.isspace() or _ft(font).get_char_index(ord(ch)) != 0


def _runs(text: str, weight: str) -> list[tuple[FontFile, str]]:
    """Split text into runs, each drawn by the first font that has all of its letters."""
    chain = fonts(weight)
    runs: list[tuple[FontFile, str]] = []
    for ch in text:
        font = next((f for f in chain if _has(f, ch)), chain[0])
        if runs and (runs[-1][0] == font or ch.isspace()):
            runs[-1] = (runs[-1][0], runs[-1][1] + ch)
        else:
            runs.append((font, ch))
    return runs


def _shape(font: FontFile, text: str, size: float) -> list[tuple[int, float, float, float]]:
    import uharfbuzz as hb
    f, upem = _hb(font)
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(f, buf, {"kern": True, "liga": True})
    k = size / upem
    return [(i.codepoint, p.x_advance * k, p.x_offset * k, p.y_offset * k) for i, p in zip(buf.glyph_infos, buf.glyph_positions)]


def width(text: str, size: float, weight: str = "regular") -> float:
    return sum(adv for font, part in _runs(text, weight) for _, adv, _, _ in _shape(font, part, size))


def draw(img: Any, x: float, y: float, text: str, size: float, color: tuple[int, int, int], weight: str = "regular") -> float:
    """Draw one line with its top at y. Returns the width drawn."""
    import freetype
    from PIL import Image

    first = _ft(fonts(weight)[0])
    first.set_char_size(int(size * 64))
    baseline = y + first.size.ascender / 64
    pen = x
    for font, part in _runs(text, weight):
        face = _ft(font)
        face.set_char_size(int(size * 64))
        for gid, adv, dx, dy in _shape(font, part, size):
            face.load_glyph(gid, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_TARGET_LIGHT)
            g = face.glyph
            bm = g.bitmap
            if bm.width and bm.rows:
                mask = Image.frombytes("L", (bm.width, bm.rows), bytes(bm.buffer), "raw", "L", bm.pitch)
                solid = Image.new("RGB", mask.size, color)
                img.paste(solid, (round(pen + dx + g.bitmap_left), round(baseline - dy - g.bitmap_top)), mask)
            pen += adv
    return pen - x


def fit(text: str, size: float, room: float, weight: str = "regular") -> str:
    """The text, cut with an ellipsis when it is wider than the room."""
    if width(text, size, weight) <= room:
        return text
    while text and width(text + "…", size, weight) > room:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(text: str, size: float, room: float, weight: str = "regular", lines: int = 2) -> list[str]:
    out, line = [], ""
    for word in text.split():
        trial = (line + " " + word).strip()
        if width(trial, size, weight) <= room or not line:
            line = trial
        else:
            out.append(line)
            line = word
    if line:
        out.append(line)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = fit(out[-1] + " …", size, room, weight)
    return out


def menu_card(spec: dict[str, Any]) -> bytes:
    """Today's menu card as a PNG, 1080 wide and as tall as its products need, up to 1350 (the 4:5 a
    WhatsApp group shows whole).

    spec: shop, sub, day, title, items [{name, price, note}], footer_title, footer_rules, link, qr (text for the code).
    """
    from PIL import Image, ImageDraw
    import segno

    pad, footer_h, gap = 72, 230, 24
    items = list(spec.get("items") or [])[:10]
    rows = max(1, (len(items) + 1) // 2)
    top = pad + 246                                   # where the tiles start, under the shop and the heading
    tile_h = 200 if rows <= 3 else max(140, (H - top - footer_h - 2 * pad - gap * (rows - 1)) / rows)
    # As tall as the products need, never shorter than a square: a short list makes a short card.
    height = max(W, int(top + rows * tile_h + (rows - 1) * gap + 48 + footer_h + pad))
    img = Image.new("RGB", (W, height), NEELAM)
    d = ImageDraw.Draw(img)

    # The shop, and the day on a haldi pill.
    day = spec.get("day") or ""
    pill_w = width(day, 30, "bold") + 56 if day else 0
    if day:
        d.rounded_rectangle((W - pad - pill_w, pad + 4, W - pad, pad + 64), radius=30, fill=HALDI)
        draw(img, W - pad - pill_w + 28, pad + 13, day, 30, HALDI_INK, "bold")
    d.ellipse((pad, pad, pad + 84, pad + 84), fill=HALDI)
    initial = (spec.get("shop") or "?")[:1].upper()
    draw(img, pad + 42 - width(initial, 44, "bold") / 2, pad + 12, initial, 44, INK, "bold")
    name_room = W - 2 * pad - 110 - pill_w - 24
    shop = spec.get("shop") or ""
    # The shop's name is the one thing never to cut: it gets smaller first.
    size = next((z for z in (56, 48, 42, 36) if width(shop, z, "bold") <= name_room), 36)
    draw(img, pad + 110, pad - 2 + (56 - size) // 2, fit(shop, size, name_room, "bold"), size, WHITE, "bold")
    if spec.get("sub"):
        draw(img, pad + 110, pad + 74, fit(spec["sub"], 26, W - 2 * pad - 110, "regular"), 26, MIST)

    # The heading.
    y = pad + 150
    draw(img, pad, y, spec.get("title") or "", 52, HALDI, "bold")
    y += 96

    # The products, two to a row.
    cols = 2
    tile_w = (W - 2 * pad - gap) / cols
    name_size = 44 if tile_h >= 170 else 36
    price_size = 40 if tile_h >= 170 else 32
    for n, it in enumerate(items):
        cx = pad + (n % cols) * (tile_w + gap)
        cy = y + (n // cols) * (tile_h + gap)
        d.rounded_rectangle((cx, cy, cx + tile_w, cy + tile_h), radius=26, fill=(45, 72, 150))
        inner = tile_w - 56
        draw(img, cx + 28, cy + 22, fit(it.get("name") or "", name_size, inner, "bold"), name_size, WHITE, "bold")
        draw(img, cx + 28, cy + tile_h - price_size - 34 - (30 if it.get("note") else 0),
             fit(it.get("price") or "", price_size, inner, "bold"), price_size, HALDI, "bold")
        if it.get("note"):
            draw(img, cx + 28, cy + tile_h - 50, fit(it["note"], 24, inner), 24, MIST)

    # The way to order: a white strip with the rules, the link and a code to scan.
    fy = height - pad - footer_h
    d.rounded_rectangle((pad, fy, W - pad, height - pad), radius=28, fill=WHITE)
    qr_size = footer_h - 40
    code = segno.make(spec.get("qr") or spec.get("link") or "", error="m")
    buf = io.BytesIO()
    code.save(buf, kind="png", scale=8, border=1, dark="#1A1611")
    qr = Image.open(io.BytesIO(buf.getvalue())).convert("RGB").resize((qr_size, qr_size), Image.NEAREST)
    img.paste(qr, (W - pad - 20 - qr_size, fy + 20))
    text_room = W - 2 * pad - qr_size - 80
    draw(img, pad + 32, fy + 26, fit(spec.get("footer_title") or "", 40, text_room, "bold"), 40, INK, "bold")
    ly = fy + 84
    for line in wrap(spec.get("footer_rules") or "", 24, text_room, lines=2):
        draw(img, pad + 32, ly, line, 24, INK2)
        ly += 36
    link = spec.get("link") or ""
    lsize = next((z for z in (28, 24, 21) if width(link, z, "bold") <= text_room), 21)
    draw(img, pad + 32, fy + footer_h - 56 + (28 - lsize) // 2, fit(link, lsize, text_room, "bold"), lsize, NEELAM, "bold")

    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()
