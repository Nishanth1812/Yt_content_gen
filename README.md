<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/brand/banner.jpg">
    <img src="docs/brand/banner.webp" width="100%" alt="The Sideplot cast on top of giant SIDEPLOT letters: Tyler, an angry bear, Noah panicking under a floating sign that says ZARA, Zara cheering, a hamster and a cat">
  </picture>
</p>

<h3 align="center">Crushes, lies and one angry bear.</h3>

<p align="center">
  <a href="https://www.youtube.com/channel/UCVNwqFSbPsk8uv2KEraspIQ"><img src="docs/brand/watch-on-youtube.png" height="50" alt="Watch on YouTube"></a>
  &nbsp;
  <a href="https://www.instagram.com/siedplot/"><img src="docs/brand/follow-on-instagram.png" height="50" alt="Follow on Instagram"></a>
</p>

Sideplot is a channel of animated school stories, each under a minute. Noah likes Zara and would rather nobody knew. The town he lives in keeps making it worse.

This repository is the studio behind it. It takes an idea and writes, voices, animates, captions, checks and schedules the finished video.

## Meet the cast

| <img src="docs/brand/cast/noah.jpg" width="150" alt="Noah, in a blue hoodie, shrugging"> | <img src="docs/brand/cast/zara.jpg" width="150" alt="Zara, in a green jumper with a heart, waving"> | <img src="docs/brand/cast/tyler.jpg" width="150" alt="Tyler, in a black shirt with a lightning bolt, grinning"> | <img src="docs/brand/cast/bear.jpg" width="150" alt="A large brown bear, frowning"> | <img src="docs/brand/cast/hamster.jpg" width="150" alt="Biscuit, a round orange hamster"> |
|:---:|:---:|:---:|:---:|:---:|
| **Noah**<br>Likes Zara. Denies it. | **Zara**<br>Knows more than she says. | **Tyler**<br>Owns the bear. | **The bear**<br>Does not like you. | **Biscuit**<br>Small. Not scared. |

New episodes on Mondays, Wednesdays and Fridays.

## How an episode gets made

