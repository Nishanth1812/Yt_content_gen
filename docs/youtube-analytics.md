# Read-only YouTube analytics

Run from the project root after setting up Google OAuth:

```powershell
.\.venv-impl\Scripts\python.exe -m backend.youtube_analytics --authorize
```

`backend/client_secrets.json` must be an OAuth **Desktop app** client, and YouTube Data API v3 and YouTube Analytics API must be enabled for its Google Cloud project. The command opens Google's consent page only when `--authorize` is supplied and no valid report token exists. It stores that read-only token separately at `~/.sideplot_brand_analytics_token.json` (the default `TOKEN_PATH`, overridable with `--token`); it does not use or change the uploader's token.

After the first authorization, run without `--authorize` to refresh the local report:

```powershell
.\.venv-impl\Scripts\python.exe -m backend.youtube_analytics
```

The default output is `~/SideplotAnalytics/youtube_analytics_YYYY-MM-DD.json`, outside the repository; use `--output path.json` to choose another local path. A report is written only after all required reads succeed. It includes accessible videos in the selected channel's uploads playlist and lifetime metrics from the oldest upload through `asOfDate`: views, average view duration, average view percentage, likes, and shares. `engagedViews` is included when the Analytics API accepts that metric; otherwise it is `null`. The report gives the selected channel ID and title, each video's publication date, and age at the report date. `asOfDate` is the requested end date; YouTube reporting can lag, so it does not guarantee that data through that date is complete. Videos have different ages, so use age as context; the report does not rank them or claim that a metric caused performance.

Choose the intended Google account and YouTube channel during OAuth. If the account exposes multiple channels, the command stops rather than choosing one silently; rerun with `--channel-id CHANNEL_ID` after checking the channel ID.

To use a different OAuth client or token file, pass `--client-secrets` and `--token`. The scopes are limited to `youtube.readonly` and `yt-analytics.readonly`; no upload, edit, or monetary scope is requested.

API references: [YouTube Analytics reports.query](https://developers.google.com/youtube/analytics/reference/reports/query), [channel reports and supported metrics](https://developers.google.com/youtube/analytics/channel_reports), and [OAuth authorization](https://developers.google.com/youtube/reporting/guides/authorization).

## From retention curves to story planning

Retention curves are only useful if they reach the plan. The loop is local and offline after the refresh. On a fresh machine the order is:

```powershell
.\.venv-impl\Scripts\python.exe -m backend.youtube_analytics --authorize
.\.venv-impl\Scripts\python.exe -m backend.youtube_analytics
.\.venv-impl\Scripts\python.exe -m pipeline.sideplot_feedback --refresh
```

1. The normal export above writes a dated `~/SideplotAnalytics/youtube_analytics_YYYY-MM-DD.json`. The refresh step seeds `~/SideplotAnalytics/sideplot_report.json` from the newest valid dated export when that planning report does not exist yet, then caches at most eight single-video curves in it (`retentionCurve` plus `retentionRefreshedAt` on each sampled video). Selection is fixed and recorded: published 28–365 days before the snapshot and at least 500 lifetime views. Default seeding only reads the newest dated export and writes the separate planning report; the dated export is never modified. Only an explicitly named report (`--report` / `--output`) is refreshed in place, and nothing is written if the refresh fails. With neither a planning report nor a dated export, the refresh stops with a clear "run `python -m backend.youtube_analytics`" error.
2. `retention_evidence()` reads that file and returns a `RetentionEvidence` record instead of a bare number: snapshot date and its age, curve date and its age, sample size, cohort window, the sampled videos' ages and median views, per-segment medians with min/max, and the caveats. It never raises and never touches the network, so a missing, malformed or stale report is a named status (`no_report`, `malformed`, `stale_snapshot`, `no_curves`, `stale_curves`, `small_sample`) with a reason. If the planning report is missing but a dated export exists, it reads that export read-only and reports `no_curves` with "run `--refresh`" instead of pretending no report exists.
3. `pipeline/sideplot_feedback.py` turns the evidence into planning cues. `planning_cues()` adds a confidence level: `usable` requires at least five complete curves, at least half the sampled videos agreeing on the same weakest segment, and a per-segment spread of at most 0.30. A sample that fails any of those is `thin`, and a thin sample prescribes nothing.
4. `build_from_script()` attaches the evidence to `plan.retention["analytics"]` and appends at most one advisory warning when the plan measurably conflicts with a cue the sample supports (opening shot past the 3.0 s hook window, three or more setup shots before the first turn, or a final beat that is not a turn/reveal/payoff). The warning names the sample it came from. Scenes, narration and durations are never modified, and the analytics block is deliberately kept out of the cache fingerprint so refreshing curves cannot invalidate paid-for media.

Check the current evidence without building anything:

```powershell
.\.venv-impl\Scripts\python.exe -m pipeline.sideplot_feedback
.\.venv-impl\Scripts\python.exe -m pipeline.sideplot_feedback --refresh   # at most eight read-only requests
```

What the evidence cannot say: the curves are lifetime windows of videos with different ages, `audienceWatchRatio` is segment plays per view rather than the share of viewers still watching (it exceeds 1.00 when viewers replay a segment), and `relativeRetentionPerformance` compares a video with similar-length YouTube videos rather than measuring an absolute target. Aggregated medians cannot show what in a story caused retention, so the guidance is written as a candidate test, not a conclusion. Nothing in this loop reads a video, a caption, or private analytics into an external API: the report stays on disk and only these modules read it.
