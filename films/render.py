"""Render the Sahachar films to MP4 with Telugu or English narration.

    python films/render.py plan                      # what voice clips are still to be made, and their price
    python films/render.py voice [film] [lang]       # make the voice clips (billed to SARVAM_API_KEY, capped)
    python films/render.py stills <film> <lang> [--estimate]   # one PNG per scene, for checking the layout
    python films/render.py video <film> <lang>       # the MP4, in films/out/

films: briefing, roadmap, ad30, day, how, oneconvo, ad-adagaleka, ad-amma, ad-shutter, ad-remembers,
ad-pandaga, ad-khata, ad-nextlevel (or "all"); langs: en, te (or "all"), and hi for the films that have Hindi
words on every line (ad-amma, ad-adagaleka, ad-khata).
--estimate times scenes from text length instead of real clips, so layouts can be checked before paying.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from content import FILMS, NARRATOR, OWNER_VOICES, pick  # noqa: E402
import voice  # noqa: E402

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
BRAND = ROOT.parent / "channels" / "web" / "static" / "brand"
FPS = 30
# lead before the first words of a scene, gap between segments, tail after the last, first scene's lead,
# shortest scene, hold on the last frame; the ad is cut tighter
PACING = {"landscape": (0.6, 0.34, 0.95, 1.1, 3.2, 1.6), "portrait": (0.35, 0.22, 0.6, 0.6, 2.5, 1.2)}
SIZES = {"landscape": (1920, 1080), "portrait": (1080, 1920)}


def segments(scene: dict, lang: str):
    for s in scene["say"]:
        if "voice" in s:
            if lang == "hi" and s.get("hi"):
                yield s["hi"], "hi", OWNER_VOICES[s.get("who", "man")], "owner"
            else:
                yield s["text"], s["lang"], OWNER_VOICES[s.get("who", "man")], "owner"
        else:
            yield s[lang], lang, NARRATOR, "narrator"


def all_jobs(films, langs):
    for fid in films:
        for lang in langs:
            for sc in FILMS[fid]["scenes"]:
                yield from ((fid, lang, *seg) for seg in segments(sc, lang))


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        rate, n, ch, width = w.getframerate(), w.getnframes(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(n)
    assert width == 2, f"{path} is not 16-bit"
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    if rate != voice.RATE:
        x = np.linspace(0, len(a), int(len(a) * voice.RATE / rate), endpoint=False)
        a = np.interp(x, np.arange(len(a)), a)
    return a


def timeline(fid: str, lang: str, estimate: bool = False):
    film = FILMS[fid]
    LEAD, GAP, TAIL, FIRST_LEAD, MIN_SCENE, END_HOLD = PACING[film["format"]]
    t, scenes, placed = 0.0, [], []
    for i, raw in enumerate(film["scenes"]):
        start = t
        cur = t + (FIRST_LEAD if i == 0 else LEAD)
        cues = []
        for text, l, v, who in segments(raw, lang):
            if estimate:
                dur, clip = len(text) / (14.0 if l == "en" else 11.0), None
            else:
                clip = read_wav(voice.synth(text, l, v["speaker"], v["pace"], v["temperature"]))
                dur = len(clip) / voice.RATE
            cues.append({"t": round(cur, 3), "d": round(dur, 3), "who": who})
            if clip is not None:
                placed.append((cur, clip))
            cur += dur + GAP
        end = max(cur - GAP + TAIL + raw.get("hold", 0), start + MIN_SCENE)
        if i == len(film["scenes"]) - 1:
            end += END_HOLD
        scene = pick({k: v for k, v in raw.items() if k != "say"}, lang)
        scene.update(start=round(start, 3), end=round(end, 3), cues=cues)
        scenes.append(scene)
        t = end
    numbered = [s for s in scenes if s.get("num")]
    w, h = SIZES[film["format"]]
    spec = {"id": fid, "lang": lang, "format": film["format"], "w": w, "h": h, "total": round(t, 3),
            "foot": pick(film.get("foot"), lang), "count": max((s["num"] for s in numbered), default=0),
            "scenes": scenes, "symbol": (BRAND / "companion-symbol.svg").read_text(encoding="utf-8"),
            "brand": "../../channels/web/static/brand/"}
    return spec, placed


def mix(placed, total: float, path: Path):
    track = np.zeros(int((total + 0.5) * voice.RATE), dtype=np.float32)
    for at, clip in placed:
        i = int(at * voice.RATE)
        track[i:i + len(clip)] += clip[: len(track) - i]
    peak = float(np.abs(track).max()) or 1.0
    track = (track / peak * 0.89 * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(voice.RATE)
        w.writeframes(track.tobytes())


def open_stage(p, spec):
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": spec["w"], "height": spec["h"]}, device_scale_factor=1)
    page.on("console", lambda m: print("  [page]", m.text) if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: print("  [page error]", e))
    page.goto((ROOT / "stage" / "film.html").as_uri())
    page.evaluate("spec => window.build(spec)", spec)
    page.wait_for_function("window.ready === true", timeout=60000)
    return browser, page


def stills(fid: str, lang: str, estimate: bool):
    from playwright.sync_api import sync_playwright
    spec, _ = timeline(fid, lang, estimate)
    d = OUT / "stills"
    d.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser, page = open_stage(p, spec)
        for i, s in enumerate(spec["scenes"]):
            t = max(s["start"] + 0.5, s["end"] - 0.45)
            page.evaluate(f"window.seek({t})")
            page.screenshot(path=str(d / f"{fid}-{lang}-{i:02d}.png"))
        browser.close()
    print(f"{len(spec['scenes'])} stills in {d}  (total {spec['total']:.1f}s{', estimated' if estimate else ''})")


def video(fid: str, lang: str):
    from playwright.sync_api import sync_playwright
    spec, placed = timeline(fid, lang)
    OUT.mkdir(parents=True, exist_ok=True)
    wav = OUT / f".{fid}-{lang}.wav"
    mix(placed, spec["total"], wav)
    mp4 = OUT / f"sahachar-{fid}-{lang}.mp4"
    ff = shutil.which("ffmpeg") or "ffmpeg"
    cmd = [ff, "-y", "-loglevel", "error", "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", str(FPS), "-i", "-",
           "-i", str(wav), "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
           "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-shortest", "-movflags", "+faststart", str(mp4)]
    frames = int(spec["total"] * FPS)
    with sync_playwright() as p:
        browser, page = open_stage(p, spec)
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        for i in range(frames):
            page.evaluate(f"window.seek({i / FPS})")
            proc.stdin.write(page.screenshot(type="jpeg", quality=93))
            if i % (FPS * 10) == 0:
                print(f"  {fid}-{lang}: {i / FPS:.0f}s / {spec['total']:.0f}s", flush=True)
        proc.stdin.close()
        proc.wait()
        browser.close()
    wav.unlink(missing_ok=True)
    if proc.returncode:
        raise SystemExit(f"ffmpeg failed for {mp4}")
    print(f"done {mp4}  ({spec['total']:.1f}s)")


def main(argv):
    if not argv:
        print(__doc__)
        return
    cmd, rest = argv[0], [a for a in argv[1:] if not a.startswith("--")]
    estimate = "--estimate" in argv
    films = list(FILMS) if not rest or rest[0] == "all" else [rest[0]]
    langs = ["en", "te"] if len(rest) < 2 or rest[1] == "all" else [rest[1]]
    if cmd == "plan":
        todo = {}
        for fid, lang, text, l, v, who in all_jobs(films, langs):
            if not voice.clip_path(text, l, v["speaker"], v["pace"], v["temperature"]).exists():
                todo[(text, l, v["speaker"])] = voice.cost(text)
        chars = sum(len(k[0]) for k in todo)
        spent = voice.ledger()
        print(f"clips to make: {len(todo)}, {chars} characters, about ₹{sum(todo.values()):.2f} "
              f"at ₹{voice.INR_PER_10K:.0f} per 10,000 · spent so far ₹{spent['inr']:.2f} · cap ₹{voice.CAP:.0f}")
    elif cmd == "voice":
        n = 0
        for fid, lang, text, l, v, who in all_jobs(films, langs):
            voice.synth(text, l, v["speaker"], v["pace"], v["temperature"])
            n += 1
        s = voice.ledger()
        print(f"{n} clips ready · spent ₹{s['inr']:.2f} over {s['calls']} calls ({s['chars']} characters)")
    elif cmd == "stills":
        for fid in films:
            for lang in langs:
                stills(fid, lang, estimate)
    elif cmd == "video":
        for fid in films:
            for lang in langs:
                video(fid, lang)
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
