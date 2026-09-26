# Short-Form Video Quality Audit

**Date:** 2026-09-26
**Scope:** Repository-wide static review of the generated-story pipeline, brief-to-social pipeline, and ClipNova gaming pipeline.
**Purpose:** Improve audience retention, creative distinction, trust, audio/visual craft, and learning from releases. No system can reliably guarantee virality; this plan improves controllable quality and the odds of distribution.

## Audit limits

This is a code and workflow audit, not a review of finished videos. No representative production renders or analytics exports were available in the reviewed run, so subjective picture, narration, caption, and retention quality still need validation against real outputs. The current worktree contains many unrelated modified and untracked files; this report does not attribute those changes to a release or commit them.

## Executive assessment

The repository has useful foundations: required trend context in the generated-story path, explicit story/content checks, verbatim brief narration with word-timed Scribe captions, stock attribution, resumable production stages, and a reviewable cut sheet. The main gap is the feedback loop: production gates mostly prove that media files are structurally playable, while creative scoring rewards heuristics that are not evidence of viewer response. The brief and gaming paths also still rely on generic stock footage or generic hype metadata.

**Current readiness:** capable of producing complete assets; not yet able to substantiate that its output is reliably high quality or “viral-ready.” Treat current scores as internal lint, not reach forecasts.

## Findings, ranked by expected impact

