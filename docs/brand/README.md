# Sideplot brand guide

![The Sideplot cast on giant SIDEPLOT letters](banner.jpg)

**Line:** Crushes, lies and one angry bear.

## The idea

The brand is the cast. Every picture is made with the same characters, faces and lights as the episodes, so the channel page, the covers and this repository all look like one show. If a picture could belong to another channel, put Noah in it.

## Logo and icon

- **Logo:** SIDEPLOT in thick 3D letters, SIDE in white and PLOT in yellow, with a dark outline. Someone is usually standing on it.
- **Icon:** Noah's shocked face on the yellow sunburst. Use it for profile pictures, the video watermark and the browser tab. Keep the face large enough to read at 32 px.

Do not flatten the letters, recolour them or set them on a plain dark background.

## Colour

| Name | Hex | Use |
|---|---|---|
| Ink | `#1b1a22` | Every outline, and all text on colour |
| Caption yellow | `#ffd91f` | PLOT, caption boxes, main button |
| White | `#ffffff` | SIDE, speech bubbles |
| Sky | `#3fa4f5` | Noah, main background |
| Pink | `#ff5fa2` | Zara, crush moments, second button |
| Orange | `#ffab1f` | Tyler, trouble |
| Mint | `#2fc98a` | The bear, the teacher |
| Lilac | `#9a6bff` | Biscuit |

Backgrounds are always a two-tone sunburst of one colour. Text is ink on yellow, pink or white; never white text on yellow.

## Type

**Montserrat ExtraBold** for the logo, covers, captions and buttons. Covers tilt the words a few degrees and give them a thick ink outline. Longer text uses Montserrat Regular. The files are in `assets/fonts/`.

## Pictures

- One clear feeling per picture: shocked, proud, furious. No neutral faces.
- Ink borders and solid ink shadows, like a comic. No soft glows.
- Speech bubbles sound like a person at school, not an advert.

## Voice

| Write this | Not this |
|---|---|
| My crush's NAME is over my head 😳 | You won't believe what happened next!! |
| Never blush in this town | An emotional journey about young love |
| Whose name would your screen show? | Like, share and subscribe for more content |

Keep titles short. Never use the channel name as a tag or hashtag, and never put a disclaimer block in post text.

## Files

| File | Use |
|---|---|
| [banner.webp](banner.webp), [banner.jpg](banner.jpg) | README header, moving and still |
| [how-its-made.jpg](how-its-made.jpg) | The five steps as a comic |
| [cast/](cast) | One portrait per character |
| [social-preview.png](social-preview.png) | Link previews and the GitHub social image (`1280×640`) |
| [channel/avatar.png](channel/avatar.png) | YouTube and Instagram profile picture (`800×800`) |
| [channel/youtube-banner.jpg](channel/youtube-banner.jpg) | YouTube channel art (`2560×1440`, cast inside the centre `1546×423`) |
| [channel/watermark.png](channel/watermark.png) | YouTube video watermark (`150×150`) |
| [favicon.png](favicon.png) | Browser tab |
| [watch-on-youtube.png](watch-on-youtube.png), [follow-on-instagram.png](follow-on-instagram.png) | Link buttons |

## Making changes

Poses, colours and cameras are in `roblox/brand/scene.js`; the comic and buttons are in `roblox/brand/art.html`. Then, with the kits listed in the main README installed:

```powershell
python roblox/brand/build.py          # redraw everything in docs/brand
python roblox/brand/build.py avatar   # try one picture; it lands in roblox/videos/out/brand/shots
```
