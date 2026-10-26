# Pipeline Overhaul Plan — 2026-10-19

Branch: `feat/brief-social-video-overhaul`
weft task: `0a44c170-051e-4bd5-83fd-9b8ed25ee4ce`
Status: in progress

## 0. Root causes found in the audit

The user's four complaints map to four concrete defects:

| Report | Defect |
|---|---|
| "the audio was changing for every dialer" | `pipeline/audio/processor.py:396` makes **one TTS call per narration segment** with no speaker reference, so every call re-rolls the synthetic voice. `NarrationSegment.cue_text()` (`performance_plan.py:37`) re-tags each segment with a different emotion, compounding the timbre change. |
| "it was not in sync at all" | Captions are **estimated, never measured**. `ai_story_generator.py:597` uses `word_count / 2.6`; `dynamic_story_generator.py:411` uses fixed `[2.0, 2.2, 2.4, 2.6, 3.0, 3.2]`; `audio/timing.py:46` only **linearly rescales** the estimate; `advanced_visual_assembler.py:1694` then splits each caption's duration **by character count** for the word sweep. |
| "the UI was shit" | No design system. One hard-coded 62px caption at a magic `0.67` frame height (`advanced_visual_assembler.py:1652`), a fixed 2.5s hook card (`:1963`), no safe-area awareness, `PipelineConfig.subtitle_style` is a dead string, and neither YouTube's nor Instagram's on-screen UI is avoided. |
| "the content was shit and the story was awful" | The LLM prompt (`ai_story_generator.py:137`) is a rigid 6-stage template ("Every sentence 8 words max"); the models are stale (`gemini-2.0-flash-exp`, `compound-beta`) and bypass `core/model_config.py`; trends are an **LLM opinion** with no data source; a sub-72 viral score only warns and continues. |

Two additional blockers:

- **The default lane could not run.** `run_pipeline.py:552` passed `primary_trend=` to `batch_generate_stories`, which had no such parameter; `run_pipeline.py:567`/`:606` passed `trend_topic=` to `generate_dynamic_story`, which had no such parameter. Both raised `TypeError` before any content was produced.
- **The working tree was a broken hybrid.** `HEAD` (`98757d5`, 2026-09-26) is an *ancestor* of the t3 checkpoint `24aaaf5` (2026-10-17). The working tree had `24aaaf5`'s new files but not its story layer, so `core/constraints.py` was missing `FRUIT_ARCHETYPE_FRUITS`/`fruits_mentioned` and `pipeline/ai_story_generator.py` was missing `_stories_from_raw` and the 4-arg `_raw_to_story`. Suite: **247 passed, 3 failed, 3 collection errors**. The checkpoint at `24aaaf5` runs **413 passed, 134 subtests**.

## 1. The spine: one measured clock

Everything derives from a single word-level alignment of the final narration audio. Nothing is estimated.

```
narration audio ──► forced alignment (faster-whisper word timestamps)
                          │
      ┌───────────────────┼────────────────────┬────────────────────┐
      ▼                   ▼                    ▼                    ▼
  shot cuts          caption cards         SFX hit points      music ducking
  (beat spans)      (word timings)        (onset of a word)   (sidechain)
```

Alignment confidence is measured (`script_ratio`), and the whole thing is gated: if the narration is not understood, the build fails rather than shipping a desynced video.

## 2. Target specification (research-derived)

### Audio
| Item | Value | Source |
|---|---|---|
| Final master | **-14 LUFS integrated, -1.0 dBTP, LRA 7**, 48 kHz stereo | EBU R128 / YouTube normalisation |
| Voice bus | -14 LUFS | |
| Music bed pre-duck | -30 LUFS, then ducked 20-24 dB under speech via `sidechaincompress` | |
| SFX | -18..-12 dBFS peak | |
| Voice timbre drift | max MFCC cosine distance **< 0.15** | |
| Alignment script match | **>= 98%** of tokens | |
| Head silence | <= 120 ms | |
| A/V duration delta | <= 1 frame (33.3 ms) | |
| Cut-on-word tolerance | +/-1 frame ok, >2 frames fails | ITU-R BT.1359 is far looser |

Two-pass `loudnorm` is mandatory; one-pass silently reverts to dynamic mode and upsamples to 192 kHz. `amix` must use `normalize=0` or a 3-input mix lands ~9.5 dB quiet and the following loudnorm boosts the noise floor.

### Captions / UI
| Item | Value |
|---|---|
| Canvas | 1080x1920 |
| Font | Montserrat ExtraBold 800 (fallback Anton / Impact / Arial Black), 68 px (band 60-75) |
| Colours | base `#FFFFFF`, spoken word `#FFD700`, stroke `#0A0A0A` 4 px, 60% black plate |
| Position | caption block centre at **y = 1000** (52% of height); lowest pixel <= 1250 |
| Safe area (union of YT + IG UI) | top 270, bottom 670, right 180, left 60 |
| Chunking | 3 words/card, <=2 lines, <=28 chars/line, min cue 0.70 s, break on 0.60 s silence |
| Caption ceiling | 17 chars/second |
| Renderer | libass via the `ass` filter, per-word karaoke timing, ASS escaping |
| Hook card | Anton 96 px, accent `#FFE000`, 3-6 words, block centre y = 620 |
| Evidence | burned-in captions lift watch time 12-25%; 3-word chunks with keyword emphasis +19% watch time vs full sentences |

### Editing craft
- Cut every 2-4 s; static shot ceiling 4 s; pattern interrupt every ~4 s.
- Ken Burns <= 1.3x, <= 2-4 s per move, direction varied per shot, never over footage that already moves.
- Grade: gentle S-curve, lifted shadows, +10-15% vibrance, one LUT at ~70%.
- Structure: 0-1 s hook/open loop -> 1-4 s promise -> ~5-7 s re-hook -> beats -> payoff at max intensity -> loop back to frame 0.
- First frame legible **on mute, at thumb size, in < 0.5 s**. No logo, no greeting, no "in this video".