![A five-panel comic. 1, write it: Noah wonders what would happen if your crush's name floated over your head. 2, voice it: Zara shouts "He said WHAT?!" 3, film it: Tyler and the bear pose for the camera. 4, check it: the teacher ticks off right character, captions fit, nothing frozen. 5, post it: Biscuit with a calendar showing Monday, Wednesday and Friday.](docs/brand/how-its-made.jpg)

Captions, cuts, sound effects and music ducking are timed from the measured narration rather than estimated from word counts, and a failed quality check stops the video before scheduling.

## Quick start

You need Python 3.11, [uv](https://docs.astral.sh/uv/), FFmpeg and ffprobe on
`PATH`, and the keys for the line you use in `.env` (see
[.env.example](.env.example)).

```powershell
uv sync --locked --extra test --extra media
uv run --locked python scripts/fetch_fonts.py
uv run --locked python -m pipeline.sideplot --script examples/scripts/uvb76.txt --topic "UVB-76 / The Buzzer"
```

Leave out `--extra media` for a lighter install without local speech synthesis,
transcription and voice models. Nothing is uploaded unless you run a publishing
command.

## Three ways to tell a story

| Line | Entry point | What comes out |
|---|---|---|
| **Roblox stories** | `python roblox/videos/make.py <slug> <step>` | A narrated 9:16 story with cover and post text |
| **Sideplot** | `python -m pipeline.sideplot --script ...` | A reviewable 1080×1920 Reel or Short from a finished script |
| **PlotFlicks** | `python run_pipeline.py` | Surreal mini-story Shorts |

<details>
<summary><b>Roblox stories</b></summary>

Each story is an entry in `roblox/videos/stories.json` with its own scene file.
Read the [story playbook](docs/story-playbook.md), then run from `roblox/videos/`:

```powershell
python make.py <slug> check                 # hook, length, title and caption rules
python make.py <slug> voice                 # narration and timing
python make.py <slug> snap                  # one still per line, as a contact sheet
python make.py <slug> render                # out/<slug>/<slug>.mp4
python make.py <slug> cover                 # out/<slug>/cover.jpg
python make.py <slug> export                # next Video_N folder
python make.py <slug> qa <Video_N folder>   # then: python -m pipeline.roblox.qa out/<slug>/run
```

This line also needs Node.js, `edge-tts` 7.4.x and two local animation kits that
are not part of this repository (`~/.claude/skills/roblox` and
`~/claude-animation-skills/kit`).

</details>

<details>
<summary><b>Sideplot</b></summary>

```powershell
python -m pipeline.sideplot --script script.txt --dry-run
python -m pipeline.roblox --script script.txt
python -m pipeline.sideplot --package examples/sideplot_001.json
```

See the [Sideplot workflow](docs/sideplot-workflow.md) for every flag and the
output layout, and the [channel style guide](docs/SIDEPLOT_STYLE.md) for the
creative rules.

</details>

<details>
<summary><b>PlotFlicks</b></summary>

```powershell
python run_pipeline.py
python run_pipeline.py --candidates 3 --archetype "Unsettling Mystery"
python run_pipeline.py --resume <run_id>
```

</details>

## Publishing

<details>
<summary><b>YouTube, Instagram and sign-in</b></summary>

**YouTube.** The scheduler uploads one finished `Video_N` folder as a private
video with a publish time. Without `--execute` it only runs local checks.

```powershell
python -m backend.sideplot_youtube_schedule <Video_N folder> --publish-at 2027-01-01T18:30:00+05:30 --work-report <qa_report.json>
python -m backend.sideplot_youtube_schedule <Video_N folder> --work-report <qa_report.json> --cover --execute
```

**Instagram.** Reels are scheduled by hand in Meta Business Suite; see
[Instagram scheduling](docs/instagram-scheduling.md).

**Google sign-in.** Put a Desktop-app OAuth client in
`src/backend/client_secrets.json` (never commit it), then sign in once per task:

```powershell
python -m backend.sideplot_youtube_schedule --auth     # upload token
python -m backend.youtube_analytics --authorize        # read-only report token
```

Tokens are stored in your home folder. The app's
[home page](https://nishanth1812.github.io/sideplot/) and
[privacy policy](https://nishanth1812.github.io/sideplot/privacy.html) are
served from the `gh-pages` branch.

</details>

<details>
<summary><b>Run state and publish queue</b></summary>

Run state is managed by `pipeline.run_state` (`schema_version` 2). The publish
queue is SQLite, and uploads with an unknown outcome are marked `UNCERTAIN` until
you reconcile them:

```powershell
python -m backend.publish_cli status    # also: reconcile, pause, resume
```

See [publishing recovery](docs/publishing-recovery.md). The `render_shot_plan`
route is opt-in; the cut-over to `render_timeline` is not complete.

</details>

<details>
<summary><b>Configuration</b></summary>

Settings live in `src/core/config.py` and can be overridden from `.env`.

| Variable | Sets |
|---|---|
| `YT_OUTPUT_ROOT` | Where finished videos are exported (`C:/Yt_Videos` on Windows, `~/Yt_Videos` elsewhere) |
| `CONTENT_ROOT` | Workspace for runs, assets and scripts (`<output root>/Content`) |
| `SIDEPLOT_ROOT` | Sideplot work, cache and review folders (`<content root>/Sideplot`) |

</details>

## Project layout

```text
src/
  backend/       Scheduling, upload, publish queue and analytics
  core/          Shared configuration, constraints and archetypes
  intelligence/  Research and planning agents, tools and services
  pipeline/      Generation, audio, rendering and quality checks
roblox/          Roblox story builder, stories and scenes
  brand/         Draws the banner, comic and channel art
remotion/        Optional Remotion preview renderer
scripts/         Maintenance and verification utilities
examples/        Sample scripts and packages
tests/           pytest suite
docs/            Guides and brand artwork
run_pipeline.py  PlotFlicks entry point
```

## Testing

```powershell
python -m pytest -q
python -m pytest -q -m "not ffmpeg and not windows and not network"   # offline subset
```

CI runs the tests listed in `tests/known_failures.txt` separately.

## Read more

| Making stories | Running it |
|---|---|
| [Story playbook](docs/story-playbook.md) | [Pipeline notes](docs/pipeline.md) |
| [Channel style](docs/SIDEPLOT_STYLE.md) | [Daily operations](docs/DAILY_OPS.md) |
| [Sideplot workflow](docs/sideplot-workflow.md) | [Publishing recovery](docs/publishing-recovery.md) |
| [Agentic mode](docs/sideplot-agentic-mode.md) | [YouTube analytics](docs/youtube-analytics.md) |
| [Brief video workflow](docs/brief-video-workflow.md) | [Changelog](docs/CHANGELOG.md) |
| [Quality operating model](docs/plotflicks-quality-operating-model.md) | [Brand guide](docs/brand/README.md) |

<p align="center">
  <img src="docs/brand/channel/watermark.png" width="84" alt="Noah, shocked"><br>
  <em>That's it. Go before the bear wakes up.</em>
</p>
