"""Start everything, in one process:

  the MCP core      http://127.0.0.1:8765/mcp   (what Claude, ChatGPT or the Inspector connect to)
  the web console   http://127.0.0.1:8610       (chat with voice, and the memory graph at /graph)
  the owner's app   http://127.0.0.1:8630       (what an owner opens on their phone, behind sign-in)
  WhatsApp          http://127.0.0.1:8620/webhook   (only when the WHATSAPP_* settings are present)
  Telegram          /telegram/webhook on the owner's app when OWNER_URL is https, else polling
                    (only when TELEGRAM_BOT_TOKEN is present)

The console talks to the core over MCP on the first port, exactly as an outside client would.

Before the first run:
  docker compose up -d
  .venv/Scripts/python scripts/db_migrate.py

Usage:  .venv/Scripts/python run.py
        .venv/Scripts/python run.py --one-port 10000
            One public port, for a host that gives exactly one (Render, Koyeb, Cloud Run): the
            owner's app, the customer pages and /webhook. ONE_PORT or PORT in the environment does
            the same. The console is not served: run it on your own machine, --no-worker, against
            the same database. docs/DEPLOY.md, "A free demo on Render and Supabase".
        .venv/Scripts/python run.py --no-worker
            Deliver no reminders from this process; another one on the same database does.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from typing import Any

import uvicorn

from channels import alerts
from channels.web.app import create_app
from mcp_server.config import Settings, get_settings
from mcp_server.server import build_http_app
from mcp_server.state import AppState


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Start Sahachar.", epilog=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--one-port", nargs="?", const=0, type=int, default=None, metavar="PORT",
                        help="serve the owner's app, the customer pages and /webhook on this one port and no console"
                             " (without a number: ONE_PORT, PORT, or the owner app's port)")
    parser.add_argument("--no-worker", action="store_true",
                        help="deliver no reminders from this process; another one on the same database does")
    return parser.parse_args(argv)


def telegram_channel(settings: Settings) -> Any:
    if not settings.telegram_ready:
        return None
    from channels.telegram.app import TelegramChannel

    return TelegramChannel(settings)


def one_port_servers(settings: Settings, port: int, *, run_worker: bool,
                     telegram: Any = None) -> tuple[list[uvicorn.Server], Any]:
    """Everything the public needs behind one port: the owner's app with the customer pages, and
    Meta's webhook passed on to the WhatsApp channel on the container's own loopback. No console:
    it has no login of its own, so it runs on the operator's machine against the same database."""
    servers: list[uvicorn.Server] = []
    whatsapp = None
    if settings.whatsapp_ready:
        from channels.whatsapp.app import WhatsAppChannel, forward_webhook

        whatsapp = WhatsAppChannel(settings)
        servers.append(uvicorn.Server(uvicorn.Config(
            whatsapp.app(), host="127.0.0.1", port=settings.whatsapp_port, log_level="warning")))
    from channels.telegram.app import notify_all

    owner = create_app(settings, mode="owner", run_worker=run_worker,
                       notify=notify_all(whatsapp.notify if whatsapp else None, telegram.notify if telegram else None))
    if telegram:
        telegram.mount(owner)
    if whatsapp:
        forward_webhook(owner, f"http://127.0.0.1:{settings.whatsapp_port}")
    servers.append(uvicorn.Server(uvicorn.Config(
        owner, host="0.0.0.0", port=port, log_level="warning", proxy_headers=True, forwarded_allow_ips="*")))
    return servers, whatsapp


async def main(args: argparse.Namespace) -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpx2", "httpcore", "mcp", "google_genai", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    settings = get_settings()
    alerts.install(settings.alert_webhook)
    try:
        state = await AppState.create(settings)
    except OSError as e:
        raise SystemExit(f"Could not reach the database ({e}). Run: docker compose up -d") from e
    core = uvicorn.Server(uvicorn.Config(
        build_http_app(state), host=settings.mcp_host, port=settings.mcp_port, log_level="warning"))
    servers = [core]
    log = logging.getLogger("run")
    log.info("model %s on %s (%s) | embeddings %s | speech %s",
             settings.gemini_model, "Vertex AI" if settings.ai_provider == "google" else settings.ai_provider,
             "ready" if settings.chat_ready else "NOT CONFIGURED",
             settings.embedding_model, "Sarvam ready" if settings.sarvam_ready else "Sarvam NOT CONFIGURED")
    log.info("MCP core     http://%s:%s/mcp", settings.mcp_host, settings.mcp_port)
    run_worker = not args.no_worker

    telegram = telegram_channel(settings)
    one = None
    if args.one_port is not None:           # the flag, with or without a number
        one = args.one_port or settings.one_port or settings.owner_port
    elif settings.one_port:                 # ONE_PORT or PORT in the environment: the host gave one
        one = settings.one_port
    if one:
        more, whatsapp = one_port_servers(settings, one, run_worker=run_worker, telegram=telegram)
        servers += more
        log.info("one port     http://0.0.0.0:%s   owner app, customer pages%s; no console here%s%s", one,
                 ", /webhook to WhatsApp" if whatsapp else "", "" if run_worker else "; no worker",
                 "" if settings.vapid_private_key else "; push is off: no VAPID_PRIVATE_KEY")
        if settings.owner_url:
            log.info("address      %s", settings.owner_url)
        else:
            log.warning("OWNER_URL is not set: invites and the session cookie need the public https address")
    else:
        whatsapp = None
        if settings.whatsapp_ready:
            from channels.whatsapp.app import WhatsAppChannel

            whatsapp = WhatsAppChannel(settings)
            servers.append(uvicorn.Server(uvicorn.Config(
                whatsapp.app(), host=settings.whatsapp_host, port=settings.whatsapp_port, log_level="warning")))
        from channels.telegram.app import notify_all

        web = uvicorn.Server(uvicorn.Config(
            create_app(settings, run_worker=run_worker, notify=notify_all(
                whatsapp.notify if whatsapp else None, telegram.notify if telegram else None)),
            host=settings.web_host, port=settings.web_port, log_level="warning"))
        servers.append(web)
        # The owner's own app: the same page behind sign-in, tied to one business. The console's
        # worker does the reminding, so this one runs none. Telegram's webhook arrives here, the public app.
        owner = create_app(settings, mode="owner", run_worker=False)
        if telegram:
            telegram.mount(owner)
        servers.append(uvicorn.Server(uvicorn.Config(
            owner, host=settings.owner_host, port=settings.owner_port,
            log_level="warning", proxy_headers=True, forwarded_allow_ips="*")))
        log.info("web console  http://%s:%s   (memory graph at /graph; no login, keep it private%s)",
                 settings.web_host, settings.web_port, "" if run_worker else "; no worker")
        log.info("owner app    http://%s:%s   (sign-in with an invite from the console%s)", settings.owner_host,
                 settings.owner_port, "" if settings.vapid_private_key else "; push is off: no VAPID_PRIVATE_KEY")
        if whatsapp:
            log.info("WhatsApp     http://%s:%s/webhook   (give Meta the public HTTPS address that forwards here)",
                     settings.whatsapp_host, settings.whatsapp_port)
        else:
            log.info("WhatsApp     not configured (WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_APP_SECRET,"
                     " WHATSAPP_VERIFY_TOKEN)")
    if not telegram:
        log.info("Telegram     not configured (TELEGRAM_BOT_TOKEN)")
    try:
        await asyncio.gather(*(server.serve() for server in servers), *([telegram.run_forever()] if telegram else []))
    finally:
        await state.close()


if __name__ == "__main__":
    try:
        asyncio.run(main(parse_args()))
    except KeyboardInterrupt:
        pass