### Story (algorithm-derived)
- YouTube: the feed gate is **stayed to watch** (70-79% working, >= 80% strong, < 50-60% means a failed hook). 50-60% of all drop happens in the first 3 s.
- APV bands by length: <35 s -> 80-90% working / >=90% strong; 35-60 s -> 70-80% / >=80%.
- Likes/view 3-5% working, >=5% strong.
- No universally ideal length; 15-60 s is where breakouts sit. Our target: 30-45 s.
- Instagram: the headline signal is **sends per reach** (~0.5% normal, ~1% strong, 2-3% breakout). Do not beg for shares; build a genuine send trigger.
- First 3 s need a 6-8 word expectation-setting text overlay, readable on mute.
- Text must stay <= ~1/3 of the frame or the Reel is de-prioritised.
- <= 5 hashtags. Captions feed keyword understanding and an LLM quality score.
- Comment prompts: low-stakes pick-a-side. "Type YES" tag bait is penalised.
- 2025-07-15: "repetitious content" is now **"inauthentic content"** and is not monetisable. Faceless is fine; **repetition is not**. Every upload must vary concept, beat structure, character and payoff.
- A hook that promises something the video never delivers triggers algorithmic suppression.

## 3. Phases

### Phase 0 - Unblock and unify
Restore the regressed story layer from checkpoint `24aaaf5`; make the default lane runnable; make the suite green.
**DONE** - 551 passed, 0 failed (was 247 passed / 3 failed / 3 collection errors).

### Phase 1 - Voice lock and measured audio
- `pipeline/audio/aligner.py` - faster-whisper forced alignment, `WordAlignment`, `script_ratio`, cache, deterministic fallback.
- `pipeline/audio/voice_lock.py` - speaker-embedding drift detection, `DriftReport`, anchor resolution.
- `pipeline/audio/mixdown.py` - two-pass loudnorm, music bed, sidechain ducking, master mix, loudness measurement.
- `pipeline/audio/processor.py` - single-voice narration, aligned timing, mixdown integration.

**MEASURED RESULTS (the "voice changes" bug, quantified):**

The original metric was MFCC cosine distance, which turns out to measure phonetic *content*, not timbre - two halves of the same file scored 1.000 with it. The metric was replaced with `resemblyzer` GE2E speaker embeddings and recalibrated against known ground truth:

| Group | speaker similarity (1.0 = same speaker) |
|---|---|
| two halves of the SAME file (ceiling) | 0.963 |
| three separate calls of identical text, **with** a reference clip | **0.957 - 0.977 (mean 0.965)** |
| three separate calls of identical text, **no** reference | **0.664 - 0.751 (mean 0.710)** |
| windows of ONE call (same voice, different words) | 0.816 - 0.905 (mean 0.854) |
| separate calls of different sentences | 0.511 - 0.744 (mean 0.621) |

Two conclusions, both decisive:
1. **The bug was real.** Without a reference, three calls of the *identical* text produce 0.710 speaker similarity - the voice genuinely re-rolls.
2. **The OpenRouter Fish proxy DOES honour `input_references`.** Passing the anchor clip lifts that to 0.965, which matches the same-file ceiling. The anchor is the lock; the single-call strategy is the belt.

Calibrated gate: **speaker similarity >= 0.80** separates "locked" (0.96) from "re-rolled" (0.71) with margin.

The anchor lives at `assets/audio/voice_anchor.wav` (44.1 kHz mono) with its transcript in `assets/audio/voice_anchor.txt`, and the processor mints one on first use so a fresh checkout still gets a locked voice.

### Phase 2 - Design system
- `pipeline/design_system.py` - tokens, safe areas, font resolution, word chunking, ASS emission with karaoke, pixel-verified colours.
**DONE** - verified with a real render: the spoken word renders in `#FFD700` and the unspoken words in `#FFFFFF`, and the accent pixel count grows as the narration advances.

### Phase 3 - Renderer
- `pipeline/render/shot_plan.py` and `pipeline/render/ffmpeg_renderer.py` - ffmpeg-native: per-shot normalisation, motion via `zoompan`, cut/crossfade joining, libass caption burn, platform-spec encode, cover extraction.
**DONE** - 18 passed, 9 subtests.

### Phase 4 - Story engine
- `pipeline/story_engine.py` - retention-driven contract, hook-type taxonomy, send triggers, one LLM call per candidate, hard quality gates, no cache for multi-candidate runs, per-upload concept variety.
**DONE** - 45 passed.

### Phase 5 - QA
- `pipeline/qa/production_qa.py` - 26 gates: loudness, true peak, drift, alignment ratio, A/V sync, caption coverage/overlap/duration, black frames, frozen frames, static shots, hook timing, safe area, policy phrases.
**DONE** - 21 passed against real media.

### Phase 6 - Integration
Wire phases 1-5 into `run_pipeline.py`: measure -> align -> design -> shot plan -> render -> QA. Split the procedural fruit bed from caption rendering so the ASS layer owns the captions.

### Phase 7 - Verification
Full clean run, independent measurement of the delivered master, contact sheet and cut review, cross-review, report.

## 4. Non-negotiables

- No estimated timing survives in the production path. If a measurement is impossible, the gate reports it as a failure with a reason.
- One narration voice per video. A drift score is recorded in the QA report.
- Captions come from measured words, never from character counts.
- The renderer is ffmpeg-native; MoviePy is legacy only.
- `python run_pipeline.py` works with no extra arguments.
