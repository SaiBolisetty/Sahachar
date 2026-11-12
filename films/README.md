# Sahachar films

Three films, each in Telugu and English, drawn in the product's own colours, type and logo
(`channels/web/static/brand/`, `docs/BRAND.md`) and narrated with Sarvam `bulbul:v3`.

| Film | Format | Files in `films/out/` |
|---|---|---|
| Team briefing: what is Sahachar? | 16:9, 1920×1080 | `sahachar-briefing-en.mp4`, `sahachar-briefing-te.mp4` |
| Vision & roadmap (draft, for discussion) | 16:9, 1920×1080 | `sahachar-roadmap-en.mp4`, `sahachar-roadmap-te.mp4` |
| Ad for owners | 9:16, 1080×1920 (phone, WhatsApp status, reels) | `sahachar-ad30-en.mp4`, `sahachar-ad30-te.mp4` |
| Explainer: A day with Sahachar | 16:9 | `sahachar-day-{en,te}.mp4` |
| Explainer: How Sahachar works | 16:9 | `sahachar-how-{en,te}.mp4` |
| Explainer: Six apps, one conversation | 16:9 | `sahachar-oneconvo-{en,te}.mp4` |
| Ads: Adagaleka, Amma's Avakaya, Shutter Down, It Remembers, Pandaga Rush, Khata to Conversation, Next Level | 9:16 | `sahachar-ad-<name>-{en,te}.mp4` |

The explainers and the seven ads are in `content_more.py`. Sahachar only ever talks to the owner, so in every film a
message for a customer is something it writes for the owner to forward, never something it sends itself.

## Changing a film
All words, on screen and spoken, are in `content.py` as `T(english, telugu)`. Each scene's `say` lists the
spoken segments; anything on screen marked `at: n` appears when segment n starts, so the picture follows the
voice. The owner's voice notes are a second voice (`OWNER(...)`, always Telugu).

```
python films/render.py plan                      # clips still to make, and their price
python films/render.py stills <film> <lang> --estimate   # check layouts for free, before any voice
python films/render.py voice                     # make the clips (billed; stops at FILM_VOICE_CAP_INR, default 60)
python films/render.py video <film|all> <en|te|all>
```

Clips are cached in `films/.cache/voice/` by their exact words, voice and pace, so only changed lines are
paid for again. Spend so far is in `films/.cache/spend.json`.

Needs `pip install playwright numpy httpx`, `python -m playwright install chromium`, and ffmpeg on the path.
Fonts load from Google Fonts at render time.

## Keep in mind
- Names and figures in the conversations are samples and say so on screen.
- The roadmap is a draft: every slide carries "Draft · for discussion"; Google for Startups and Sarvam AI are
  named as partners to approach, not as partnerships.
- Voices: `ritu` narrates, `shubh` speaks the owner's voice notes, both at temperature 0.8; chosen by ear from
  `python films/audition.py make` samples and set at the top of `content.py`.
