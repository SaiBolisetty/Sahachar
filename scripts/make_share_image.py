"""Make the picture shown when the front page's link is shared (WhatsApp, search results, social apps).

    .venv/Scripts/python scripts/make_share_image.py

Writes channels/web/static/site/share.png, 1200 x 630, the size link previews expect. Telugu and Hindi
are shaped with the same code as the menu card, so the letters join as they should. Run it again only
when the front page's headline changes.
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from mcp_server.cardimage import HALDI, MIST, NEELAM, WHITE, draw, fit, width  # noqa: E402

OUT = ROOT / "channels" / "web" / "static" / "site" / "share.png"
ICON = ROOT / "channels" / "web" / "static" / "brand" / "icons" / "icon-512.png"
W, H = 1200, 630


def main() -> int:
    img = Image.new("RGB", (W, H), NEELAM)
    d = ImageDraw.Draw(img)
    # A warm band along the bottom, as on the front page.
    d.rectangle((0, H - 18, W, H), fill=HALDI)

    icon = Image.open(ICON).convert("RGBA").resize((230, 230), Image.LANCZOS)
    img.paste(icon, (80, 120), icon)

    x, room = 360, W - 360 - 70
    draw(img, x, 112, "Sahachar", 92, WHITE, "bold")
    te = "ఒక్క మాట చెప్పండి. మిగతాది మాది."
    te_size = next((z for z in (50, 46, 42, 38) if width(te, z, "bold") <= room), 38)   # smaller before ever cut
    draw(img, x, 232 + (50 - te_size) // 2, fit(te, te_size, room, "bold"), te_size, HALDI, "bold")
    draw(img, x, 312, fit("बस एक बात बोलिए। बाकी हम पर छोड़िए।", 40, room, "bold"), 40, WHITE, "bold")
    draw(img, x, 378, fit("Just say it. We handle the rest.", 40, room, "bold"), 40, WHITE, "bold")
    draw(img, 80, 470, fit("Orders, money and reminders for owner-run businesses, by voice", 32, W - 160), 32, MIST)
    draw(img, 80, 522, "తెలుగు  ·  हिन्दी  ·  English", 30, HALDI, "bold")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    OUT.write_bytes(buf.getvalue())
    print(f"Wrote {OUT} ({len(buf.getvalue()) // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
