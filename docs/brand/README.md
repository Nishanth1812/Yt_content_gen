# Sideplot brand guide

**Line:** Every story has a side plot.

## The idea

In the Sideplot wordmark, the dot of the `i` has wandered off to the side, leaving a short marigold trail behind it. That dot is the side plot. The rest of the system stays quiet so the eye always finds it.

## The mark

The standalone mark is the same letter `i` on its own: a heavy vertical stem with its dot escaped up and to the right on a thinner curved trail.

| Background | Use |
|---|---|
| Light or mixed surfaces, avatars, watermarks | `logo.svg` (ink tile, white stem, marigold trail and dot) |
| Dark ink surfaces, no tile | `logo-white.svg` (one colour, `#FFFFFF`) |
| Light white surfaces, no tile | `logo-ink.svg` (one colour, `#121A2B`) |
| Browser tabs and 16 to 32 px slots | `favicon.svg` (heavier stem, dot and trail so they survive small sizes) |
| Dark headers and banners | `wordmark-white.svg` |
| Light documents and print | `wordmark-ink.svg` |

- **Clear space:** keep at least the width of the `i` stem clear around all four sides of the mark or wordmark.
- **Minimum size:** 24 px for `logo.svg`, `logo-ink.svg` and `logo-white.svg`; 16 px for `favicon.svg`; 96 px wide for the wordmarks.

**Do not:**
1. Recolour the mark outside the five-colour palette or add gradients, glows or drop shadows.
2. Detach the trail from the top of the stem, or make it as thick as the stem.
3. Stretch, rotate, outline or crowd the wordmark against other text.

## Colour

Five flat colours only. Contrast ratios below are measured against Ink (`#121A2B`) using WCAG 2.1 relative luminance.

| Name | Hex | Use | Contrast on ink |
|---|---|---|---|
| Ink | `#121A2B` | Page, banner and tile backgrounds | 1.00:1 |
| Card | `#1D2945` | Quiet frames and elevated panels (not for text contrast) | 1.20:1 |
| Marigold | `#F5C542` | The wandering dot, its trail and primary buttons | 10.72:1 |
| White | `#FFFFFF` | Wordmark, headings and mark stem | 17.38:1 |
| Slate | `#A9B4C7` | Body copy, captions and quiet dividing lines | 8.31:1 |

Ink text on Marigold buttons measures **10.72:1**. Ink text on White measures **17.38:1**. Never set Marigold text on White (**1.62:1**); on light pages, use Marigold only for the dot and trail.

## Type

Use **Montserrat** everywhere. Font files live in `assets/fonts/`.

- **ExtraBold** (`Montserrat-ExtraBold.ttf`): the Sideplot name.
- **Bold** (`Montserrat-Bold.ttf`): headings, step titles and button labels.
- **Regular** (`Montserrat-Regular.ttf`): body copy, taglines and captions.

Convert all text inside SVG files to path outlines so every viewer renders the same letterforms. Use sentence case; avoid all-caps labels.

## Motion

One rule: **the travelling dot is the only thing that moves.** Animations play once, end on a complete still, and turn off cleanly under `prefers-reduced-motion: reduce`.

## Voice

Write short, plain sentences in sentence case. Let the story carry the tension; skip hype, filler, emoji and growth bait.

| Write this | Not this |
|---|---|
| `He answered his own voicemail.` | `YOU WON'T BELIEVE WHAT HAPPENED!! #viral #foryou` |
| `Monday, part 1` | `SIDEPLOT ORIGINAL — Part 1 of our insane series!` |
| `#shortstory #twist #mystery` | `#sideplot #fyp #trending` |
| One question and one follow or subscribe line in post text | A legal disclaimer block or promised follow-up date |

Never use the channel name as a tag or hashtag, and never put a disclaimer block in post text.

## Files

| File | Spec and use |
|---|---|
| [logo.svg](logo.svg) | Primary mark on ink tile (`128×128`) |
| [logo-ink.svg](logo-ink.svg) | One-colour ink mark, no tile (`112×112`) |
| [logo-white.svg](logo-white.svg) | One-colour white mark, no tile (`112×112`) |
| [favicon.svg](favicon.svg) | Heavier tile mark for 16 to 32 px |
| [wordmark-white.svg](wordmark-white.svg) | White wordmark with marigold dot, transparent background |
| [wordmark-ink.svg](wordmark-ink.svg) | Ink wordmark with marigold dot, transparent background |
| [banner.svg](banner.svg) | Animated README header (`1280×360`, CSS only) |
| [pipeline.svg](pipeline.svg) | Five-step pipeline with Check stop branch (`1280×340`) |
| [social-preview.png](social-preview.png) | GitHub social preview and Open Graph card (`1280×640`) |
| [channel/avatar.png](channel/avatar.png) | Full-bleed channel avatar, safe for circle crop (`800×800`) |
| [channel/youtube-banner.png](channel/youtube-banner.png) | YouTube channel art (`2560×1440`, content inside `1546×423`) |
| [channel/watermark.png](channel/watermark.png) | Transparent YouTube video watermark (`150×150`) |
| `showcase/` | Published story cover artwork |
