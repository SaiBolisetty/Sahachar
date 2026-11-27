"""Settings, read once from .env (the real environment wins over the file)."""
from __future__ import annotations

import base64
import json
import os
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent


def _merged_env() -> dict[str, str]:
    file_values = {k: v for k, v in dotenv_values(ROOT / ".env").items() if v}
    return {**file_values, **{k: v for k, v in os.environ.items() if v}}


def _kept_secret() -> str:
    """The secret that PINs and signed links depend on, when none is set in the environment.
    It is made once and kept in a file beside the project, so a restart does not quietly
    invalidate every PIN and every link already sent. In production set SHARE_SECRET instead."""
    path = ROOT / ".local" / "share_secret"
    try:
        kept = path.read_text(encoding="utf-8").strip()
        if len(kept) >= 32:
            return kept
    except OSError:
        pass
    fresh = secrets.token_urlsafe(48)
    try:
        path.parent.mkdir(exist_ok=True)
        path.write_text(fresh, encoding="utf-8")
        os.chmod(path, 0o600)
    except OSError:
        pass        # a read-only disk: the secret then lasts for this run only
    return fresh


def _decode_credentials(raw: str | None) -> dict[str, Any] | None:
    """VERTEX_CREDENTIALS may be base64 JSON, inline JSON, or a path to a JSON file."""
    if not raw:
        return None
    raw = raw.strip()
    if raw.startswith("{"):
        return json.loads(raw)
    path = Path(raw)
    if len(raw) < 400 and path.suffix == ".json" and path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)))


def _admin_hash(stored: str | None, plain: str | None) -> str | None:
    """The operator's password as a hash. ADMIN_PASSWORD_HASH is the right form; a plain ADMIN_PASSWORD
    is accepted and hashed here, so it at least never travels further than this process."""
    if stored and stored.strip():
        return stored.strip()
    if plain:
        from .passwords import hash_password
        return hash_password(plain)
    return None


def _margins(spec: str) -> dict[str, float]:
    """"hi:0.05,te:0.02" -> {"hi": 0.05, "te": 0.02}. Anything unreadable is left out."""
    out: dict[str, float] = {}
    for part in (spec or "").split(","):
        code, _, value = part.strip().partition(":")
        try:
            if code and value:
                out[code.strip().lower()[:2]] = float(value)
        except ValueError:
            continue
    return out


