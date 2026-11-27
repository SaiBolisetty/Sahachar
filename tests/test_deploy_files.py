"""The server setup: Caddy starts without the console block, the settings helper never changes a secret
once made, the server keeps its own secrets when new settings arrive, and the archive holds only what the
server needs, with Linux line endings."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def find_bash() -> str | None:
    """A real bash. On Windows, System32's bash.exe is the WSL launcher and fails with no Linux installed,
    so look for the bash that comes with Git, wherever Git is installed."""
    git = shutil.which("git")
    if git:
        top = Path(git).resolve().parent.parent
        for c in (top / "bin" / "bash.exe", top / "usr" / "bin" / "bash.exe"):
            if c.exists():
                return str(c)
    found = shutil.which("bash")
    return found if found and "system32" not in found.lower() else None


BASH = find_bash()


def test_the_console_block_is_off_unless_switched_on():
    # Left on with OPS_DOMAIN empty it has no address, and Caddy then refuses to start at all.
    live = [line for line in (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")]
    assert not any("OPS_DOMAIN" in line for line in live)
    assert any(line.startswith("{$APP_DOMAIN}") for line in live)


def test_make_env_keeps_its_secrets_on_a_second_run(tmp_path):
    out = tmp_path / "server.env"
    run = lambda *more: subprocess.run([sys.executable, str(ROOT / "deploy" / "make_env.py"), "--out", str(out),
                                        "--sarvam", "skip", *more], capture_output=True, text=True, check=True)
    first = run()
    secret = lambda: re.findall(r"^(SHARE_SECRET|VAPID_PRIVATE_KEY|POSTGRES_PASSWORD)=(.+)$", out.read_text(), re.M)
    before = secret()
    assert len(before) == 3 and all(len(v) > 20 for _, v in before)
    run("--domain", "https://app.example.in/")
    assert secret() == before
    assert "APP_DOMAIN=app.example.in" in out.read_text()
    assert all(v not in first.stdout for _, v in before)                    # it never prints a secret


def test_the_server_keeps_its_secrets_and_fills_the_free_name(tmp_path):
    code = re.search(r"<<'PY'\n(.*?)\nPY\n", (ROOT / "deploy" / "gcp" / "on_server.sh").read_text(encoding="utf-8"), re.S)
    (tmp_path / "merge.py").write_text(code.group(1), encoding="utf-8")
    (tmp_path / "old.env").write_text("SHARE_SECRET=kept\nVAPID_PRIVATE_KEY=kept-too\nGEMINI_MODEL=old\n")
    (tmp_path / "new.env").write_text("APP_DOMAIN=auto\nSHARE_SECRET=fresh\nVAPID_PRIVATE_KEY=fresh\nGEMINI_MODEL=new\n")
    subprocess.run([sys.executable, str(tmp_path / "merge.py"), str(tmp_path / "new.env"), str(tmp_path / "old.env"),
                    "34.93.10.20"], check=True)
    got = (tmp_path / "new.env").read_text()
    assert "SHARE_SECRET=kept\n" in got and "VAPID_PRIVATE_KEY=kept-too\n" in got and "GEMINI_MODEL=new\n" in got
    assert "APP_DOMAIN=34-93-10-20.sslip.io\n" in got


@pytest.mark.skipif(BASH is None, reason="bash is not installed here")
@pytest.mark.parametrize("script", ["create_server.sh", "ship.sh", "on_server.sh"])
def test_the_cloud_scripts_parse(script):
    done = subprocess.run([BASH, "-n", str(ROOT / "deploy" / "gcp" / script)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_archive_holds_only_what_the_server_needs(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "deploy" / "gcp"))
    import pack
    fake = tmp_path / "repo"
    for rel in pack.INCLUDE:
        src = ROOT / rel
        if src.is_file():
            (fake / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, fake / rel)
    (fake / "deploy").mkdir(parents=True, exist_ok=True)
    (fake / "deploy" / "run.sh").write_bytes(b"echo one\r\necho two\r\n")
    (fake / "deploy" / ".env").write_text("SHARE_SECRET=x\n")
    (fake / "deploy" / ".env.production.example").write_text("x\n")
    (fake / "deploy" / "backups").mkdir()
    (fake / "deploy" / "backups" / "brain-Mon.dump").write_text("x")
    (fake / "mcp_server" / "__pycache__").mkdir(parents=True)
    (fake / "mcp_server" / "__pycache__" / "x.pyc").write_bytes(b"x")
    (fake / "mcp_server" / "util.py").write_text("x = 1\n")
    (fake / "tests").mkdir()
    (fake / "tests" / "test_x.py").write_text("x\n")
    monkeypatch.setattr(pack, "ROOT", fake)
    monkeypatch.setattr(pack, "OUT", tmp_path / "out.tar.gz")
    assert pack.main() == 0
    with tarfile.open(tmp_path / "out.tar.gz") as tar:
        names = set(tar.getnames())
        script = tar.extractfile("deploy/run.sh").read()
        mode = tar.getmember("deploy/run.sh").mode
    assert {"Dockerfile", "deploy/.env", "deploy/run.sh", "mcp_server/util.py"} <= names
    assert not any(n.startswith(("tests/", "deploy/backups")) or "__pycache__" in n or n.endswith(".example") for n in names)
    assert b"\r" not in script and mode & 0o111
