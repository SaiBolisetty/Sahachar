"""Tell whoever runs the service when something goes wrong, without anyone watching the logs.

Set ALERT_WEBHOOK to a Slack, Discord or any other incoming-webhook address and every error
that is logged is posted there. Only one line goes out: where it happened and the message.
Never the traceback and never what an owner wrote, since a webhook is somebody else's server.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request


class WebhookAlerts(logging.Handler):
    def __init__(self, url: str, every: float = 300.0, service: str = "Sahachar") -> None:
        super().__init__(level=logging.ERROR)
        self.url, self.every, self.service = url, every, service
        self._last: dict[str, float] = {}       # the same error is reported at most once in `every` seconds
        self._lock = threading.Lock()

    def line(self, record: logging.LogRecord) -> str:
        return f"{self.service}: {record.levelname} in {record.name}: {record.getMessage().splitlines()[0][:300]}"

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text, now = self.line(record), time.monotonic()
            with self._lock:
                if now - self._last.get(text, -self.every) < self.every:
                    return
                self._last[text] = now
                if len(self._last) > 500:
                    self._last.clear()
            threading.Thread(target=self.post, args=(text,), daemon=True).start()   # never hold up the service
        except Exception:  # noqa: BLE001
            pass            # an alert that fails must not become a second error

    def post(self, text: str) -> None:
        try:
            body = json.dumps({"text": text, "content": text}).encode()     # Slack reads "text", Discord "content"
            request = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
            urllib.request.urlopen(request, timeout=8).close()
        except Exception:  # noqa: BLE001
            pass


def install(url: str | None) -> WebhookAlerts | None:
    if not url or not url.startswith("https://"):
        return None
    handler = WebhookAlerts(url)
    logging.getLogger().addHandler(handler)
    return handler
