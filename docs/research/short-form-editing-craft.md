# Short-Form Editing Craft: Design System Research (2025–2026)

Research for AI-narrated 9:16 shorts (YouTube Shorts + Instagram Reels) — typography, captions, safe areas, motion, color, pacing, thumbnails, storytelling, and tooling.
Compiled: 2026-10-19. All pixel numbers assume a **1080 × 1920 (9:16)** master.

---

## 1. CAPTIONS — evidence, style, typography, placement

### 1.1 Do captions lift retention? (studies)

| Finding | Source |
|---|---|
| 80% more likely to finish video when captions available; 69% watch muted in public | Verizon Media / Publicis Media, n=5,616 US adults, 2019 (still the most-cited; no newer published measurement) |
| Captioned FB video A/B: +16% reach, +17% reactions, −15% shares when captions removed, −4% views, −18% 10s views, −26% CTA clicks | AI Media whitepaper aggregation |
| +12% average view time (Facebook internal); A&W Canada reported +25% watch time | 3Play Media |
| DDN YouTube study: +7.32% views overall, +13.48% in first 14 days | Discovery Digital Networks controlled study via 3Play |
| PLYMedia: +40% views, 80% more likely to watch to completion | PLYMedia via Crisp |
| Creator A/B (Reddit): completion 28% → 46%, +31% watch time | Reddit creator survey via TranscribeTube |
| TikTok research: captions boost viewer affinity +95%, recall +58%, likability +31% | TikTok via Wistia |
| 85% of Reels/FB video watched with sound off; ~80% IG Stories muted | Instagram/Meta internal |
| Burned-in captions lift Shorts retention ~15–25% (creator-facing estimate) | OpusPro |
| Animated word-by-word captions outperform static text overlays; static blocks get "skimmed" | videocaptions.ai, Braiv, SoCaptions |

**Bottom line:** on muted autoplay feeds burned-in captions are the primary narrative surface, not an accessibility afterthought. Uploaded SRT files *do not show* on autoplay previews and get stripped on cross-posts — burn them in for short-form. Ship an SRT alongside for indexing/accessibility anyway.

**Mechanism of word-by-word ("karaoke") captions:** each highlight is on-screen motion synced to speech → the eye keeps a moving target instead of a skimmable paragraph. Progressive highlighting guides attention in the same direction as speech (eye-tracking on reading comprehension). Popularized by Alex Hormozi-style "flash" captions (all-caps, high-contrast groups, active word pops in accent color); CapCut brought lyric animation to mobile; now the default caption language of TikTok/Reels/Shorts.
**Timing precision matters:** Whisper-level word timestamps are the foundation; a >100 ms offset is visibly noticeable because the highlight sweep conflicts with audio.

### 1.2 Safe areas (1080×1920)

No single "official" figure exists for organic Shorts/Reels; Meta publishes percentages for **Reels ads**: 14% top, 35% bottom, 6% sides. Third-party UI-measurement templates agree closely:

| Platform | Top UI | Bottom UI | Right rail | Left | Published-by |
|---|---|---|---|---|---|
| YouTube Shorts | 100–180 px (progress bar/search/camera) | 380 px (channel name, title, Subscribe) | 140 px (Like/Dislike/Comment/Share/Remix stack) | 60 px | safearea.video 2026 template |
| Instagram Reels | 150 px (back button, Meta UI) | 420 px (username, caption, audio bar, nav) | 130 px (Like/Comment/Share/sticker rail) | 60 px | safearea.video 2026 template |
| TikTok (reference) | 150 px | 335 px (400 px for Spark Ads) | 140 px | 60 px | safearea.video |

