"""Write deploy/.env, the settings file for the server. Run it on your own computer.

    .venv/Scripts/python deploy/make_env.py --vertex-key C:/keys/sahachar-vertex.json
    .venv/Scripts/python deploy/make_env.py --vertex-key C:/keys/sahachar-vertex.json --domain app.your-domain.in

It makes every random secret, turns the Vertex AI key file into the one-line form the server reads,
and asks for the Sarvam key without showing it. It never prints a secret.

Running it again is safe: whatever deploy/.env already holds is kept, and only what you pass on the
command line is changed. That matters because SHARE_SECRET and VAPID_PRIVATE_KEY must never change
once owners have signed in: every PIN, link and phone reminder depends on them.

With no --domain, APP_DOMAIN is "auto": the server fills in a free name made from its own address
(for example 34-93-10-20.sslip.io), which is enough for HTTPS in a demo. Use your own domain for real owners.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import json
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT = ROOT / "deploy" / ".env"

# The file, in order, with a line of explanation above each group. Values come from `values`.
LAYOUT: list[tuple[str, list[str]]] = [
    ("where it lives: a domain, or auto for a free name made from the server's address", ["APP_DOMAIN"]),
    ("the bundled database", ["POSTGRES_PASSWORD", "APP_DB_PASSWORD"]),
    ("secrets the app decides with. Never change SHARE_SECRET: owners would have to be invited again",
     ["SHARE_SECRET", "MCP_SERVICE_TOKEN"]),
    ("models and speech", ["VERTEX_CREDENTIALS", "VERTEX_PROJECT", "VERTEX_LOCATION", "GEMINI_MODEL", "SARVAM_API_KEY"]),
    ("who does the talking: google (Gemini) or deepseek. Search memory stays on Vertex either way",
     ["AI_PROVIDER", "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL", "DEEPSEEK_REASONING_EFFORT"]),
    ("money: per business, per month. The assistant stops at the limit", ["AI_MONTHLY_BUDGET_INR"]),
    ("push notifications to owners' phones. Never change the key: phones are tied to it",
     ["VAPID_PRIVATE_KEY", "VAPID_SUBJECT"]),
    ("being told when something breaks: a Slack or Discord incoming-webhook address. Optional", ["ALERT_WEBHOOK"]),
    ("WhatsApp. Optional: leave empty to run without it",
     ["WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN", "WHATSAPP_TEMPLATE"]),
    ("Telegram: the token @BotFather gives. Optional: leave empty to run without it", ["TELEGRAM_BOT_TOKEN"]),
]
DEFAULTS = {"APP_DOMAIN": "auto", "VERTEX_LOCATION": "global", "GEMINI_MODEL": "gemini-3.5-flash-lite",
            "AI_MONTHLY_BUDGET_INR": "1000"}


def read_env(path: Path) -> dict[str, str]:
    """KEY=value lines; a # starts a comment only at the start of a line. Quotes are not used."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key.strip()] = value.strip()
    return out


def vertex_from_file(path: Path) -> tuple[str, str]:
    """The key file as one base64 line, and the project it belongs to."""
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    if data.get("type") != "service_account" or not data.get("project_id"):
        raise SystemExit(f"{path} is not a service account key file (it has no project_id).")
    return base64.b64encode(json.dumps(data, separators=(",", ":")).encode("utf-8")).decode("ascii"), data["project_id"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vertex-key", type=Path, help="the service account key file (.json) from Google Cloud")
    ap.add_argument("--domain", help="your own domain for the app; without it the server makes a free one")
    ap.add_argument("--sarvam", choices=["ask", "dev", "skip"], default="ask",
                    help="ask for the Sarvam key (default), copy it from this computer's .env, or leave it as it is")
    ap.add_argument("--deepseek", choices=["dev", "skip"], default="skip",
                    help="copy AI_PROVIDER and the DEEPSEEK_ settings from this computer's .env, or leave them as they are")
    ap.add_argument("--out", type=Path, default=OUT, help=argparse.SUPPRESS)      # tests write elsewhere
    a = ap.parse_args()

    values = {**DEFAULTS, **read_env(a.out)}
    made = []
    for key in ("POSTGRES_PASSWORD", "APP_DB_PASSWORD", "SHARE_SECRET", "MCP_SERVICE_TOKEN"):
        if not values.get(key):
            values[key] = secrets.token_urlsafe(36)        # letters, digits, - and _: safe inside a database URL
            made.append(key)
    if not values.get("VAPID_PRIVATE_KEY"):
        from channels.push import new_private_key
        values["VAPID_PRIVATE_KEY"] = new_private_key()
        made.append("VAPID_PRIVATE_KEY")

    if a.domain:
        values["APP_DOMAIN"] = a.domain.strip().removeprefix("https://").removeprefix("http://").strip("/")
    if not values.get("VAPID_SUBJECT"):
        values["VAPID_SUBJECT"] = "mailto:push@sahachar.invalid"

    if a.vertex_key:
        if not a.vertex_key.exists():
            raise SystemExit(f"No such file: {a.vertex_key}")
        values["VERTEX_CREDENTIALS"], values["VERTEX_PROJECT"] = vertex_from_file(a.vertex_key)

    if a.sarvam == "dev":
        dev = read_env(ROOT / ".env").get("SARVAM_API_KEY")
        if not dev:
            raise SystemExit("This computer's .env has no SARVAM_API_KEY to copy.")
        values["SARVAM_API_KEY"] = dev
    elif a.sarvam == "ask" and not values.get("SARVAM_API_KEY"):
        typed = getpass.getpass("Sarvam API key (not shown; Enter to leave it empty): ").strip()
        if typed:
            values["SARVAM_API_KEY"] = typed

    if a.deepseek == "dev":
        dev = read_env(ROOT / ".env")
        if not dev.get("DEEPSEEK_API_KEY"):
            raise SystemExit("This computer's .env has no DEEPSEEK_API_KEY to copy.")
        values["AI_PROVIDER"] = dev.get("AI_PROVIDER") or "deepseek"
        for key in ("DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL", "DEEPSEEK_REASONING_EFFORT"):
            if dev.get(key):
                values[key] = dev[key]

    lines = ["# Settings for the server. Made by deploy/make_env.py; run it again to change a value.",
             "# Every secret the service has is in this file. Keep a copy somewhere safe, and never in git.", ""]
    for note, keys in LAYOUT:
        lines.append(f"# ---- {note}")
        lines += [f"{k}={values.get(k, '')}" for k in keys]
        lines.append("")
    known = {k for _, keys in LAYOUT for k in keys}
    extra = [k for k in values if k not in known]
    if extra:
        lines.append("# ---- other settings you added")
        lines += [f"{k}={values[k]}" for k in extra]
        lines.append("")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(lines), encoding="utf-8", newline="\n")

    print(f"Wrote {a.out}")
    print(f"  APP_DOMAIN = {values['APP_DOMAIN']}")
    print(f"  Vertex project = {values.get('VERTEX_PROJECT') or 'NOT SET: chat will not work'}")
    print(f"  Sarvam key = {'set' if values.get('SARVAM_API_KEY') else 'NOT SET: voice will not work'}")
    talker = (values.get("AI_PROVIDER") or "google").lower()
    if talker == "deepseek":
        print(f"  Talking = deepseek ({values.get('DEEPSEEK_MODEL') or 'default model'}), "
              f"key {'set' if values.get('DEEPSEEK_API_KEY') else 'NOT SET: chat will not work'}")
    else:
        print("  Talking = google (Gemini)")
    if made:
        print("  new secrets made: " + ", ".join(made))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
