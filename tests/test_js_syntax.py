"""Every script the browser loads parses as the ES module it is. (`node --check` on a .js file can read it as
CommonJS and pass a module that the browser then refuses, so each is checked as .mjs.)"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "channels" / "web" / "static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed here")
@pytest.mark.parametrize("script", sorted(p.name for p in STATIC.glob("*.js") if p.name != "sw.js"))
def test_the_script_parses_as_a_module(script, tmp_path):
    copy = tmp_path / (Path(script).stem + ".mjs")
    copy.write_text((STATIC / script).read_text(encoding="utf-8"), encoding="utf-8")
    done = subprocess.run([NODE, "--check", str(copy)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-600:]


@pytest.mark.skipif(NODE is None, reason="node is not installed here")
def test_the_service_worker_parses(tmp_path):
    copy = tmp_path / "sw.js"
    copy.write_text((STATIC / "sw.js").read_text(encoding="utf-8"), encoding="utf-8")
    done = subprocess.run([NODE, "--check", str(copy)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-600:]


@pytest.mark.skipif(NODE is None, reason="node is not installed here")
@pytest.mark.parametrize("page", ["site/index.html"])
def test_the_inline_scripts_of_a_page_parse(page, tmp_path):
    # The front page writes all its words from its inline script: one stray quote there leaves the page blank.
    from channels.web.landing import INLINE_SCRIPTS
    scripts = INLINE_SCRIPTS.findall((STATIC / page).read_text(encoding="utf-8"))
    assert scripts, page
    for i, body in enumerate(scripts):
        copy = tmp_path / f"inline{i}.js"
        copy.write_text(body, encoding="utf-8")
        done = subprocess.run([NODE, "--check", str(copy)], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, f"{page} script {i}: {done.stderr[-600:]}"
