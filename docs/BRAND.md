# Sahachar — logo guidelines (compact)

Written for whoever puts the logo on a screen, a board or a bag. Masters live in `channels/web/static/brand/`.

## 1. The logo
- **Idea**: Sahachar is the one who walks with you. The mark is the companion: a haldi figure with a kumkum sash
  over one shoulder, on its feet beside you. It is a face the product can use, not a decoration.
- **Versions**: horizontal (`sahachar-horizontal-en.svg`, also `-te` Telugu and `-hi` Hindi) · stacked
  (`sahachar-stacked-en.svg`) · symbol only (`companion-symbol.svg`) · wordmark only (`sahachar-wordmark-en.svg`) ·
  for dark grounds (`sahachar-horizontal-en-dark.svg`, `sahachar-symbol-white.svg`) · one colour
  (`companion-mono.svg`, `sahachar-horizontal-black.svg`).
- **Small sizes**: the full figure, feet and all, is used down to 32 px (nav bars, headers, the sign-in card). Only
  below that — favicons, tab icons — use `companion-small.svg` (bigger eyes, no mouth, no feet). The app icon is
  `companion-icon.svg` (figure on a neelam tile) and `companion-icon-small.svg` for 16–48 px; PNGs in `icons/`.
- Every file is plain SVG with the type outlined; no fonts are needed to show the logo.

## 2. Clear space
Keep a clear zone of **one sash width** (the red band, about 12 % of the symbol's height) around the logo on all
sides. It scales with the logo; never a fixed number of pixels.

## 3. Minimum size
| Version | Screen | Print |
|---|---|---|
| Horizontal | 120 px wide | 30 mm wide |
| Stacked | 96 px wide | 24 mm wide |
| Symbol | 16 px (use the small cut below 48 px) | 6 mm |

## 4. Colour
| Name | HEX | RGB | Use |
|---|---|---|---|
| Haldi | #FFC21A | 255 194 26 | the figure; the one action colour in the product |
| Kumkum | #C3261B | 195 38 27 | the sash; what is owed or late in the product |
| Ink | #1A1611 | 26 22 17 | eyes, mouth, feet, wordmark |
| Neelam | #1D3A8A | 29 58 138 | the icon tile; bands in the product |
| Cream | #FFF6D9 | 255 246 217 | the wordmark on dark grounds |

Approved pairs: full colour on white or cream · full colour with cream wordmark on ink or neelam · one-colour ink on
white · one-colour white on ink/neelam. On photographs use the icon tile or the one-colour white version on a calm area.

## 5. Typography
- Wordmark: Baloo 2 ExtraBold, outlined (Telugu: Baloo Tammudu 2; Hindi: Baloo 2 Devanagari). Both are SIL Open
  Font Licence, which allows logo use.
- Product and page type: Baloo 2 for headings, Hind / Hind Guntur for reading, system fallbacks as in `ui.css`.

## 6. Don'ts
Don't stretch, squash or rotate · don't recolour outside the palette · don't put the haldi figure on a haldi ground
(use the tile) · don't add shadows, outlines or gradients · don't move the sash, change the face or add accessories ·
don't rearrange or resize the parts of a lockup · don't retype the wordmark in any font.

## 7. The character in motion
The companion may blink, nod, lean toward the speaker and look up when listening. It never speaks in a bubble of
its own on the logo; in the app, the reply text is its voice. Keep animations under half a second and respect
`prefers-reduced-motion`.

## 8. Open items
- Trademark search in classes 9, 35 and 42, and a reverse-image search, before the first public use.
- Domains: sahachar.ai (free at the time of writing), sahachar.app, getsahachar.com; backorder sahachar.in.
- Print masters (PDF/EPS) can be exported from the SVGs by any vector editor; strokes in the colour master are
  already expanded except the mouth, which a printer's editor should outline.