@dataclass(frozen=True)
class Settings:
    # database
    database_url: str
    database_admin_url: str
    # MCP core
    mcp_host: str
    mcp_port: int
    mcp_service_token: str
    stdio_seller: str | None
    # web channel
    web_host: str
    web_port: int
    brain_url: str | None
    # Which chat model the assistant runs on: "google" (Gemini on Vertex AI) or "deepseek" (any
    # service that speaks the OpenAI-style API). Embeddings stay with Google either way.
    ai_provider: str
    deepseek_api_key: str | None
    deepseek_base_url: str | None
    deepseek_model: str | None
    deepseek_reasoning_effort: str | None    # how hard it thinks before answering; None leaves the provider's default
    # Vertex AI
    vertex_project: str | None
    vertex_location: str
    vertex_credentials: dict[str, Any] | None
    # The chat model in use, whichever provider it is from. The names are from when there was one.
    gemini_model: str
    gemini_model_strong: str
    gemini_thinking_level: str | None
    embedding_model: str
    embedding_dims: int
    # Sarvam
    sarvam_api_key: str | None
    stt_model: str
    stt_mode: str | None
    tts_model: str
    tts_speaker: str | None
    # money
    budget_inr: float
    usd_inr: float
    price_in_usd_per_mtok: float
    price_out_usd_per_mtok: float
    price_cached_in_usd_per_mtok: float     # input the provider read from its own cache
    price_embed_usd_per_mtok: float
    stt_inr_per_hour: float
    tts_inr_per_10k_chars: float
    # behaviour
    default_reminder_hour: int
    auto_low_confidence: float
    auto_money_confidence: float
    language_confidence_margin: dict[str, float]     # {"hi": 0.05}: ask sooner in that language
    large_qty: float
    semantic_wait_ms: int
    # WhatsApp channel (Meta Cloud API)
    whatsapp_token: str | None
    whatsapp_phone_number_id: str | None
    whatsapp_app_secret: str | None
    whatsapp_verify_token: str | None
    whatsapp_api_base: str
    whatsapp_host: str
    whatsapp_port: int
    whatsapp_template: str | None
    whatsapp_template_language: str
    # Telegram channel (Bot API). Free, no approval, no 24-hour window
    telegram_bot_token: str | None
    telegram_webhook_secret: str | None   # what Telegram sends back in a header; made from the token when unset
    telegram_api_base: str
    telegram_mode: str                    # auto (webhook on an https OWNER_URL, else polling), webhook, polling
    # things the assistant does on its own
    morning_brief: bool
    morning_brief_hour: int
    memory_pass: bool
    web_lookup: bool
    web_lookup_daily_limit: int
    lookup_model: str
    price_search_usd_per_1k: float
    # Google Maps: what is around the business. On when there is a key.
    google_maps_api_key: str | None
    nearby_daily_limit: int
    price_places_usd_per_1k: float
    # things the owner forwards to customers
    # the owner's own app
    owner_host: str
    owner_port: int
    owner_url: str | None       # the HTTPS address owners open; invites and the session cookie use it
    one_port: int | None        # serve the owner's app, the customer pages and the webhook on this one port
                                # (hosts such as Render give exactly one and name it in PORT); no console
    session_days: int
    # the operator console's own sign-in, needed once the console is reachable from anywhere but this machine
    admin_user: str
    admin_password_hash: str | None   # from scripts/admin_secret.py --password; a plain ADMIN_PASSWORD is hashed at start-up
    admin_totp_secret: str | None     # base32, from scripts/admin_secret.py; the authenticator app's 6-digit code
    admin_allow_ips: tuple[str, ...]  # optional: the only addresses that may reach the console at all
    admin_session_days: int
    console_url: str | None           # https address of the console when Caddy serves it (ops.<domain>); secures the cookie
    console_behind_proxy: bool        # trust X-Forwarded-For from Caddy for rate limits, the allow-list and the audit trail
    vapid_private_key: str | None   # for push notifications; make one with scripts/make_vapid.py
    vapid_subject: str
    alert_webhook: str | None   # errors are posted here (Slack, Discord or any webhook that takes JSON)
    public_url: str | None      # the HTTPS address customers can open, for bill and payment pages
    share_secret: str           # signs those links, so nobody can make up one of their own

    @property
    def admin_ready(self) -> bool:
        """The console asks for a sign-in only when both secrets are set."""
        return bool(self.admin_password_hash and self.admin_totp_secret)

    @property
    def whatsapp_ready(self) -> bool:
        return bool(self.whatsapp_token and self.whatsapp_phone_number_id and self.whatsapp_app_secret
                    and self.whatsapp_verify_token)

    @property
    def telegram_ready(self) -> bool:
        return bool(self.telegram_bot_token)

    @property
    def vertex_ready(self) -> bool:
        return bool(self.vertex_credentials and self.vertex_project)

    @property
    def maps_ready(self) -> bool:
        return bool(self.google_maps_api_key)

    @property
    def chat_ready(self) -> bool:
        """True when the chosen chat model has what it needs to be called."""
        if self.ai_provider == "deepseek":
            return bool(self.deepseek_api_key and self.deepseek_base_url and self.deepseek_model)
        return self.vertex_ready

    def chat_cost_usd(self, tokens_in: int, tokens_out: int, cached: int = 0) -> float:
        """What a chat call cost. Input read from the provider's cache is charged at its own, lower rate."""
        cached = max(0, min(cached, tokens_in))
        return ((tokens_in - cached) * self.price_in_usd_per_mtok + cached * self.price_cached_in_usd_per_mtok
                + tokens_out * self.price_out_usd_per_mtok) / 1_000_000

    @property
    def sarvam_ready(self) -> bool:
        return bool(self.sarvam_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    env = _merged_env()

    def get(name: str, default: str | None = None) -> str | None:
        return env.get(name, default)

    def on(name: str, default: bool) -> bool:
        raw = get(name)
        return default if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")

    creds = _decode_credentials(get("VERTEX_CREDENTIALS"))
    project = get("VERTEX_PROJECT") or (creds or {}).get("project_id")
    # google, gemini and vertex all mean Google. Anything else that is not deepseek is taken as Google too.
    provider = "deepseek" if (get("AI_PROVIDER") or "google").strip().lower() == "deepseek" else "google"
    deepseek_model = (get("DEEPSEEK_MODEL") or "").strip() or None
    model = get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    google_model = model        # a web lookup always runs on Google, whichever model does the talking
    strong = get("GEMINI_MODEL_STRONG", model)
    if provider == "deepseek" and deepseek_model:
        model, strong = deepseek_model, get("DEEPSEEK_MODEL_STRONG", deepseek_model)
    # Per million tokens: input, output, input read from cache. For the cost meter; set your own if they differ.
    # Google: Gemini 3.5 Flash-Lite list prices as published on 2026-11-07 (they were assumed at 0.10 / 0.40
    # before, which made the meter read about a third of the real cost). DeepSeek: as hosted on Deploy.
    rates = {"google": ("0.30", "2.50", "0.03"), "deepseek": ("0.10", "0.35", "0.003")}[provider]
    price_in = float(get("PRICE_INPUT_USD_PER_MTOK", rates[0]))
    mcp_port = int(get("MCP_PORT", "8765"))
    # A host that runs the service tells it its own https address; Render does in RENDER_EXTERNAL_URL.
    own_address = (get("RENDER_EXTERNAL_URL") or "").rstrip("/") or None
    return Settings(
        database_url=get("DATABASE_URL", "postgresql://app_login:app_login@127.0.0.1:5433/brain"),
        database_admin_url=get("DATABASE_ADMIN_URL", "postgresql://postgres:postgres@127.0.0.1:5433/brain"),
        mcp_host=get("MCP_HOST", "127.0.0.1"),
        mcp_port=mcp_port,
        mcp_service_token=get("MCP_SERVICE_TOKEN") or secrets.token_urlsafe(32),
        stdio_seller=get("BRAIN_SELLER"),
        web_host=get("WEB_HOST", "127.0.0.1"),
        web_port=int(get("WEB_PORT", "8610")),
        brain_url=get("BRAIN_URL"),
        vertex_project=project,
        vertex_location=get("VERTEX_LOCATION", "global"),
        vertex_credentials=creds,
        ai_provider=provider,
        deepseek_api_key=(get("DEEPSEEK_API_KEY") or "").strip() or None,
        deepseek_base_url=(get("DEEPSEEK_BASE_URL") or "").strip() or None,
        deepseek_model=deepseek_model,
        deepseek_reasoning_effort=(get("DEEPSEEK_REASONING_EFFORT") or "").strip().lower() or None,
        gemini_model=model,
        gemini_model_strong=strong,
        gemini_thinking_level=get("GEMINI_THINKING_LEVEL"),
        embedding_model=get("EMBEDDING_MODEL", "gemini-embedding-2"),
        embedding_dims=int(get("EMBEDDING_DIMS", "768")),
        sarvam_api_key=get("SARVAM_API_KEY"),
        stt_model=get("SARVAM_STT_MODEL", "saaras:v4"),
        stt_mode=get("SARVAM_STT_MODE"),
        tts_model=get("SARVAM_TTS_MODEL", "bulbul:v3"),
        tts_speaker=get("SARVAM_TTS_SPEAKER"),
        budget_inr=float(get("AI_MONTHLY_BUDGET_INR", "1000")),
        # The rates below are estimates used only for the in-app cost meter.
        # Set them to your real contract rates.
        usd_inr=float(get("USD_INR", "88")),
        price_in_usd_per_mtok=price_in,
        price_out_usd_per_mtok=float(get("PRICE_OUTPUT_USD_PER_MTOK", rates[1])),
        price_cached_in_usd_per_mtok=float(get("PRICE_CACHED_INPUT_USD_PER_MTOK", rates[2] or str(price_in))),
        price_embed_usd_per_mtok=float(get("PRICE_EMBED_USD_PER_MTOK", "0.15")),
        stt_inr_per_hour=float(get("SARVAM_STT_INR_PER_HOUR", "30")),
        tts_inr_per_10k_chars=float(get("SARVAM_TTS_INR_PER_10K_CHARS", "30")),    # bulbul:v3 list price, 2026-11
        default_reminder_hour=int(get("DEFAULT_REMINDER_HOUR", "9")),
        auto_low_confidence=float(get("AUTO_LOW_CONFIDENCE", "0.8")),
        auto_money_confidence=float(get("AUTO_MONEY_CONFIDENCE", "0.85")),
        language_confidence_margin=_margins(get("LANGUAGE_CONFIDENCE_MARGIN", "")),
        large_qty=float(get("LARGE_QTY", "50")),
        semantic_wait_ms=int(get("SEMANTIC_WAIT_MS", "900")),
        whatsapp_token=get("WHATSAPP_TOKEN"),
        whatsapp_phone_number_id=get("WHATSAPP_PHONE_NUMBER_ID"),
        whatsapp_app_secret=get("WHATSAPP_APP_SECRET"),
        whatsapp_verify_token=get("WHATSAPP_VERIFY_TOKEN"),
        whatsapp_api_base=(get("WHATSAPP_API_BASE", "https://graph.facebook.com/v23.0") or "").rstrip("/"),
        whatsapp_host=get("WHATSAPP_HOST", "127.0.0.1"),
        whatsapp_port=int(get("WHATSAPP_PORT", "8620")),
        whatsapp_template=get("WHATSAPP_TEMPLATE"),
        whatsapp_template_language=get("WHATSAPP_TEMPLATE_LANGUAGE", "en"),
        telegram_bot_token=get("TELEGRAM_BOT_TOKEN"),
        telegram_webhook_secret=get("TELEGRAM_WEBHOOK_SECRET"),
        telegram_api_base=(get("TELEGRAM_API_BASE", "https://api.telegram.org") or "").rstrip("/"),
        telegram_mode=(get("TELEGRAM_MODE", "auto") or "auto").lower(),
        morning_brief=on("MORNING_BRIEF", True),
        morning_brief_hour=int(get("MORNING_BRIEF_HOUR", "8")),
        memory_pass=on("MEMORY_PASS", True),
        # A web lookup is Google Search through Gemini, so it is on by default only when Google is the chat model.
        web_lookup=on("WEB_LOOKUP", provider == "google"),
        web_lookup_daily_limit=int(get("WEB_LOOKUP_DAILY_LIMIT", "10")),
        lookup_model=get("GEMINI_MODEL_LOOKUP", google_model),
        # Search grounding is billed per grounded request. An estimate, like the rates above.
        # Google Search through Gemini: 5,000 searches a month free, then $14 per 1,000 (published 2026-11-07).
        price_search_usd_per_1k=float(get("PRICE_SEARCH_USD_PER_1K", "14")),
        google_maps_api_key=(get("GOOGLE_MAPS_API_KEY") or get("GOOGLE_MAPS") or "").strip() or None,
        nearby_daily_limit=int(get("NEARBY_DAILY_LIMIT", "10")),
        # A place search with ratings, at Google's India price: 7,000 a month free, then $10.50 per 1,000.
        price_places_usd_per_1k=float(get("PRICE_PLACES_USD_PER_1K", "10.5")),
        owner_host=get("OWNER_HOST", "127.0.0.1"),
        owner_port=int(get("OWNER_PORT", "8630")),
        owner_url=(get("OWNER_URL") or "").rstrip("/") or own_address,
        one_port=int(get("ONE_PORT") or get("PORT") or 0) or None,
        session_days=int(get("SESSION_DAYS", "60")),
        admin_user=(get("ADMIN_USER") or "admin").strip(),
        admin_password_hash=_admin_hash(get("ADMIN_PASSWORD_HASH"), get("ADMIN_PASSWORD")),
        admin_totp_secret=(get("ADMIN_TOTP_SECRET") or "").replace(" ", "").upper() or None,
        admin_allow_ips=tuple(x.strip() for x in (get("ADMIN_ALLOW_IPS") or "").split(",") if x.strip()),
        admin_session_days=int(get("ADMIN_SESSION_DAYS", "7")),
        console_url=(get("CONSOLE_URL") or "").rstrip("/") or None,
        console_behind_proxy=on("CONSOLE_BEHIND_PROXY", False),
        vapid_private_key=get("VAPID_PRIVATE_KEY"),
        vapid_subject=get("VAPID_SUBJECT", "mailto:admin@example.com"),
        alert_webhook=get("ALERT_WEBHOOK"),
        public_url=(get("PUBLIC_URL") or "").rstrip("/") or own_address,
        share_secret=get("SHARE_SECRET") or get("MCP_SERVICE_TOKEN") or _kept_secret(),
    )
