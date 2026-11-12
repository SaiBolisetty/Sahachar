"""Short voice samples so a person can choose the films' narrator by ear.

    python films/audition.py list     # Google's Chirp 3 HD voices for te-IN and en-IN (free)
    python films/audition.py make     # the samples, into films/out/audition/ (billed: Sarvam + Google, a few rupees)

Sarvam clips go through voice.py, so they count against the same spending cap.
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import httpx

sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import voice  # noqa: E402

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out" / "audition"
LINES = {
    "te": "ఆర్డర్లు WhatsApp చాట్లలో ఉంటాయి. ఎవరు ఎంత బాకీ అన్నది యజమాని తలలోనే ఉంటుంది.",
    "en": "Orders sit in WhatsApp chats. Who owes what lives in the owner's head.",
}
GOOGLE_VOICES = ["Aoede", "Kore", "Charon", "Puck"]          # two women, two men
SARVAM_VOICES = ["kavitha", "shubh", "ritu"]   # kavitha re-tuned, to hear whether the settings or the voice was at fault
GOOGLE_USD_PER_M = 30.0
USD_INR = 88.0


def _env() -> dict:
    env = {}
    for line in (ROOT.parent / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def _google():
    """Same credential reading as the app (mcp_server/config.py); never prints the credential."""
    sys.path.insert(0, str(ROOT.parent))
    from mcp_server.config import _decode_credentials
    from google.oauth2 import service_account
    import google.auth.transport.requests as tr
    env = _env()
    try:
        info = _decode_credentials(env.get("VERTEX_CREDENTIALS"))
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds.refresh(tr.Request())
    except Exception as e:  # noqa: BLE001 - the message could carry the credential, so it is not shown
        raise SystemExit(f"Google sign-in failed ({type(e).__name__})") from None
    project = env.get("VERTEX_PROJECT") or info.get("project_id")
    return {"Authorization": f"Bearer {creds.token}", "x-goog-user-project": project}


def google_voices(headers, lang):
    r = httpx.get("https://texttospeech.googleapis.com/v1/voices", params={"languageCode": f"{lang}-IN"},
                  headers=headers, timeout=30)
    if r.status_code != 200:
        raise SystemExit(f"Google {r.status_code}: {r.json().get('error', {}).get('message', r.text)[:400]}")
    return [(v["name"], v["ssmlGender"]) for v in r.json().get("voices", []) if "Chirp3-HD" in v["name"]]


def google_say(headers, lang, name, text) -> bytes:
    body = {"input": {"text": text}, "voice": {"languageCode": f"{lang}-IN", "name": f"{lang}-IN-Chirp3-HD-{name}"},
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": 44100}}
    r = httpx.post("https://texttospeech.googleapis.com/v1/text:synthesize", json=body, headers=headers, timeout=60)
    if r.status_code != 200:
        raise SystemExit(f"Google {r.status_code}: {r.text[:400]}")
    return base64.b64decode(r.json()["audioContent"])


def sarvam_say(lang, speaker, text) -> bytes:
    payload = {"text": text, "language_code": f"{lang}-IN", "model": voice.MODEL, "speaker": speaker,
               "pace": 1.0, "speech_sample_rate": voice.RATE, "temperature": 0.8}
    spent = voice.ledger()
    if spent["inr"] + voice.cost(text) > voice.CAP:
        raise voice.OverBudget("cap reached")
    r = httpx.post(voice.URL, headers={"api-subscription-key": voice._key()}, json=payload, timeout=90)
    if r.status_code != 200:
        raise SystemExit(f"Sarvam {r.status_code}: {r.text[:300]}")
    spent["calls"] += 1
    spent["chars"] += len(text)
    spent["inr"] = round(spent["inr"] + voice.cost(text), 4)
    voice.LEDGER.write_text(json.dumps(spent, indent=1), encoding="utf-8")
    return base64.b64decode(r.json()["audios"][0])


def main(cmd):
    try:
        headers = _google()
        google_voices(headers, "te")
    except SystemExit as e:
        if cmd == "list":
            raise
        print(f"skipping Google: {e}")
        headers = None
    if cmd == "list":
        for lang in ("te", "en"):
            vs = google_voices(headers, lang)
            print(f"{lang}-IN: {len(vs)} Chirp 3 HD voices:", ", ".join(f"{n.split('-')[-1]} ({g[0]})" for n, g in vs))
        return
    OUT.mkdir(parents=True, exist_ok=True)
    n, g_chars, s_before = 0, 0, voice.ledger()["inr"]
    for lang in ("te", "en"):
        have = {name.split("-")[-1] for name, _ in google_voices(headers, lang)} if headers else set()
        for name in GOOGLE_VOICES:
            if name in have:
                n += 1
                (OUT / f"{n:02d}-{lang}-google-{name}.wav").write_bytes(google_say(headers, lang, name, LINES[lang]))
                g_chars += len(LINES[lang])
        for sp in SARVAM_VOICES:
            n += 1
            (OUT / f"{n:02d}-{lang}-sarvam-{sp}.wav").write_bytes(sarvam_say(lang, sp, LINES[lang]))
    g_inr = g_chars / 1e6 * GOOGLE_USD_PER_M * USD_INR
    print(f"{n} samples in {OUT}")
    print(f"Google: {g_chars} chars, at most ₹{g_inr:.2f} (₹0 if inside the monthly free allowance)")
    print(f"Sarvam: ₹{voice.ledger()['inr'] - s_before:.2f}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "list")
