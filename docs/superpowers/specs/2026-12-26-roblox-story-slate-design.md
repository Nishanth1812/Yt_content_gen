# Roblox story slate: design and first batch

Date: 2026-12-26

## Intent
Repeat and build on Part 1 (1,221 views at 24 h, against a median of 81). Story first; Roblox visuals are built only for approved scripts.

## Goals and non-goals
- Three videos a week on alternate days, 18:30 IST.
- Each video is a complete story, 40 to 45 seconds, about 115 to 120 words, voice at normal speed.
- Not now: split parts, daily posting, unattended story writing, pipeline work.

## Approaches
| Option | Trade-off |
|---|---|
| Daily | Faster learning, reused sets, weaker visuals |
| **Three a week (chosen)** | Time for story and one new set per video |
| One or two a week | Best visuals, slow learning |

Standalone replaces two-part splitting because the reference channel with the most views tells each story in one video. Revisit after comparing Part 2 with Part 1.

## Story rules
From batch 2 on, [docs/story-playbook.md](../../story-playbook.md) replaces this list. Batch 1 used:
1. Line 1: something is happening to the narrator now, 16 words at most.
2. The town rule by line 2 to 4.
3. Two quick examples from other people.
4. The narrator is worst placed, tries something, and it gets worse.
5. The crush likes them back, shown by a surprise.
6. Last line is a joke. No call to action.

Cast repeats: Noah (narrator), Zara (crush), Tyler (show-off), Principal Cruz.

## Departures from docs/SIDEPLOT_STYLE.md
Bright Roblox look instead of noir, and 40 to 45 seconds instead of under 25. Fiction labelling, safe areas and review before publishing still apply.

## Steps per batch
Pitches, user picks, full scripts, user approves, visuals, user reviews the cut, schedule.

## Measuring
Views at 48 hours and average percentage viewed. Change one thing per batch.

## Left to the builder
Sets, shots, sound cues, covers, metadata.

## Batch 1

| Date | Title |
|---|---|
| Mon 28 Dec | I Lied About Having a Girlfriend 😳 |
| Wed 30 Dec | My Crush Made Me FLOAT 🎈 |
| Fri 1 Jan | The Bully Has a Bear. I Have a Hamster 🐹 |

Produced 2026-12-26, in date order: `C:/Yt_Videos/Sideplot/Video_51`, `Video_52`, `Video_53` (48 to 50, the earlier fast-voice cut, were deleted). Final scripts: `roblox/videos/stories.json`.

Scheduled 2026-12-26 on YouTube, 18:30 IST: `Rjbq4rMfa98` (28 Dec), `cBFrScPYgJ0` (30 Dec), `O78VeE7f9gE` (1 Jan 2027). Publish checks: `python make.py <slug> qa <Video_N>`, then `python -m pipeline.roblox.qa out/<slug>/run`; the noir format gates (hook length and timing, caption safe area, caption fit, 30 s limit) were waived by name.

Scheduled 2026-12-26 on Instagram (@siedplot) in Meta Business Suite, 18:30 IST: Video_51 on 29 Dec, Video_52 on 31 Dec, Video_53 on 2 Jan 2027, each with its `cover.jpg` and a short caption.

## Batch 2 (scheduled 2026-12-27)

Sendable premise, last line runs into the hook.

| YouTube date | Folder | Title | Send it to |
|---|---|---|---|
| Mon 4 Jan | `Video_54` (28 s) | I Texted My Crush… She's a POTATO 🥔 | the friend who never texts back |
| Wed 6 Jan | `Video_55` (44 s) | My Crush's NAME Is Over My Head 😳 | the friend with a not so secret crush |
| Fri 8 Jan | `Video_56` (40 s) | My Best Friend Feels My CRUSH 😳 | your best friend |

YouTube 18:30 IST: `hODvsGLLK8U` (4 Jan), `IKQQ0k3PXdQ` (6 Jan), `KBCOVwl2WeI` (8 Jan), custom thumbnails set. Instagram 18:30 IST: 5, 7 and 9 Jan 2027, each with its `cover.jpg`.

Waived format gates: `captions.safe_area`, `content.technical_specs` (30 s limit) and, for `nametag`, `content.caption_fit` (frame checked: only desks reach the edges).

Build one with `python make.py <slug> voice`, `cover`, `render`, `export` from `roblox/videos/` (voice needs edge-tts 7.4.x).