| Priority | Finding | Evidence and consequence | Improvement |
|---|---|---|---|
| P0 | Creative quality is not a release gate | In `brief_runner.py`, `qa_report.passed` combines dimensions, FPS, duration, audio presence, and caption bounds. The generated-story path warns when the viral score misses its target and continues. ClipNova QA only checks media properties. None of these catches a weak promise, irrelevant shot, awkward narration, unreadable safe-area captions, unsupported claim, or bad opening. | Keep technical QA, add a small independent editorial QA result with explicit pass/review states and evidence. Make hard media/caption/provenance failures block packaging; report subjective judgments as review flags rather than pretending an automated number is objective truth. |
| P0 | ClipNova QA represents only the first rendered clip | `pipeline/clipnova/runner.py` passes `rendered_clips[0]` to its QA validator and stores one result for the run. Other clips in the same batch can therefore ship without even the existing technical checks. | Validate every rendered output and aggregate the run result from all per-file records. |
| P0 | The “viral score” is a keyword/formula score, not a performance prediction | `pipeline/viral_strategy.py` awards points for lists of terms, questions, sentence counts, comment bait, and rewatch wording. It assigns letter grades, and `run_pipeline.py` selects from candidates using that score. This can reward formulaic or manipulative writing and can overvalue keyword inclusion without checking whether the audience promise is clear or paid off. | Rename it to a rubric/content lint score; remove the viral grade framing. Score observable editorial criteria with short rationale, and calibrate weights only from the channel’s own outcome data. Do not require artificial comment bait, forced loop language, or a fixed number of sentences. |
| P0 | Visual relevance and originality are weakly checked | `brief_visuals.py` searches the topic and the first words of script sentences, selects indexed assets, and divides runtime evenly across them. `build_brief_story.py` gives each beat the same generic “relevant vertical stock footage” direction. This does not check that a shot depicts its line, has a useful composition, changes when the idea changes, or is sufficiently original. | Turn each narration beat into a concrete shot brief (subject/action/place/mood/framing), rank available approved assets against it, reject duplicates and poor crops, and show source/beat mapping in the edit plan. When stock cannot illustrate the claim, use readable original graphics, diagrams, or a clear disclosure instead of implying documentary footage. |
| P1 | Cut timing follows segment lengths more than meaning | Brief visuals are spread evenly by asset count, while brief script segmentation is sentence-based. There is no evident semantic shot matching or visual-change policy tied to the reveal/emphasis in the spoken line. Generic stock can feel like a slideshow even if technically well-formed. | Place cuts on speech-safe boundaries near meaning changes, emphasize proof/reveal moments, vary shot scale and motion deliberately, and avoid cuts made solely to hit a fixed interval. The edit plan should explain each purposeful visual change. |
| P1 | Hook and payoff quality are not verified | Scoring checks hook terms/length, and output validation checks that a hook exists and appears early. Neither confirms that the opening makes a specific credible promise, that the first visual supports it, nor that the ending fulfills it. The brief path derives its hook from the first sentence without editing the supplied script. | For generated stories, inspect the promise/payoff pair and reject misleading hooks. For supplied scripts, preserve spoken words and emit actionable hook/payoff warnings for the author; make the first frame and first spoken line work together. |
| P1 | Audio QA does not establish listening quality | Brief final QA only verifies an audio stream is present; `pipeline/audio/qa.py` measures existence and duration, with loudness explicitly unmeasured. Other legacy paths use different loudness targets. None of this end-to-end validates final integrated loudness/true peak, speech intelligibility over music, silence gaps, clipped joins, or device playback. | Set one short-form delivery target per output profile, analyze the final mixed file (integrated loudness and true peak), and flag narration/music balance and unexpected silence. Add a human listen on representative phone speakers/headphones before approving a new voice/mix profile. |
| P1 | Captions and platform safe areas lack final-frame checks | Captions derive from Scribe, which is a strong timing foundation. The brief QA only checks time bounds; its cut sheet samples frames but has no gate for text readability, cropping, contrast, or collision with YouTube/Instagram UI. | Add per-platform safe-area overlays to the review artifact and check caption/logo/CTA boxes against them. Verify legibility at actual phone display size and inspect the opening, ending, and representative dense-caption frames. Keep one source SRT and position/style separately by platform if needed. |
| P1 | ClipNova posting copy uses generic hype and random metadata | `pipeline/clipnova/metadata.py` adds fixed “viral” hashtags, random descriptions/category/titles and emojis, and estimates engagement from those same surface features. This can misrepresent the clip and produces inconsistent, non-brand-specific copy. | Use source-specific accurate descriptions and restrained, relevant tags. Remove fabricated engagement estimates and random category choice. Add a factuality check against clip/source metadata and separate YouTube fields from any Instagram copy. |
| P1 | No learning loop connects released videos to the next run | Candidate score inputs are content heuristics; no surfaced repository path joins final artifacts to platform results and compares like-for-like videos. Without outcome data, the system cannot tell which hooks, topics, lengths, or visual approaches work for this channel. | Add an optional analytics import and per-video outcome record. Compare videos within the same platform, topic/format, and age window. Use YouTube “viewed vs swiped away,” engaged views, average view duration and average percentage viewed; use the closest available Instagram reach/retention/share/follow metrics. Keep raw observations distinct from inferred lessons. |
| P2 | Platform packages are not fully platform-native | Brief metadata derives both posts from one first script line and a generic five-hashtag list. Instagram alt text is a topic template; YouTube gets no tested title/cover alternatives. A single thumbnail extraction at 0.5s is not a reviewed cover. | Produce distinct YouTube title/description and Instagram caption/cover/alt text, grounded in the actual clip. Generate a few truthful title/cover candidates, then let channel data decide; use Trial Reels where available to test with non-followers. |
| P2 | Production provenance and rights checks need a single release view | Pexels credit data is retained, but the QA report does not summarize per-asset source, license/credit requirement, reuse status, and whether the image/clip came from the user or stock. | Add a compact asset ledger to every run. Preserve provider/source URL/creator and required credit, and flag user assets as user-supplied. Keep the credit text in platform outputs where required by the source terms. |
| P2 | Automated visual metrics can be mistaken for visual judgment | `visual_quality.py` measures frame luminance, contrast, detail, and approximate duplicate frames. Those checks can identify black/frozen frames but cannot judge semantic relevance, aesthetics, visual hierarchy, or readable text. Current brief pass logic does not include these sample results. | Retain simple black/frozen-frame checks as technical warnings, report their thresholds, and avoid using them as an aesthetic score. Add reviewable contact sheets and explicit human sign-off for newly introduced styles/templates. |

## Platform evidence to design around

