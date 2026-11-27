"""Being found in search, and staying out of it: the front page is finished on the server with its words,
title, description, preview card, language versions and preferred address; only the real domain may be
listed; the owner's app, the console and every customer link ask not to be."""
from __future__ import annotations

import dataclasses
import json
import re
import shutil
import subprocess

import httpx
import pytest

from channels.web.app import create_app
from channels.web.landing import INLINE_SCRIPTS, landing_page, listable, render, robots_txt, sitemap_xml
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")
REAL, TEST = "https://app.example.in", "https://34-93-10-20.sslip.io"
NODE = shutil.which("node")


def test_only_the_real_domain_is_listable():
    assert listable(REAL)
    assert not any(listable(b) for b in (TEST, "http://127.0.0.1:8630", "http://localhost", "https://x.onrender.com", None))


def test_the_page_is_finished_on_the_server_in_the_language_asked_for():
    html, indexable = render(REAL, "en")
    assert indexable and '<html lang="en"' in html
    assert "<title>Sahachar: a voice back office for owner-run businesses in India</title>" in html
    assert html.count("<title>") == 1 and html.count('name="description"') == 1
    assert '<span data-i18n="h1a">Just say it.</span>' in html                 # words there before any script runs
    assert '<link rel="canonical" href="https://app.example.in/?lang=en">' in html
    for lang, href in (("te", REAL + "/"), ("hi", REAL + "/?lang=hi"), ("en", REAL + "/?lang=en"), ("x-default", REAL + "/")):
        assert f'hreflang="{lang}" href="{href}"' in html
    assert '<meta property="og:image" content="https://app.example.in/static/site/share.png">' in html
    assert 'name="twitter:card" content="summary_large_image"' in html and "noindex" not in html
    about = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))
    assert about["@type"] == "SoftwareApplication" and about["inLanguage"] == ["te", "hi", "en"]

    te, _ = render(REAL, "te")
    assert '<html lang="te"' in te and "ఒక్క మాట చెప్పండి." in te
    assert '<link rel="canonical" href="https://app.example.in/">' in te
    assert '<html lang="te"' in render(REAL, "fr")[0]                          # an unknown language falls back


def test_a_test_address_asks_not_to_be_listed():
    html, indexable = render(TEST, "te")
    assert not indexable and '<meta name="robots" content="noindex, nofollow">' in html
    assert landing_page(TEST).headers["x-robots-tag"] == "noindex, nofollow"
    assert "x-robots-tag" not in landing_page(REAL).headers


@pytest.mark.skipif(NODE is None, reason="node is not installed here")
def test_the_page_script_still_parses_and_is_the_one_allowed(tmp_path):
    response = landing_page(REAL, "hi")
    body = response.body.decode("utf-8")
    runnable = [m.group(2) for m in re.finditer(r"<script(?![^>]*\bsrc=)([^>]*)>(.*?)</script>", body, re.S)
                if "ld+json" not in m.group(1)]
    assert runnable
    for i, code in enumerate(runnable):
        (tmp_path / f"s{i}.js").write_text(code, encoding="utf-8")
        done = subprocess.run([NODE, "--check", str(tmp_path / f"s{i}.js")], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr[-400:]
    assert len(INLINE_SCRIPTS.findall(body)) == response.headers["content-security-policy"].count("'sha256-")


def test_robots_and_sitemap():
    real = robots_txt(REAL).body.decode()
    assert "Sitemap: https://app.example.in/sitemap.xml" in real
    assert all(f"Disallow: {p}" in real for p in ("/api/", "/v/", "/o/", "/bill/", "/pay/", "/f/", "/login"))
    assert robots_txt(TEST).body.decode().strip().endswith("Disallow: /")
    xml = sitemap_xml(REAL).body.decode()
    assert xml.count("<url>") == 3 and "<loc>https://app.example.in/?lang=hi</loc>" in xml
    assert "<url>" not in sitemap_xml(TEST).body.decode()


async def test_through_the_owner_app(app, brain):
    settings = dataclasses.replace(app.settings, public_url=REAL, owner_url=REAL)
    web = create_app(settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="owner")
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url=REAL) as http:
            front = await http.get("/?lang=en")
            assert front.status_code == 200 and "Just say it." in front.text and "x-robots-tag" not in front.headers
            robots = await http.get("/robots.txt")                              # open without signing in
            assert robots.status_code == 200 and "Sitemap:" in robots.text
            assert (await http.get("/sitemap.xml")).status_code == 200
            assert (await http.get("/login")).headers.get("x-robots-tag") == "noindex, nofollow"
            assert (await http.get("/site")).status_code == 401           # the owner app's copy is for signed-in eyes
            assert (await http.get("/static/site/share.png")).status_code == 200
