"""The public front page: what Sahachar is, for someone who has not signed in.

It is one static file (channels/web/static/site/index.html) with its script inline. The owner's
app allows no inline script, so the page is sent with a policy that names the exact script it
carries by hash: that script runs, nothing else does, and an edit to the file changes the hash
with it. Until the file exists the page is a plain line with the way in.

For search engines and link previews the page is finished on the server before it is sent: the
words its script would write are filled in for the chosen language (?lang=te|hi|en, Telugu by
default), and the head gets a title, description, preview card, language versions, the preferred
address and a short machine-readable description. On a test address (sslip.io, onrender.com,
localhost) the page asks not to be listed at all, so only the real domain ever shows in search.
"""
from __future__ import annotations

import base64
import hashlib
import html as htmllib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.responses import HTMLResponse, PlainTextResponse, Response

SITE = Path(__file__).parent / "static" / "site" / "index.html"
INLINE_SCRIPTS = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S | re.I)
BARE = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sahachar</title></head>'
        '<body style="font-family:system-ui;padding:40px"><h1>Sahachar</h1>'
        '<p>The back office that listens. <a href="/login">Open the app</a></p></body></html>')

LANGS = ("te", "hi", "en")
LOCALES = {"te": "te_IN", "hi": "hi_IN", "en": "en_IN"}
TITLES = {
    "en": "Sahachar: a voice back office for owner-run businesses in India",
    "te": "Sahachar | మీ వ్యాపారం, మీ మాటతో: ఆర్డర్లు, డబ్బులు, సరుకు",
    "hi": "Sahachar | आपका कारोबार, आपकी आवाज़ से: ऑर्डर, पैसा, सामान",
}
SHARE_IMAGE = "/static/site/share.png"          # 1200 x 630, made by scripts/make_share_image.py
TEST_HOSTS = ("sslip.io", "nip.io", "onrender.com", "localhost", "127.0.0.1", "0.0.0.0", "[::1]")
# What a search engine may crawl. Everything else is an owner's app or a customer's signed link.
PRIVATE_PATHS = ("/api/", "/login", "/join/", "/v/", "/o/", "/f/", "/bill/", "/pay/", "/webhook", "/telegram/")


def lang_url(root: str, lang: str) -> str:
    """Telugu, the default, lives at the plain address; the others carry ?lang=."""
    return f"{root}/" if lang == "te" else f"{root}/?lang={lang}"


def script_hashes(html: str) -> list[str]:
    return ["'sha256-" + base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode() + "'"
            for s in INLINE_SCRIPTS.findall(html)]


def listable(base: str | None) -> bool:
    """Only the real domain is shown in search: never a test address or a machine's own."""
    host = (urlsplit(base or "").hostname or "").lower()
    return bool(host) and not any(host == t or host.endswith("." + t) or host.endswith(t) for t in TEST_HOSTS)


def page_words(html: str) -> dict[str, dict[str, str]]:
    """The plain words of each language from the page's own script: `key: 'value'` pairs in the T table."""
    start = html.find("const T = {")
    if start < 0:
        return {}
    end = html.find("\n};", start)
    table = html[start:end if end > 0 else len(html)]
    marks = [(lang, m.start()) for lang in LANGS for m in [re.search(rf"\n\s*{lang}: \{{", table)] if m]
    marks.sort(key=lambda x: x[1])
    out: dict[str, dict[str, str]] = {}
    for i, (lang, at) in enumerate(marks):
        block = table[at:marks[i + 1][1] if i + 1 < len(marks) else len(table)]
        out[lang] = {k: v.replace("\\'", "'").replace("\\\\", "\\")
                     for k, v in re.findall(r"(?<![\w.'])([A-Za-z_]\w*): '((?:[^'\\]|\\.)*)'", block)}
    return out


def fill_words(html: str, words: dict[str, str]) -> str:
    """Write each empty data-i18n element's words into the page, as its script would on load."""
    def put(m: re.Match[str]) -> str:
        value = words.get(m.group(3))
        return m.group(1) + htmllib.escape(value, quote=False) + m.group(4) if value else m.group(0)
    return re.sub(r'(<(\w+)\b[^>]*\bdata-i18n="([\w]+)"[^>]*>)(</\2>)', put, html)


