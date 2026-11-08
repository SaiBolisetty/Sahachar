"""Error alerts to a webhook: one line, no traceback, no flood, and never a second error."""
from __future__ import annotations

import json
import logging

from channels import alerts
from mcp_server import config


def record(message: str, level: int = logging.ERROR) -> logging.LogRecord:
    return logging.LogRecord("channels", level, __file__, 1, message, None, None)


def test_one_line_goes_out_and_the_same_error_is_not_repeated(monkeypatch):
    handler = alerts.WebhookAlerts("https://hooks.example/abc", every=300)
    sent: list[str] = []
    monkeypatch.setattr(handler, "post", sent.append)
    monkeypatch.setattr(alerts.threading, "Thread", lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})())
    handler.emit(record("a WhatsApp turn failed for business ab12cd34\nTraceback (most recent call last):\n  secret stuff"))
    handler.emit(record("a WhatsApp turn failed for business ab12cd34\nTraceback (most recent call last):\n  secret stuff"))
    handler.emit(record("worker pass failed"))
    assert sent == ["Sahachar: ERROR in channels: a WhatsApp turn failed for business ab12cd34",
                    "Sahachar: ERROR in channels: worker pass failed"]
    assert "Traceback" not in " ".join(sent) and "secret" not in " ".join(sent)


def test_what_is_posted_suits_slack_and_discord_and_a_dead_webhook_is_harmless(monkeypatch):
    handler = alerts.WebhookAlerts("https://hooks.example/abc")
    seen = {}

    def opened(request, timeout):
        seen["body"], seen["type"] = json.loads(request.data), request.headers["Content-type"]
        raise OSError("the webhook is down")

    monkeypatch.setattr(alerts.urllib.request, "urlopen", opened)
    handler.post("Sahachar: ERROR in run: boom")                 # must not raise
    assert seen["body"] == {"text": "Sahachar: ERROR in run: boom", "content": "Sahachar: ERROR in run: boom"}
    assert seen["type"] == "application/json"


def test_alerts_are_off_unless_a_secure_address_is_set():
    before = list(logging.getLogger().handlers)
    assert alerts.install(None) is None and alerts.install("http://plain.example/hook") is None
    assert logging.getLogger().handlers == before
    handler = alerts.install("https://hooks.example/abc")
    try:
        assert handler in logging.getLogger().handlers and handler.level == logging.ERROR
    finally:
        logging.getLogger().removeHandler(handler)


def test_the_server_secret_survives_a_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    first = config._kept_secret()
    assert len(first) >= 32 and (tmp_path / ".local" / "share_secret").read_text() == first
    assert config._kept_secret() == first               # the next start reads the same one: PINs keep working
