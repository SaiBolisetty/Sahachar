"""Voice, both ways, on Sarvam: speech to text for what the owner says, text to speech for
the reply."""
from __future__ import annotations

import base64
import json
import time
from typing import Any

import httpx

from mcp_server.config import Settings

STT_URL = "https://api.sarvam.ai/speech-to-text"
TTS_URL = "https://api.sarvam.ai/text-to-speech"

LANGUAGE_CODES = {"te": "te-IN", "hi": "hi-IN", "en": "en-IN", "ta": "ta-IN", "kn": "kn-IN", "ml": "ml-IN",
                  "mr": "mr-IN", "gu": "gu-IN", "bn": "bn-IN", "pa": "pa-IN", "od": "od-IN"}
SCRIPT_RANGES = (("te-IN", 0x0C00, 0x0C7F), ("hi-IN", 0x0900, 0x097F), ("ta-IN", 0x0B80, 0x0BFF),
                 ("kn-IN", 0x0C80, 0x0CFF), ("ml-IN", 0x0D00, 0x0D7F), ("bn-IN", 0x0980, 0x09FF),
                 ("gu-IN", 0x0A80, 0x0AFF), ("pa-IN", 0x0A00, 0x0A7F), ("od-IN", 0x0B00, 0x0B7F))


class SpeechError(RuntimeError):
    pass


def language_code(language: str | None) -> str:
    return LANGUAGE_CODES.get((language or "te")[:2].lower(), "te-IN")


def language_of_text(text: str, fallback: str) -> str:
    """Speak in the script the reply was written in; otherwise in the seller's language."""
    counts: dict[str, int] = {}
    for ch in text:
        cp = ord(ch)
        for code, lo, hi in SCRIPT_RANGES:
            if lo <= cp <= hi:
                counts[code] = counts.get(code, 0) + 1
    return max(counts, key=counts.get) if counts else fallback


class Speech:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0))

    @property
    def ready(self) -> bool:
        return self.settings.sarvam_ready

    async def close(self) -> None:
        await self._http.aclose()

    def _headers(self) -> dict[str, str]:
        if not self.ready:
            raise SpeechError("SARVAM_API_KEY is not set")
        return {"api-subscription-key": self.settings.sarvam_api_key or ""}

    async def transcribe(
        self, audio: bytes, filename: str = "audio.webm", content_type: str = "audio/webm",
        language: str | None = None, seconds: float | None = None, keyterms: list[str] | None = None,
    ) -> dict[str, Any]:
        """Audio in, text out. `language` is the seller's language; pass 'auto' to detect. `keyterms`
        are this owner's names (people, products, places): the recogniser is nudged towards them, so
        "Sunitha" comes back as Sunitha and not as a dictionary word."""
        data = {"model": self.settings.stt_model,
                "language_code": "unknown" if language == "auto" else language_code(language)}
        if self.settings.stt_mode:
            data["mode"] = self.settings.stt_mode
        terms = [t.strip()[:64] for t in (keyterms or []) if t and t.strip()][:50]
        if terms and self.settings.stt_model.startswith("saaras:v4"):
            data["keyterms"] = json.dumps(terms, ensure_ascii=False)
        started = time.perf_counter()
        response = await self._http.post(
            STT_URL, headers=self._headers(), data=data,
            files={"file": (filename, audio, content_type.split(";")[0] or "audio/webm")})
        ms = int((time.perf_counter() - started) * 1000)
        if response.status_code != 200:
            raise SpeechError(f"Sarvam speech-to-text {response.status_code}: {response.text[:300]}")
        body = response.json()
        return {
            "text": (body.get("transcript") or "").strip(),
            "language": body.get("language_code"),
            "language_probability": body.get("language_probability"),
            "model": self.settings.stt_model, "ms": ms, "seconds": seconds, "bytes": len(audio),
            "request_id": body.get("request_id"), "keyterms": len(terms) if "keyterms" in data else 0,
        }

    async def synthesize(self, text: str, language: str | None = None) -> bytes:
        """Text in, WAV bytes out."""
        code = language_of_text(text, language_code(language))
        payload: dict[str, Any] = {"text": text[:2400], "language_code": code, "model": self.settings.tts_model}
        if self.settings.tts_speaker:
            payload["speaker"] = self.settings.tts_speaker
        response = await self._http.post(TTS_URL, headers=self._headers(), json=payload)
        if response.status_code != 200:
            raise SpeechError(f"Sarvam text-to-speech {response.status_code}: {response.text[:300]}")
        audios = response.json().get("audios") or []
        if not audios:
            raise SpeechError("Sarvam text-to-speech returned no audio")
        return base64.b64decode(audios[0])
