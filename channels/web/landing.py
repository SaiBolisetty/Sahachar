"""The public front page: what Sahachar is, for someone who has not signed in.

It is one static file (channels/web/static/site/index.html) with its script inline. The owner's
app allows no inline script, so the page is sent with a policy that names the exact script it
carries by hash: that script runs, nothing else does, and an edit to the file changes the hash
with it. Until the file exists the page is a plain line with the way in.
"""
from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

from fastapi.responses import HTMLResponse

SITE = Path(__file__).parent / "static" / "site" / "index.html"
INLINE_SCRIPTS = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S | re.I)
BARE = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sahachar</title></head>'
        '<body style="font-family:system-ui;padding:40px"><h1>Sahachar</h1>'
        '<p>The back office that listens. <a href="/login">Open the app</a></p></body></html>')


def script_hashes(html: str) -> list[str]:
    return ["'sha256-" + base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode() + "'"
            for s in INLINE_SCRIPTS.findall(html)]


def landing_page() -> HTMLResponse:
    html = SITE.read_text(encoding="utf-8") if SITE.exists() else BARE
    scripts = " ".join(script_hashes(html)) or "'none'"
    policy = (f"default-src 'self'; script-src {scripts}; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
              "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'none'; "
              "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
    return HTMLResponse(html, headers={"Content-Security-Policy": policy, "Cache-Control": "no-cache",
                                       "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"})
