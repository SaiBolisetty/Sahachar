"""Sarvam text-to-speech for the films, with a cache and a hard spending cap.

Each spoken segment is one call. A clip is cached by its exact text, language, speaker and pace, so re-rendering
a film never pays twice. Before any call, the spend so far plus the call's price is checked against the cap
(FILM_VOICE_CAP_INR, default 60); over the cap, nothing is sent.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".cache" / "voice"
LEDGER = ROOT / ".cache" / "spend.json"
URL = "https://api.sarvam.ai/text-to-speech"
MODEL = "bulbul:v3"
RATE = 44100
INR_PER_10K = float(os.environ.get("SARVAM_TTS_INR_PER_10K_CHARS", "30"))
CAP = float(os.environ.get("FILM_VOICE_CAP_INR", "60"))


class OverBudget(RuntimeError):
    pass


def _key() -> str:
    if os.environ.get("SARVAM_API_KEY"):
        return os.environ["SARVAM_API_KEY"]
    env = ROOT.parent / ".env"
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith("SARVAM_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("SARVAM_API_KEY is not set")


def cost(text: str) -> float:
    return len(text) / 10000 * INR_PER_10K


def clip_path(text: str, lang: str, speaker: str, pace: float, temperature: float = 0.5) -> Path:
    tag = "" if temperature == 0.5 else f"|t{temperature}"
    h = hashlib.sha1(f"{MODEL}|{speaker}|{pace}|{lang}|{RATE}|{text}{tag}".encode()).hexdigest()[:20]
    return CACHE / f"{lang}-{speaker}-{h}.wav"


def ledger() -> dict:
    if LEDGER.exists():
        return json.loads(LEDGER.read_text(encoding="utf-8"))
    return {"calls": 0, "chars": 0, "inr": 0.0}


def synth(text: str, lang: str, speaker: str, pace: float = 1.0, temperature: float = 0.5) -> Path:
    path = clip_path(text, lang, speaker, pace, temperature)
    if path.exists():
        return path
    spent = ledger()
    price = cost(text)
    if spent["inr"] + price > CAP:
        raise OverBudget(f"stopping: ₹{spent['inr']:.2f} spent, this clip ₹{price:.2f}, cap ₹{CAP:.0f}")
    payload = {"text": text, "language_code": f"{lang}-IN", "model": MODEL, "speaker": speaker,
               "pace": pace, "speech_sample_rate": RATE, "temperature": temperature}
    for attempt in range(4):
        r = httpx.post(URL, headers={"api-subscription-key": _key()}, json=payload, timeout=90)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 + attempt * 3)
            continue
        break
    if r.status_code != 200:
        raise RuntimeError(f"Sarvam {r.status_code}: {r.text[:300]}")
    audio = base64.b64decode(r.json()["audios"][0])
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_bytes(audio)
    spent["calls"] += 1
    spent["chars"] += len(text)
    spent["inr"] = round(spent["inr"] + price, 4)
    LEDGER.write_text(json.dumps(spent, indent=1), encoding="utf-8")
    return path
