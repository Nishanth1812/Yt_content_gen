# Windows owner baseline checklist

Owner only: record Windows version, Python version, hardware, available disk, configuration and output_root. Follow `docs/SIDEPLOT_STYLE.md` for Sideplot. In Git Bash:

```bash
export PATH="/c/Users/Devab/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-7.1.1-full_build/bin:$PATH"
.venv-impl/Scripts/python.exe -m pytest -q -m "not ffmpeg and not windows and not network" -rs
.venv-impl/Scripts/python.exe scripts/smoke_media.py
```

Run one Sideplot and one ClipNova using the existing entry points and owner configuration. Record exact commands, exit codes, logs, failures and output paths under `<output_root>/Sideplot/` and `<output_root>/ClipNova/`. Verify each finished export contains `master.mp4`, `cover.jpg`, and `metadata.txt`. Paste dated evidence and outcomes into `docs/V2_BASELINE_RESULTS.md`; until then Windows remains pending.

Replace the example inputs below with an owner-approved Sideplot script and licensed ClipNova URL list, and set the configured output root in the project's environment. Do not use the same path for the Sideplot working output and finished exports:

```bash
.venv-impl/Scripts/python.exe -m pipeline.sideplot --script "C:/path/to/owner-script.txt" --fiction --publish
.venv-impl/Scripts/python.exe run_pipeline.py --mode clipnova --urls "C:/path/to/licensed-clips.txt"
```

Remove `--fiction` for a factual script or use `--factual` as appropriate. Sideplot `--publish` writes `<output_root>/Sideplot/Video_N/`; ClipNova exports under `<output_root>/ClipNova/`. Record the actual printed paths and the date, input identifiers, commands, counts, failures and evidence for each run.

Windows subprocess kill: run `python -m pytest tests/test_subprocess_runner.py -q -k windows` and confirm a timed-out child that spawned a grandchild is fully terminated.
