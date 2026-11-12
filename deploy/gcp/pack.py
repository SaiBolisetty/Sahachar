"""Pack the code and the server settings into one archive to upload to Google Cloud Shell. Run it on
your own computer:

    .venv/Scripts/python deploy/gcp/pack.py

It writes .local/sahachar-deploy.tar.gz. Only what the server needs goes in: the app's code, the
compose setup and deploy/.env (run deploy/make_env.py first). Text files get Linux line endings, so
the shell scripts run on the server. No tests, no local data, no development .env.

The archive holds every secret in deploy/.env: treat it like that file and delete it once it is shipped.
"""
from __future__ import annotations

import io
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / ".local" / "sahachar-deploy.tar.gz"
INCLUDE = ["Dockerfile", ".dockerignore", "requirements.txt", "run.py", "README.md",
           "mcp_server", "channels", "scripts", "supabase", "evals", "deploy"]
SKIP_DIRS = {"__pycache__", "backups", ".pytest_cache"}
TEXT = {".py", ".sh", ".yml", ".yaml", ".sql", ".txt", ".md", ".html", ".js", ".css", ".json", ".svg",
        ".webmanifest", ".toml", ".ini", ".cfg"}
TEXT_NAMES = {"Dockerfile", "Caddyfile", ".dockerignore", ".env"}


def wanted(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    if any(part in SKIP_DIRS for part in rel.parts) or path.suffix == ".pyc":
        return False
    if rel.parts[0] == "deploy" and path.name.startswith(".env") and path.name != ".env":
        return False                                    # only the real settings file goes, not examples or copies
    return path.is_file()


def main() -> int:
    if not (ROOT / "deploy" / ".env").exists():
        print("deploy/.env is missing. Make it first:  .venv/Scripts/python deploy/make_env.py --vertex-key <file>")
        return 1
    files = []
    for name in INCLUDE:
        p = ROOT / name
        files += [p] if p.is_file() else sorted(q for q in p.rglob("*") if wanted(q))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(OUT, "w:gz") as tar:
        for p in files:
            data = p.read_bytes()
            if p.suffix in TEXT or p.name in TEXT_NAMES:
                data = data.replace(b"\r\n", b"\n")
            info = tarfile.TarInfo(p.relative_to(ROOT).as_posix())
            info.size, info.mtime = len(data), int(p.stat().st_mtime)
            info.mode = 0o755 if p.suffix == ".sh" else 0o600 if p.name == ".env" else 0o644
            tar.addfile(info, io.BytesIO(data))
    print(f"Wrote {OUT} ({OUT.stat().st_size / 1e6:.1f} MB, {len(files)} files).")
    print("It holds deploy/.env, so every secret: delete it once it is shipped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
