![Sideplot: story videos, from script to schedule](docs/brand/banner.svg)

The production pipeline behind the Sideplot channel. It writes, voices, renders,
checks, packages and schedules vertical short-form video.

| Line | Entry point | Output |
|---|---|---|
| **Roblox stories** | `python roblox/videos/make.py <slug> <step>` | Narrated 9:16 story with cover and post text |
| **Sideplot** | `python -m pipeline.sideplot --script ...` | Reviewable 1080×1920 Reel or Short from a finished script |
| **PlotFlicks** | `python run_pipeline.py` | Surreal mini-story Shorts |

Every line only generates by default. Nothing is uploaded unless you run a
publishing command.

## Requirements

- Python 3.11
- FFmpeg and ffprobe on `PATH`
- [uv](https://docs.astral.sh/uv/)
- API keys in `.env`, copied from [.env.example](.env.example). Which keys you
  need depends on the line and options you use.

## Setup

```powershell
uv sync --locked --extra test --extra media
uv run --locked python scripts/fetch_fonts.py
```

Leave out `--extra media` for a lighter install without local speech synthesis,
transcription and voice models.

## Usage

### Roblox stories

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

### Sideplot

```powershell
python -m pipeline.sideplot --script examples/scripts/uvb76.txt --topic "UVB-76 / The Buzzer"
python -m pipeline.sideplot --script script.txt --dry-run
python -m pipeline.sideplot --package examples/sideplot_001.json
```

See the [Sideplot workflow](docs/sideplot-workflow.md) for every flag and the
output layout, and the [channel style guide](docs/SIDEPLOT_STYLE.md) for the
creative rules.

### PlotFlicks

```powershell
python run_pipeline.py
python run_pipeline.py --candidates 3 --archetype "Unsettling Mystery"
python run_pipeline.py --resume <run_id>
```

## Publishing

**YouTube.** The scheduler uploads one finished `Video_N` folder as a private
video with a publish time. Without `--execute` it only runs local checks.

```powershell
python -m backend.sideplot_youtube_schedule <Video_N folder> --publish-at 2027-01-01T18:30:00+05:30 --work-report <qa_report.json>
python -m backend.sideplot_youtube_schedule <Video_N folder> --work-report <qa_report.json> --cover --execute
```

**Instagram.** Reels are scheduled by hand in Meta Business Suite; see
[Instagram scheduling](docs/instagram-scheduling.md).

**Google sign-in.** Put a Desktop-app OAuth client in
`backend/client_secrets.json` (never commit it), then sign in once per task:

```powershell
python -m backend.sideplot_youtube_schedule --auth     # upload token
python -m backend.youtube_analytics --authorize        # read-only report token
```

Tokens are stored in your home folder. The app's
[home page](https://nishanth1812.github.io/Yt_content_gen/) and
[privacy policy](https://nishanth1812.github.io/Yt_content_gen/privacy.html) are
served from the `gh-pages` branch.

## Run state and publish queue

Run state is managed by `pipeline.run_state` (`schema_version` 2). The publish
queue is SQLite, and uploads with an unknown outcome are marked `UNCERTAIN` until
you reconcile them:

```powershell
python -m backend.publish_cli status    # also: reconcile, pause, resume
```

See [publishing recovery](docs/publishing-recovery.md). The `render_shot_plan`
route is opt-in; the cut-over to `render_timeline` is not complete.

## Configuration

Settings live in `core/config.py` and can be overridden from `.env`.

| Variable | Sets |
|---|---|
| `YT_OUTPUT_ROOT` | Where finished videos are exported (`C:/Yt_Videos` on Windows, `~/Yt_Videos` elsewhere) |
| `CONTENT_ROOT` | Workspace for runs, assets and scripts (`<output root>/Content`) |
| `SIDEPLOT_ROOT` | Sideplot work, cache and review folders (`<content root>/Sideplot`) |

## Project layout

```text
backend/       Scheduling, upload, publish queue and analytics
core/          Shared configuration, constraints and archetypes
intelligence/  Research and planning agents, tools and services
pipeline/      Generation, audio, rendering and quality checks
remotion/      Optional Remotion preview renderer
roblox/        Roblox story builder, stories and scenes
scripts/       Maintenance and verification utilities
examples/      Sample scripts and packages
tests/         pytest suite
docs/          Guides
```

Captions, cuts, sound effects and music ducking are all timed from the measured
narration, not estimated from word counts. [PIPELINE.md](PIPELINE.md) describes
the execution model and quality gates.

## Testing

```powershell
python -m pytest -q
python -m pytest -q -m "not ffmpeg and not windows and not network"   # offline subset
```

CI runs the tests listed in `ci/known_failures.txt` separately.

## Documentation

- [Pipeline notes](PIPELINE.md)
- [Story playbook](docs/story-playbook.md)
- [Sideplot workflow](docs/sideplot-workflow.md) and [agentic mode](docs/sideplot-agentic-mode.md)
- [Brief video workflow](docs/brief-video-workflow.md)
- [Quality operating model](docs/plotflicks-quality-operating-model.md)
- [YouTube analytics](docs/youtube-analytics.md)
- [Daily operations](docs/DAILY_OPS.md)
- [Changelog](docs/CHANGELOG.md)
