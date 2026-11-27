"""Make the voice notes the front page's try-it demo plays: one per trade, in Telugu, Hindi and English.

    .venv/Scripts/python scripts/make_demo_voices.py

Each line is the owner's spoken sentence shown in the demo (the `say` lines of DEMO in
channels/web/static/site/index.html); keep the two the same. Speech comes from Sarvam through
films/voice.py, which caches every clip by its text and stops before going over its spending cap, so
running this again costs nothing unless a line changed. FILM_VOICE_CAP_INR sets the cap (in rupees, for
everything the films have ever spent, these clips included). Writes static/site/voice/<trade>-<lang>.mp3.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from films.voice import cost, ledger, synth  # noqa: E402

OUT = ROOT / "channels" / "web" / "static" / "site" / "voice"
SPEAKER = "ritu"

LINES = {
    "te": {
        "pickles": "సునీతకి రెండు పెద్ద డబ్బాలు మామిడికాయ, రేపు డెలివరీ",
        "tailor": "లక్ష్మి బ్లౌజ్, ఛాతీ 36, చేతులు 12. శుక్రవారం ట్రయల్. 500 అడ్వాన్స్ ఇచ్చింది",
        "sweets": "దీపావళికి శర్మ గారికి 5 కిలోల కాజు కట్లీ, శుక్రవారం లోపు. 2000 అడ్వాన్స్",
        "hostel": "రూమ్ 4 లో రవి ఈ రోజు జాయిన్ అయ్యాడు. అద్దె 6500, డిపాజిట్ 10000 ఇచ్చాడు",
        "tiffin": "సురేష్ గారి ఆఫీసుకి రేపు 8 కి 40 ప్లేట్ల ఇడ్లీ. నెల చివర్లో ఇస్తారు",
    },
    "hi": {
        "pickles": "सुनीता को दो बड़े डिब्बे आम का अचार, कल डिलीवरी",
        "tailor": "लक्ष्मी का ब्लाउज़, छाती 36, बाँह 12। शुक्रवार को ट्रायल। 500 एडवांस दिया",
        "sweets": "दीवाली के लिए शर्मा जी को 5 किलो काजू कतली, शुक्रवार तक। 2000 एडवांस",
        "hostel": "कमरा 4 में आज रवि आया। किराया 6500, डिपॉज़िट 10000 दिया",
        "tiffin": "सुरेश जी के ऑफ़िस के लिए कल 8 बजे 40 प्लेट इडली। महीने के आख़िर में देंगे",
    },
    "en": {
        "pickles": "Two big jars of mango pickle for Sunitha, delivery tomorrow",
        "tailor": "Lakshmi blouse, chest 36, sleeve 12. Trial on Friday. She gave 500 advance",
        "sweets": "For Diwali, 5 kilo kaju katli for Sharma ji, by Friday. 2000 advance",
        "hostel": "Ravi joined room 4 today. Rent 6500, he paid 10000 deposit",
        "tiffin": "40 plates of idli for Suresh garu's office, tomorrow at 8. He pays at month end",
    },
}


def main() -> int:
    before = ledger()["inr"]
    total = sum(cost(t) for lang in LINES.values() for t in lang.values())
    print(f"15 lines, about ₹{total:.2f} if none is cached yet. Spent on voices so far: ₹{before:.2f}.")
    OUT.mkdir(parents=True, exist_ok=True)
    for lang, lines in LINES.items():
        for trade, text in lines.items():
            wav = synth(text, lang, SPEAKER, pace=1.0)
            mp3 = OUT / f"{trade}-{lang}.mp3"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-ac", "1", "-ar", "24000", "-b:a", "48k", str(mp3)],
                           check=True)
            print(f"  {mp3.name}  {mp3.stat().st_size // 1024} KB")
    print(f"Spent this run: ₹{ledger()['inr'] - before:.2f}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