def head_tags(base: str | None, lang: str, words: dict[str, str], indexable: bool) -> str:
    title = TITLES[lang]
    desc = re.sub(r"\s+", " ", words.get("sub") or "").strip()
    if len(desc) > 160:
        desc = desc[:157].rsplit(" ", 1)[0] + "…"
    esc = lambda s: htmllib.escape(s, quote=True)
    tags = [f"<title>{esc(title)}</title>", f'<meta name="description" content="{esc(desc)}">']
    if not indexable:
        tags.append('<meta name="robots" content="noindex, nofollow">')
    if base:
        root = base.rstrip("/")
        url = lang_url(root, lang)
        tags.append(f'<link rel="canonical" href="{esc(url)}">')
        tags += [f'<link rel="alternate" hreflang="{l}" href="{esc(lang_url(root, l))}">' for l in LANGS]
        tags.append(f'<link rel="alternate" hreflang="x-default" href="{esc(root + "/")}">')
        tags += [f'<meta property="og:url" content="{esc(url)}">',
                 f'<meta property="og:image" content="{esc(root + SHARE_IMAGE)}">',
                 '<meta property="og:image:width" content="1200">', '<meta property="og:image:height" content="630">',
                 '<meta property="og:image:alt" content="Sahachar: speak your business, in your language">',
                 f'<meta name="twitter:image" content="{esc(root + SHARE_IMAGE)}">']
    tags += ['<meta property="og:type" content="website">', '<meta property="og:site_name" content="Sahachar">',
             f'<meta property="og:title" content="{esc(title)}">', f'<meta property="og:description" content="{esc(desc)}">',
             f'<meta property="og:locale" content="{LOCALES[lang]}">',
             *[f'<meta property="og:locale:alternate" content="{LOCALES[l]}">' for l in LANGS if l != lang],
             '<meta name="twitter:card" content="summary_large_image">',
             f'<meta name="twitter:title" content="{esc(title)}">', f'<meta name="twitter:description" content="{esc(desc)}">',
             '<meta name="theme-color" content="#1E3A8A">']
    about = {"@context": "https://schema.org", "@type": "SoftwareApplication", "name": "Sahachar",
             "applicationCategory": "BusinessApplication", "operatingSystem": "Android, iOS, Web",
             "inLanguage": list(LANGS), "description": TITLES["en"] + ". Speak orders, payments and reminders in "
             "Telugu, Hindi or English; it remembers, adds up and follows up."}
    if base:
        about["url"] = base.rstrip("/") + "/"
    tags.append('<script type="application/ld+json">' + json.dumps(about, ensure_ascii=False).replace("</", "<\\/")
                + "</script>")
    return "\n".join(tags)


def render(base: str | None = None, lang: str = "te") -> tuple[str, bool]:
    """The front page as it is sent, and whether it may be listed in search."""
    if not SITE.exists():
        return BARE, False
    lang = lang if lang in LANGS else "te"
    html = SITE.read_text(encoding="utf-8")
    words = page_words(html).get(lang, {})
    indexable = listable(base)
    html = re.sub(r'<html lang="[a-z]+"', f'<html lang="{lang}"', html, count=1)
    html = re.sub(r"<title>.*?</title>\s*", "", html, count=1, flags=re.S)
    html = re.sub(r'<meta name="description"[^>]*>\s*', "", html, count=1)
    html = html.replace('<meta name="viewport"', head_tags(base, lang, words, indexable) + '\n<meta name="viewport"', 1)
    return fill_words(html, words), indexable


def landing_page(base: str | None = None, lang: str | None = None) -> HTMLResponse:
    html, indexable = render(base, lang or "te")
    scripts = " ".join(script_hashes(html)) or "'none'"
    policy = (f"default-src 'self'; script-src {scripts}; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
              "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; media-src 'self'; "
              # 'self' only for the join form, which posts to /api/interest on this same address.
              "connect-src 'self'; "
              "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
    headers = {"Content-Security-Policy": policy, "Cache-Control": "no-cache",
               "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"}
    if not indexable:
        headers["X-Robots-Tag"] = "noindex, nofollow"
    return HTMLResponse(html, headers=headers)


def robots_txt(base: str | None) -> PlainTextResponse:
    if not listable(base):
        return PlainTextResponse("# A test address: nothing here is for search.\nUser-agent: *\nDisallow: /\n")
    lines = ["User-agent: *", "Allow: /$", "Allow: /static/", *[f"Disallow: {p}" for p in PRIVATE_PATHS],
             f"Sitemap: {base.rstrip('/')}/sitemap.xml"]
    return PlainTextResponse("\n".join(lines) + "\n")


def sitemap_xml(base: str | None) -> Response:
    root = (base or "").rstrip("/")
    links = "".join(f'<xhtml:link rel="alternate" hreflang="{l}" href="{htmllib.escape(lang_url(root, l))}"/>' for l in LANGS)
    links += f'<xhtml:link rel="alternate" hreflang="x-default" href="{htmllib.escape(root)}/"/>'
    urls = "".join(f"<url><loc>{htmllib.escape(lang_url(root, l))}</loc>{links}</url>" for l in LANGS)
    body = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            f'xmlns:xhtml="http://www.w3.org/1999/xhtml">{urls}</urlset>\n')
    return Response(body if listable(base) else '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>\n', media_type="application/xml")