YouTube says Shorts recommendations consider whether viewers choose to watch, how long they stay, average view duration/percentage viewed, and satisfaction; it also says there is no minimum posting cadence or universally preferred format. This argues for testing a strong opening and paid-off story rather than adding a “viral” template. [YouTube Shorts discovery guidance](https://support.google.com/youtube/answer/11914225?co=YOUTUBE._YTVideoType%3Dshorts&hl=en-GB)

YouTube Studio’s retention report exposes dips and spikes so the edit can be improved at actual drop-off or rewatch moments. For Shorts comparisons, separate public views from engaged views: YouTube changed public Shorts views in March 2025 to count starts/replays, while engaged views continue to show viewers who stayed past the initial seconds. [Audience retention report](https://support.google.com/youtube/answer/9314415?hl=en), [Shorts view metrics](https://support.google.com/youtube/answer/10059070?hl=en)

Meta describes Trial Reels as a way to show a Reel to non-followers first and inspect early performance, with some users able to auto-share after about 72 hours. Availability and controls can vary. Meta also reported that 75% of Instagram recommendations in the US in Q4 2025 came from original posts; use that as support for original creative value, not as a promise of reach. [Trial Reels](https://about.fb.com/news/2024/12/trial-reels-try-content-to-non-followers-first-see-what-perfoms-best/), [Meta on original Instagram recommendations](https://about.fb.com/news/2026/01/2026-ai-drives-performance/)

## Recommended implementation order

### Phase 1 — Make quality failures visible (smallest safe slice)

1. Preserve technical checks and split QA into `technical`, `editorial`, `audio`, `captions_and_safe_areas`, and `sources`; include reasons and artifact paths.
2. Include black/frozen frame findings in QA. Do not claim visual QA passes while visual samples are omitted from the pass calculation.
3. Generate a review pack containing opening, ending, all edit cuts, caption-safe-area guides, per-beat source labels, and audio measurements.
4. Label unknown/subjective fields `needs_review`; unattended rendering can still complete, with the package clearly marked as needing review.

**Exit:** A broken render, out-of-bounds caption, missing attribution, or obviously unusable sampled frame cannot appear as an unqualified pass; every subjective review has a concrete frame or audio artifact.

### Phase 2 — Improve what viewers actually experience

1. Replace generic per-topic asset assignment with shot briefs mapped to specific narration beats; use approved stock, supplied visuals, and simple original graphics.
2. Revise edit strategy around promise → context → escalation/proof → payoff, using meaning-led, speech-safe cuts. Keep the supplied script verbatim in brief mode and report needed script changes without silently rewriting it.
3. Set consistent final audio delivery levels and verify the final mixed file, narration intelligibility, joins, and silence.
4. Add phone-size caption, brand, and UI-safe-area review for both platforms.
5. Replace ClipNova’s generic/rand metadata with accurate clip-specific copy and remove its engagement estimate from release decisions.

**Exit:** A person can watch the video muted and understand the story from visuals/captions; with audio, speech is clear and balanced; the opening promise is paid off; posting copy describes what is actually in the video.

### Phase 3 — Learn from releases, then tune the rubric

1. Record per-platform publication time, format/topic, hook/cut version, and result metrics at consistent ages (for example 24h and 7d); exclude or mark incomplete observations.
2. Compare only comparable videos and record sample size/uncertainty. Start with descriptive cohort reports rather than a predictive model.
3. Test one change at a time (for example, opening line or first visual). For Instagram, use Trial Reels when available; on YouTube, compare Studio’s Shorts-specific metrics and retention curves.
4. Update rubric weights only when repeated channel data supports the change. Keep content safety, truthful claims, and audience trust as constraints that engagement cannot override.

**Exit:** The system can state which measurable edit/content features correlate with better outcomes for this channel, on which platform, with how much evidence; it does not state a “viral probability” unsupported by data.

## Measures of success

- **Creative:** opening hold / viewed-vs-swiped, early retention, average percentage viewed, completion and rewatch patterns.
- **Value:** shares/sends, saves, substantive comments, follows or subscribers per reached/viewed audience.
- **Craft:** final loudness/true peak within the chosen delivery profile, intelligible narration, no caption-safe-area violations, no black/frozen gaps, useful visual changes on meaning turns.
- **Operational:** first-pass technical QA, first-pass editorial review, revision count, rerender rate, and time/cost per accepted video.

Do not optimize any one metric alone: a click or view without satisfaction, accurate payoff, and audience trust is not a quality win.

## Explicit non-goals

- Do not promise virality or use a single score as a reach forecast.
- Do not force comment bait, artificial loops, excessive cuts, or unrelated trending topics into every video.
- Do not silently rewrite a user-supplied script in brief mode.
- Do not add a predictive analytics stack before consistent outcome data exists.
