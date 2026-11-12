"""One public port, as a host such as Render gives: the owner's app carries the customer pages and
passes Meta's webhook on to the channel; settings take the host's port and address; the
migration knows Supabase's pooler user names. No database is touched beyond the shared fixture."""
from __future__ import annotations

import dataclasses

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse

import run
from channels.whatsapp.app import forward_webhook
from mcp_server import config
from scripts.db_migrate import login_role

def _settings_from(env: dict[str, str], monkeypatch) -> config.Settings:
    monkeypatch.setattr(config, "_merged_env", lambda: {"SHARE_SECRET": "s" * 40, **env})
    config.get_settings.cache_clear()
    try:
        return config.get_settings()
    finally:
        config.get_settings.cache_clear()


def test_settings_take_the_hosts_port_and_address(monkeypatch):
    s = _settings_from({"ONE_PORT": "10000", "RENDER_EXTERNAL_URL": "https://demo.onrender.com/"}, monkeypatch)
    assert s.one_port == 10000
    assert s.owner_url == "https://demo.onrender.com" and s.public_url == "https://demo.onrender.com"
    # PORT, as the hosts name it, does the same; an address of our own still wins.
    s = _settings_from({"PORT": "7000", "RENDER_EXTERNAL_URL": "https://demo.onrender.com",
                        "OWNER_URL": "https://app.example.in/"}, monkeypatch)
    assert s.one_port == 7000 and s.owner_url == "https://app.example.in" and s.public_url == "https://demo.onrender.com"
    s = _settings_from({}, monkeypatch)
    assert s.one_port is None and s.owner_url is None and s.public_url is None


def test_pooler_user_names_fold_to_the_role():
    assert login_role("app_login.abcdefgh", "postgres.abcdefgh") == "app_login"
    assert login_role("app_login", "postgres") == "app_login"
    assert login_role("app_login.other", "postgres.abcdefgh") == "app_login.other"
    assert login_role("app_login.x", "postgres") == "app_login.x"


@pytest.mark.asyncio(loop_scope="session")
async def test_the_webhook_goes_through_untouched():
    upstream = FastAPI()

    @upstream.get("/webhook")
    async def verify(request: Request):
        if request.query_params.get("hub.mode") != "subscribe":
            return PlainTextResponse("no", status_code=403)
        return PlainTextResponse(request.query_params.get("hub.challenge", ""))

    @upstream.post("/webhook")
    async def receive(request: Request):
        body = await request.body()
        return {"signature": request.headers.get("x-hub-signature-256"), "size": len(body),
                "type": request.headers.get("content-type")}

    one = FastAPI()
    forward_webhook(one, "http://wa", client=httpx.AsyncClient(transport=httpx.ASGITransport(app=upstream)))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=one), base_url="http://one") as http:
        r = await http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "v", "hub.challenge": "12345"})
        assert r.status_code == 200 and r.text == "12345"
        r = await http.get("/webhook", params={"hub.mode": "other"})
        assert r.status_code == 403
        r = await http.post("/webhook", content=b'{"a":1}',
                            headers={"content-type": "application/json", "x-hub-signature-256": "sha256=abc"})
        assert r.status_code == 200
        assert r.json() == {"signature": "sha256=abc", "size": 7, "type": "application/json"}


def _paths(app: FastAPI) -> set[str]:
    return {getattr(r, "path", "") for r in app.routes}


@pytest.mark.asyncio(loop_scope="session")
async def test_one_port_carries_the_owner_app_the_customer_pages_and_the_webhook(app):
    with_whatsapp = dataclasses.replace(app.settings, whatsapp_token="t", whatsapp_phone_number_id="1",
                                        whatsapp_app_secret="s", whatsapp_verify_token="v")
    servers, whatsapp = run.one_port_servers(with_whatsapp, 10000, run_worker=False)
    assert whatsapp is not None and len(servers) == 2
    channel, public = servers
    assert channel.config.host == "127.0.0.1" and channel.config.port == with_whatsapp.whatsapp_port
    assert public.config.host == "0.0.0.0" and public.config.port == 10000 and public.config.proxy_headers
    paths = _paths(public.config.app)
    assert {"/webhook", "/health", "/api/login", "/v/{token}", "/o/{token}", "/bill/{token}"} <= paths

    # Without WhatsApp: the owner's app alone, and no /webhook to answer for a channel that is not there.
    servers, whatsapp = run.one_port_servers(app.settings, 10000, run_worker=False)
    assert whatsapp is None and len(servers) == 1
    assert "/webhook" not in _paths(servers[0].config.app)


def test_the_flag_and_the_environment_agree():
    args = run.parse_args(["--one-port", "10000", "--no-worker"])
    assert args.one_port == 10000 and args.no_worker
    args = run.parse_args(["--one-port"])
    assert args.one_port == 0                  # "the port the environment or the owner app names"
    args = run.parse_args([])
    assert args.one_port is None and not args.no_worker