Other measured variants (directionally the same, use as a range):
- revid.ai Shorts checker: safe inner box **840 × 960 px**, top 288 / bottom 672 / left 48 / right 192 — follows "Google guidance for vertical video (15% top, 35% bottom, 4% left, 18% right)". Their caption band: **y 900–1,248, centered on x=468** (safe area's center is 72 px left of frame center because the button rail is so wide).
- Meta's own Reels-ad numbers on 1080×1920: top ≈ 269 px, bottom ≈ 672 px (40% if ad disclaimer), sides ≈ 65 px each → usable box ≈ **950 × 979 px**.
- Blitzcut's per-platform dead zones: Shorts top ~120 / bottom ~300 / right ~48; Reels bottom 310–450 (expanded late 2025); "union" cross-post suggestion: keep all text inside a **~900 × 1400 px** centered rectangle.

**Practical cross-platform spec for our pipeline** (design once, post everywhere):
- Never place critical text in: top **270 px**, bottom **670 px**, right **180 px** (cross-platform union, most conservative).
- If rendering per-platform: bottom clearance 380 px (Shorts) / 420 px (Reels); right 140–160 px; top 120–150 px.
- Caption band: **y = 900–1150 px**, block center ≈ **y = 1000 (52% from top)**; hard floor: lowest caption pixel above y = 1250 (65%).
- Alternative "lower-middle" band seen in creator guides: y = 1200–1300 with bottom edge above 1550 — slightly riskier on Reels.
- Never center captions on the full 1080 frame center; center on the safe box (x ≈ 470–490).

### 1.3 Typography

Fonts that actually survive feed compression and phone screens (share: native heavy weight, large x-height, controlled width, can take a 3–6 px outline without clogging):

| Font | Role | Notes |
|---|---|---|
| **Montserrat ExtraBold/Black** | Default caption font, 2026 consensus #1 | Free (OFL); geometric, wide, survives stroke |
| **Inter Bold/Black** | Dense dialogue / data over UI footage | Designed for screens; single-word karaoke |
| **Poppins Bold** | Softer lifestyle look | Bump size +5–8% vs Montserrat |
| **Anton** | Hook cards + keyword emphasis only | Single condensed heavy weight; bad for full sentences |
| **Archivo Black** | Hype/emphasis words | Wider blockier Impact alternative |
| **Bebas Neue / TikTok Sans** | All-caps hooks; native TikTok look | TikTok Sans on Google Fonts since Jul 2025 |

Avoid: thin weights, scripts, delicate serifs — thin strokes disappear in 30% of compressed frames.

**Sizes at 1080 × 1920 (px):**

| Tier | px | Use |
|---|---|---|
| Minimum | 48 | avoid for primary captions |
| Comfortable minimum | 55–56 | dense content |
| **Standard** | **60–75** | almost everything (≈ 6–8% of frame width) |
| Energy/hype | 75–95 | fitness, motivation |
| Hard cap | 100 | — |
| Karaoke single-word pop (condensed font, anchor-fixed) | 110–130 | Anton-style pop captions |

(1 pt ≈ 1.333 px; 60 px ≈ 45 pt.)

**Colors (hex), from tool presets & open-source renderers:**
- Base text: `#FFFFFF`
- Active-word highlight: warm yellow **`#FFD700` / `#FFD400` / `#FFE000` / `#F5D90A`** (the classic "Hormozi yellow") — or brand accent: saturated pink/cyan
- Outline/stroke: `#000000` / `#0A0A0A`, 3–6 px, or a 60%-opacity black plate
- Rule: **one accent color only** — multiple emphasis colors destroy the emphasis signal
- Invert for light footage: dark text `#1A1A1A` with white stroke, or soft cream `#FFF8F0`
- Contrast floor: WCAG 4.5:1 for small text, 3:1 for large text (captions are large text; aim ≥ 4.5:1 anyway)

**Caption chunking & timing:**
- **2–5 words per card** (3 is the sweet spot for karaoke; 2–4 for beast-style); max 2 lines
- **24–28 characters per line** short-form (38–42 long-form); reading-rate ceiling ≈ **17 chars/sec**
- Minimum cue duration: **0.7–1.0 s**; pages switch every **~1.1–1.2 s** (Remotion default `combineTokensWithinMilliseconds: 1100–1200`)
- Entrance 100–250 ms with ease-out (cubic-bezier(0.22, 1, 0.36, 1)); **no exit animation** (cut straight off)
- Pause ≥ 0.6 s → clear the screen (don't freeze a stale word); or break line on silence
- ALL CAPS only for deliberate shout-style / emphasis keywords; regular case for body
- B2B case study: switching full-sentence auto-captions → 3-word chunks with one keyword emphasized raised avg watch time **+19%** and completion **+8 pts** (Media Strategy Lab)

**Placement evidence — bottom vs center-top:**
- The "lower third" rule comes from 16:9 broadcast; in 9:16 the lower third *is the platform UI zone* (username, caption text, buttons) and the right edge has the action rail
- Section 508 guidance: on-screen text should live in the top two-thirds precisely because of bottom-third captions
- Consensus for shorts: **middle band (~52–58% from top), below the face, above the UI**; center-aligned (matches center framing of vertical content)
- Moats: verify band ≠ face on every shot; one fixed anchor position for the whole video (jumping captions read as amateur)

**The "arm's length / 3-second" test:** billboard rule of thumb inverted — glance at the frame at phone distance for 3 s; anything unreadable gets bigger. Working floor: ≥ 48 px at 1080 (6% width) with ≥ 4.5:1 contrast + 3–6 px stroke; WCAG: WCAG fixes no absolute px floor but 3:1/4.5:1 contrast thresholds; 60–75 px + black stroke passes on every background. Check exports at ~25–35% zoom (thumbnail size ≈ 320 px wide feed render).

---

## 2. VISUAL EDITING CRAFT

### 2.1 Hook / first frame (the 0–3s war)
- Meta: users form an impression in **1.7 s**; TikTok internal: **63%** of top videos expose the hook in the first 3 s; Shorts videos that front-load the core premise in the first **2 s** get **+38%** swipe-through (Later/Meta data)
- Decision windows: TikTok ≈ 1.3 s, Shorts ≈ **2.1 s** (slower swipe mechanic), LinkedIn 0.8 s (Green Frog Labs synthesis)
- 50–60% of all drop-off happens in the first 3 s (OpusPro); 87% of 1M+ view Shorts open with a hook in the first 1.2 s; failed Shorts average a 2.8 s "dead zone" before engagement (Eliro, 500-Short test set)
- Generic greeting openers ("hey guys...") average **−23% retention** (vidIQ 2025)
- **3-second retention pass thresholds:** TikTok >70%, Reels >65%, **Shorts >60%** (Dash Hudson 2025 benchmarks); below 50/45/40% = dead hook
- Shorts specify: hook is a **two-part system** (thumbnail in browse shelf + first frame in feed). Best Shorts combo: authority interrupt with a specific number (0–2 s) + promise of framework (2–4 s)
- **3-layer hook stack** (the best clips use all three): visual hook (frame 1 — most striking image, motion or face) + text hook (caption carries the promise for muted viewers from word 1) + verbal/audio hook (line 1). Layered hook ≈ 3× the 3-second hold vs single-layer
- Faces/motion in frame 1 beat static openers (Wistia: presenter in first 10 s → +47% completion); AI content gets skimpiest patience — make the first cut by **2–4 s**
- Cut the intro entirely: start with what was the "middle" content. The best hook is usually buried deep in the script, not the setup line

### 2.2 Shot duration & cut rhythm (data-backed)
- High-performing Shorts average **1 cut every 2–4 s** (OpusPro/creator data); Reels: cut/visual change every **1.5–3 s**
- **Never let a static shot run past 4 s** — the "danger zone" where scroll-away spikes (multiple independent sources: KometMedia, OpusPro)
- Cuts per second: TikTok/Reels organic runs **0.6–0.9 CPS**; Shorts target **0.4–0.7 CPS** (≈0.5); sustained >0.8–1.0 CPS = cognitive overload, hurts completion — fast pacing only in the hook
- Pattern interrupt (cut, zoom punch, b-roll insert, caption pop, SFX) every **2–4 s**: videos with an interrupt roughly every 4 s hold **~58%** retention vs **~41%** for a static talking-head (iart-ai synthesis)
- Calibrated targets (KometMedia): <20 s video → cut every 1.5–2 s, 90–100% completion target; 21–34 s → 2–3 s; 35–60 s → 2–4 s; 60 s+ → 3–5 s + a mid-video re-hook at ~15 s and ~30 s
- MrBeast production doc + editor interviews (85–90% channel retention): cut every 2–3 s, no shot over 4 s, zoom transitions on key moments test positive. Caveat: MrBeast himself publicly walked back hyper-fast "retention editing" (WaPo, 2024) — rhythm over reflex; a stretched fast-cut template hurts when every video looks like that
- Classical Hollywood ≈ 3–7 s avg shot length; modern action 1–3 s; grabbing footage: generate 6 s to use the best 4 (AI-gen sweet spot 4–6 s)

### 2.3 "Frozen scene" / boring-footage penalties (our pipeline's known failure)
- Anything static >4 s reads as low-effort; the retention curve registers an "early cliff". Fixes that don't need new footage: alternate zoom state between shots (wide→mid→close), 105–110% push-ins, horizontal drift pans, cut to a different scene every 2–4 s, caption pops and SFX as micro-interrupts, reframing stock 9:16 with different crop per use so no clip visually repeats
- The cheapest pattern-interrupt inventory for narrated shorts: [hard cut to new scene] > [zoom punch] > [b-roll insert] > [caption emphasis pop] > [SFX sting]. Order by strength; don't stack everything at once

### 2.4 Ken Burns / slow zoom
- The effect exists specifically to make stills engaging: slow zoom-in = intimacy/anticipation; zoom-out reveals context; pan = connection between subjects (Ken Burns canon, Kapwing/WeVideo guides)
- **Helps** when: (1) it's the only motion (still-image scene), (2) duration ≤ 2–4 s per move, (3) zoom ≤ ~1.3× per shot, (4) it ends on a changed framing so the next cut feels intentional, (5) direction varies between shots (push in / drift left / pull out)
- **Hurts** when: constant same-direction zoom every shot (reads as a screensaver), >1.4× zoom across >4–5 s (caricature), or when even synthetic footage exists — a moving frame always beats a moving crop. Vary the moves; never reuse one Ken-Burns trajectory across all images
- FFmpeg recipe: scale 110% + `zoompan` (z='zoom+0.0008~0.0015/frame', x/y drift ≤ 6% of frame over the shot), or the Python `burns` package (push/drift paths, ease-in-out, 1.3–1.4× end zoom)

### 2.5 Color grading for mobile (9:16)
Vertical/mobile-first grading mindset (aaapresets DaVinci vertical-canvas guide, creator-facing):
1. Normalize exposure/WB first (scopes: waveform/parade), then style — never LUT over broken basics
2. **Contrast you can see in 2 s**: gentle S-curve, protect toe/shoulder, boost **midtone separation** — soft/flat contrast reads as "cheap" on a phone while over-contrast clips
3. Slight **saturation bump** (+10–15% vibrance): phone OLEDs are vivid; undersaturated looks dull in-feed, over-saturated looks synthetic (watch reds/skin)
4. **Lift shadows rather than crush blacks**: crushed blacks kill detail on phone brightness ranges
5. One "hero hue" per scene; tame competes (lower blue luminance if the sky fights the subject; narrow muddy greens)
6. Skin first, style second; mild texture/contrast on faces; avoid over-sharpening (compression halos)
7. **Test at 50% and 100% phone brightness** — vertical content is judged on-device
8. LUT/style layer at ~70–80% intensity; one repeatable look: fixed contrast shape + fixed skin bias + fixed greens/blues treatment
- Profile presets by content type (FFmpeg `eq`/`curves` recipes, AiAgencyNow skill): lifestyle/social = `contrast 1.15, saturation 1.2` (high-energy) or `contrast 1.05, saturation 1.08` (warm/inviting, shadows lifted +0.01)
- 8-bit delivery, BT.709; grade 10-bit where possible

### 2.6 Stock footage (Pexels) — "generic stock look" and fixes
The problem: overused popular clips, wrong-vertical crops, no motion continuity, sound-off emptiness. What top shorts do differently (EdicionVideoPro 2026 guide + creator conventions):
- Choose vertical-native (Pexels has 9:16 vertical filter; Coverr ships vertical) or reframe horizontal 4K → 9:16 aggressively (crop is a feature — it *removes* the stock watermark of mediocrity)
- Sort by *recent* + use unpopular-but-specific queries (top clips are used by everyone)
- Layer: grade for consistency across sources (one LUT at 70%), add a music/SFX bed immediately — silent stock is dead on mute
- Motion: every stock clip gets an entry move (zoom punch / push-in) and exits before the 4 s ceiling
- Keep stock for establishing/nature/real-people; generate or draw anything brand-specific
- Hybrid data point: 73% of pros use classic stock, 18% add AI video as supplement

### 2.7 Sound design
Why it matters: sound moves attention faster than picture (Mark Studios retention guide); narration + SFX + music bed = perceived production quality, and good audio mix is what makes captioned-on-mute feeds *turn the sound on* (37% of viewers in Verizon study said captions encouraged turning sound on).
Levels (industry consensus for creator video):
- **Integrate/loudness target: −14 LUFS** (YouTube/Spotify normalize to about this); music mastered ~−14 LUFS, TV −23, film −24–27
- Voiceover: peaks **−6 to −12 dBFS**, light compression, de-ess; dialogue usually the loudest element
- Music bed: **~10–20 dB under dialogue** (≈ −20 to −25 dBFS) with ducking under narration; SFX between −20 (ambient/footsteps) and −10 dBFS (hits/impacts), peaks louder
- True peak ceiling −1 dBTP; check integrated LUFS after mix, not just peaks
- No dead air: music has zero gaps across the short; SFX sting on every major cut/zoom punch (whoosh/pop/impact) sells the transition — cheap layer, huge "premium feel" effect

---

## 3. THUMBNAIL / COVER (Shorts)

- Shorts cover = **9:16, 1080 × 1920**, renders at ~80 × 140 px on the Shorts shelf and ~320 px wide in search; custom thumbnails (YouTube Partner Program, desktop Studio since 2025 rollout) generate **+85% CTR in Search vs auto-frame** — but **0% impact inside the Shorts feed itself** (browse shelf is autoplay; custom thumb matters for search/browse/hashtag pages) (shortgenius 500-Short test)
- Rules: **2–3 words max** of high-contrast text (some sources: 1–3; regular long-form allows 3–5), bold sans (heavy Montserrat/Anton/Archivo Black), one focal subject/face in the **upper-middle third**, text lower-third **above the safe zone** (bottom ~15% gets covered by title/handle on search cards)
- Keep face/text/logo inside the central **~900 × 1160 px** window (vidIQ Shorts-thumbnail guide); extreme-simplicity rule: one face OR one object + max-3 words + highest-contrast background (single saturated color field — electric blue / hot pink / lime reads best in a packed shelf)
- Face guidance (2026 trend): exaggerated "shocked" faces losing ground in education/tech; genuine micro-expressions winning; contrast & simplicity skirt the "clickbait-face" AI-slop detection (YouTube's 2025–26 authenticity push)
- Color: bright saturated backgrounds (yellow/orange/electric blue) dominate CTR studies; avoid thumbnails that blend with YouTube's white/dark UI or red-text clichés
- A/B: YouTube **Test & Compare still does not support Shorts** (as of 2026) — test by posting separately or via TubeBuddy-style tools on the 16:9 layer if cross-posting. Metrics to read: CTR per traffic source (Search/Browse/Suggested), and search-surface impressions vs Shorts-feed impressions
- Verification ritual: **squint test at ~320 px wide** (and 80 px for shelf): if the line isn't read instantly at both, the type is too small/detail too fine

---

## 4. STORYTELLING CRAFT (narrated shorts)

### 4.1 Structure: hook → loop → payoff → loop back
The canonical high-retention arc (WATCH framework, iart-ai short-form skill, Think Media's Molt):
1. **Hook (0–1 s):** most striking frame + line 1; open one loop; never answer it here
2. **Setup/payoff promise (1–4 s):** restate what's coming (stakes, or the promise); re-hook at 5–7 s ("and the part nobody tells you is…") — scripts lose 20–30% of viewers between hook and first body beat
3. **Body (4–17 s on a 20 s short): value-beats; open small micro-loops each beat ("but what actually made it work is..."), close each with the next beat; one idea per beat; "But"-pivot between setup and insight
4. **Payoff (17–20 s): close the big loop with maximum intensity — the payoff must match the hook's promise or the mid-video cliff punishes the bait-and-switch
5. **CTA / loop (last ~2 s):** feed back to frame 0 (matched first/last frame = seamless loop, inflates APV > 100%) or a single value-tied CTA ("for the full list…"). ~15–35 s sweet spot; loop/replay weighted positively by YouTube

**Hook taxonomy** (combined from Green Frog Labs, Socialync, Eliro, Spotlight-Revenue):
- Bold claim / contradiction ("Posting 3× a day is destroying your channel")
- Question / curiosity gap (specific, not yes/no)
- Pattern interrupt / incomplete visual (unresolved image, 0.5–1.5 s)
- Mid-story drop (start at the drama midpoint)
- Proof-first / result tease (show the outcome, hide the method)
- Authority interrupt w/ specific number (best for Shorts)
- Myth-buster, direct challenge, time-pressure
- Combine ≤ 2 types per hook; the hook is a contract — over-promise = early-drop bait-and-switch signal the algorithm suppresses

**6–8 beat micro-story budget (60 s AI-narrated short, ≈ 125–150 words @ ~2 words/s):**
`HOOK (0–2s) → PROMISE (2–5s) → RE-HOOK (5–8s) → BEAT 1 (8–15s) → BEAT 2 (15–22s) → BEAT 3 (22–30s) → TWIST/CLIMAX (30–45s) → PAYOFF+LOOP (45–60s)`
— scale for shorter runtimes by collapsing beats 2–3; never lengthen the hook.

### 4.2 Retention curve expectations
- Benchmarks (2025–26 third-party): median YouTube Short APV ≈ **45%** (quso.ai); vidIQ dataset average ≈ **73.6%**; length targets: <15 s → 60%+, 15–30 s → 55%+, 30–60 s → 45%+, 50–60 s Shorts reach ~76% completion (ShortsIntel)
- Shape targets: hold **≥80% at the 3-s mark**, ≥60% at midpoint, APV ≥70% overall; healthy curve = gentle decline, no sharp stair-steps. APV >100% = loop/replay behavior (strongest positive signal)
- Diagnosis mapping: cliff at 0–5 s = hook; cliff at 5–10 s = weak setup/re-hook; mid-video bleed = pacing sag → tighten or add re-hook; upspikes = rewatched moments (repeat that beat in future shorts)

### 4.3 Comment bait & share triggers (what actually works in 2026)
- **Penalized:** "type YES", "share if you love X", tag-bait — platforms 2026 suppress forced engagement; accounts relying on it lost **40–60% organic reach in weeks** (Spencer Locke). Comment-free "engagement" produces inflated metrics → suppressed
- **Works:** low-stakes **pick-a-side** prompts (A/B one-word answers), **myth-busting** invites corrections, relatable pain-questions, deliberate "Easter-egg plants" (odd visual detail that commenters point out — the Anna Paul "toes" effect), controversial-but-honest semi-ridiculous claims
- Structurally: `hook → prompt → constraint (make answering easy) → payoff promise → reply fast → second video built from best comments` (The Company Marketing)
- **Send/saves:** mechanisms — practically-useful list ("send this to someone who…"), identity signaling (insider/privileged knowledge), high-share emotion. On Reels, saves are a strong feed signal — the "save-worthy checklist" format is disproportionately rewarded. Sends per reach correlate with overall reach (Green Frog Labs)

---

## 5. WORKFLOW / TOOLING BENCHMARKS

### 5.1 State of the art in commercial AI caption tools
| Tool | What it's best at | Notes |
|---|---|---|
| **Submagic** | Best-in-class animated captions | 35+ animated presets (word highlight/bounce/fade), brand kits, auto b-roll, zooms, 99%-accuracy transcription claim across 123 langs; ~$20/mo |
| **Captions.ai** | Mobile-first caption tool + eye-contact AI | Highly customizable animated subs, "speechSync"; price $9.99–24.99 |
| **Opus Clip** | AI clipping from long video + virality score | Caption styling weaker; creators commonly re-caption in Submagic after; branding templates limited |
| **Descript** | Text-based editing of the transcript drives the edit | CapCut-style presets; studio sound/eye contact — the workflow reference for text-driven edits |
| **Veed / CapCut** | Accessible tools, decent caption presets | CapCut "auto captions" presets = the de-facto style vocabulary (pop/karaoke/beast) |
Common feature list to match: word-level karaoke highlight, keyword auto-emphasis, brand template lock (font/color/animation), safe-zone-aware placement, filler-word removal, auto-emoji (optional), b-roll insert, zoom punches on keywords.

### 5.2 Open-source caption renderers to adopt
Our stack is Python + ffmpeg → the **ASS/libass path** is a direct fit:
- **ASS + libass via ffmpeg** is the production-grade way: karaoke tags `\k`/`\kf`/`\ko` (centiseconds!), `<font color>` spans for word highlight, fixed `PlayResX/PlayResY=1080,1920`, `Alignment=5/2`, `outline=3–6`, `shadow=0–1`. Burn: `ffmpeg -i in.mp4 -vf "ass=captions.ass" -c:a copy out.mp4`. (SRT cannot hold styling; drawtext cannot do karaoke.)
- **De-facto architecture** used by multiple projects (captionburn, sebetancurch/auto-caption, DorXmoon/karaoke-subs, mateusz-kow/auto-subs, Fats403/remotion-captions-kit): Whisper/faster-whisper word timestamps → group into pages (3–5 words / ≤ 18–30 chars) → generate ASS with active-word color tag or `\k` sweep → burn with libass. Bundled font = **Anton**, size ≈ 130 px @ 1080×1920 reference for single-word pops, accent `#FFD700`/yellow, anchor at y ≈ 0.68–0.72
- **Remotion** (`@remotion/captions` + template-tiktok): `createTikTokStyleCaptions()` paginates captions with `combineTokensWithinMilliseconds: ~1100–1200`; tokens carry per-word fromMs/toMs for highlight; official Remotion example uses white `#fff` + highlight `#6cf6ff`/`#39E508`, 2–3 px `WebkitTextStroke`, spring-based page entrance (damping 14, stiffness 180). Best if/when we move to programmatic per-frame control; heavier dep
- Verdict for our pipeline: **Whisper word timestamps → ASS → ffmpeg libass burn**, with Anton/Montserrat, one accent color, fixed anchor y≈52%, 3-word chunks — matches what Submagic ships minus the subscription

---

## Source URLs

Captions & retention
- https://www.ai-media.tv/wp-content/uploads/AI_Media_Whitepaper_Engagement_and_Retention.pdf
- https://pmc.ncbi.nlm.nih.gov/articles/PMC5214590/ (Gernsbacher, "Video Captions Benefit Everyone")
- https://www.3playmedia.com/blog/studies-find-captions-improve-engagement/
- https://quickreel.io/blog/captions-boost-retention
- https://www.markstudios.com/blog/video-captions-2026-burned-in-vs-closed-captions
- https://www.videocaptions.ai/blog/how-video-captions-increase-engagement
- https://mediastrategylab.com/guides/caption-styling
- https://www.contentfries.com/blog/the-science-of-video-captions-how-they-impact-audience-retention
- https://www.transcribetube.com/blog/transcriptions-boost-video-engagement-stats
- https://karadeo.com/resources/how-to-make-alex-hormozi-captions
- https://www.braiv.co/features/karaoke-style-animated-captions
- https://zapcap.ai/api/animated-captions

Safe areas
- https://safearea.video/social-media-safe-zone-template-2026
- https://safearea.video/youtube-shorts-safe-zone-template-2026
- https://www.revid.ai/youtube-shorts-safe-zone
- https://www.poster.ly/tools/youtube-shorts-safe-zone-checker
- https://blitzcutai.com/blog/best-caption-size-youtube-shorts-2026
- https://www.usekeymo.com/specs/instagram-reels-safe-zone (Meta ad percentages)
- https://auto-caption.app/blog/subtitle-position (Meta red-zone diagram)
- https://www.veed.io/learn/best-font-for-subtitles

Typography
- https://socaptions.com/blog/best-fonts-for-subtitles + https://socaptions.com/answers/what-is-the-best-font-for-subtitles
- https://blitzcutai.com/blog/best-caption-fonts-youtube-shorts-2026
- https://cutroomai.com/best-fonts-for-captions
- https://moonshot.kaizynn.com/blog/best-fonts-for-video-captions
- https://madegooddesigns.com/best-fonts-for-tiktok
- https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html

Placement
- https://www.capcut.com/create/vertical-video-subtitles-placement-tips
- https://openclip.app/guides/caption-placement-guide
- https://blitzcutai.com/blog/best-caption-placement-short-form-video
- https://framenotion.com/blog/subtitle-placement-tips-for-vertical-video-ads
- https://bpb-us-e2.wpmucdn.com/sites.middlebury.edu/dist/6/7993/files/2020/05/Vertical-Video-Subtitling-Guidelines.pdf (9:16 subtitling math)
- https://support.3playmedia.com/hc/en-us/articles/227734508-Vertical-Caption-or-Subtitle-Placement

Hooks / pacing / retention
- https://later.com/blog/scroll-stopping-content
- https://greenfroglabs.com/blog/video-hooks-scroll-stopping-2026
- https://eliro.pro/blog/10-proven-hooks-youtube-shorts
- https://www.socialync.io/blog/content-hooks-stop-scrolling-2026
- https://www.kometmedia.com/tutorials/pacing-and-cuts-for-high-retention-short-video
- https://benly.ai/learn/ad-creative/ad-pacing-cuts-per-second
- https://www.opus.pro/blog/ideal-youtube-shorts-length-format-retention
- https://www.opus.pro/blog/ideal-instagram-reels-length
- https://medium.com/@info_13818/optimal-shot-length-for-ai-generated-motion-based-on-viewer-retention-a7d86e8c8969
- https://simonwillison.net/2024/Sep/15/how-to-succeed-in-mrbeast-production/ (leaked MrBeast PDF)
- https://www.washingtonpost.com/technology/2024/03/30/video-editing-mrbeast-retention/
- https://quso.ai/research/video-retention-benchmarks
- https://www.gofaceless.ai/en/blog/youtube-shorts-retention-rate-benchmarks
- https://retensis.com/blog/youtube-shorts-analytics-metrics-explained
- https://humbleandbrag.com/blog/youtube-shorts-benchmarks

Story structure
- https://github.com/iart-ai/tiktok-video-skills (short-form SKILL)
- https://github.com/social-media-skills/skills/short-form-video-script/SKILL.md (WATCH framework)
- https://longformstudio.app/articles/how-to-write-a-video-script (open loops)
- https://1of10.com/blog/storytelling-techniques-top-youtubers-use-to-keep-viewers-hooked/
- https://getreeltok.com/guides/storytelling-structure-for-short-form

Thumbnails
- https://shortgenius.com/blog/youtube-shorts-thumbnail (+85% CTR dataset)
- https://vidiq.com/blog/post/youtube-shorts-custom-thumbnails
- https://ctrpilot.com/thumbnail-maker/youtube-shorts
- https://ropewalk.ai/blog/ai-thumbnails-for-youtube-shorts-2026
- https://blog.youtube/news-and-events/youtube-studio-custom-thumbnail-updates/ (2026 custom Shorts thumbs)
- https://vidiq.com/blog/post/youtube-thumbnail-design-tips

Grading / stock / audio
- https://aaapresets.com/blogs/davinci-resolve-color-grading-gradient-tutorials/mastering-the-vertical-canvas-your-comprehensive-2025-guide-to-grading-for-reels-tiktoks-and-social-formats
- https://edicionvideopro.com/en/pro-resources/free-stock-videos-download-b-roll-footage-in-hd-4k
- https://www.spencerlocke.net/what-is-engagement-bait (comment-bait penalties)
- https://thecompanymarketing.com.au/2026/02/06/comment-bait-strategy
- https://krotos.studio/blog/how-to-balance-music-and-sound-effects
- https://cutroom.bizbottech.com/audio-levels
- https://www.sourceaudio.com/blog/2020/12/18/lufs-setting-audio-levels
- https://en.wikipedia.org/wiki/Ken_Burns_effect
- https://www.kapwing.com/resources/using-the-moving-zoom-effect/
- https://pypi.org/project/burns

Tooling / open source
- https://www.submagic.co/ai-caption
- https://www.submagic.co/vs/submagic-vs-opus-pro
- https://www.ngram.com/blog/opus-clip-vs-submagic
- https://remotion.dev/templates/tiktok
- https://www.remotion.dev/docs/captions/create-tiktok-style-captions
- https://github.com/remotion-dev/template-tiktok
- https://github.com/remotion-dev/remotion — packages/skills/…/display-captions.md
- https://raw.githubusercontent.com/Fats403/remotion-captions-kit/main/README.md
- https://github.com/alecmeeeker/captionburn (Deepgram+libass default style: Anton, accent #FFE000, caption_y 0.72)
- https://github.com/sebetancurch/auto-caption (Whisper→ASS, Anton 130px @1080×1920, #FFD700 highlight, low ≈ 68%)
- https://github.com/DorXmoon/karaoke-subs (whisper→ASS `\k` tags, tiktok preset)
- https://github.com/mateusz-kow/Auto-Subs
- https://github.com/JosiahSiegel/claude-plugin-marketplace — ffmpeg-karaoke-animated-text SKILL (ASS unit cheat-sheet)
- https://www.ffmpeg-micro.com/blog/drawtext-can-t-do-karaoke-captions-ffmpeg-s-ass-filter-can
- https://github.com/zeke/nice-ass-captions
- https://github.com/stkzlv/ContentEngineAI — subtitle-best-practices.md (cross-platform union 270/670/180, block center 52%)
