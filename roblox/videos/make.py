"""Build one Roblox story video with the /roblox skill's kit. Story rules: docs/story-playbook.md.

    python make.py <slug> check            # hook, length, title and caption rules; run before anything else
    python make.py <slug> voice            # narration.wav + timing.json  (needs edge-tts 7.4.x)
    python make.py <slug> snap             # one still per line + contact sheet
    python make.py <slug> render           # out/<slug>/<slug>.mp4 with voice and effects
    python make.py <slug> cover            # out/<slug>/cover.jpg
    python make.py <slug> export           # next C:/Yt_Videos/Sideplot/Video_N: video, cover, metadata
    python make.py <slug> qa <Video_N dir>  # then: python -m pipeline.roblox.qa out/<slug>/run
    python make.py --selftest
"""
import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = Path.home() / ".claude" / "skills" / "roblox"
sys.path.insert(0, str(Path.home() / "claude-animation-skills" / "kit"))

VOICE, RATE = "en-US-AndrewNeural", "+0%"
PAUSE = 0.1   # extra breath after every line, on top of its own gap in stories.json
SR = 48000
HOOKS = {"question", "contrarian", "mistake", "result", "story"}
TRIGGERS = {"surprise", "ego", "fear", "desire"}
REACH_TAGS = {"#fyp", "#foryou", "#foryoupage", "#viral"}
HOOK_SECONDS = 3.0   # same limit as the sync.hook_timing publish gate


def norm(s):
    return "".join(ch for ch in s.lower() if ch.isalnum() or ch == "'")


def load(slug):
    """[(id, text, gap, [effects])] from stories.json."""
    return json.loads((HERE / "stories.json").read_text(encoding="utf-8"))[slug]["lines"]


def check_words(slug):
    """Every word a shot waits for must be in its line, or the render shows a blank frame."""
    lines = {l[0]: {norm(w) for w in l[1].split()} for l in load(slug)}
    src = (HERE / f"{slug}.js").read_text(encoding="utf-8")
    blocks = re.split(r"^shot\('(\w+)'", src, flags=re.M)[1:]
    ids = blocks[::2]
    assert sorted(ids) == sorted(lines), f"shots and lines differ: {set(ids) ^ set(lines)}"
    for sid, body in zip(ids, blocks[1::2]):
        for word in re.findall(r"""(?:since|said)\(["']([^"']*(?:'[a-z]+)?)["']\)""", body):
            assert norm(word) in lines[sid], f"shot {sid} waits for '{word}', which its line never says"


def lint(slug):
    """The story rules a machine can check, before any voice or render time is spent."""
    story = json.loads((HERE / "stories.json").read_text(encoding="utf-8"))[slug]
    meta, lines = story["meta"], story["lines"]
    hook, words = len(lines[0][1].split()), sum(len(l[1].split()) for l in lines)
    titles = meta.get("titles", [])
    ids = [l[0] for l in lines]
    stakes, fake = meta.get("stakes"), meta.get("head_fake")
    low, high = (75, 90) if meta.get("short") else (105, 125)
    rules = [
        (hook <= 8, f"hook is {hook} words, 8 at most"),   # captions.hook_present publish gate
        (low <= words <= high, f"{words} words, keep it {low} to {high}"),
        (not lines[-1][1].rstrip().endswith((".", "!", "?")), "the last line must stop mid-sentence so the hook finishes it"),
        (bool(meta.get("send_to", "").strip()), "send_to must name who a viewer would send this to"),
        (meta.get("hook_type") in HOOKS, f"hook_type must be one of {sorted(HOOKS)}"),
        (meta.get("trigger") in TRIGGERS, f"trigger must be one of {sorted(TRIGGERS)}"),
        (stakes in ids[:len(ids) // 2], "stakes must name a line in the first half that says what can be lost"),
        (stakes in ids and fake in ids[ids.index(stakes) + 1:],
         "head_fake must name a later line that breaks what the viewer expects"),
        (meta.get("payoff") in ids[len(ids) // 2:], "payoff must name the line in the second half that answers the hook"),
        (len(set(titles)) >= 5 and meta.get("title") in titles, "titles needs 5 different ideas, the chosen title among them"),
        (meta.get("question", "").endswith("?"), "question must ask viewers something"),
        (not REACH_TAGS & set(meta.get("hashtags", "").lower().split()), "no reach tags such as #fyp or #viral"),
    ]
    problems = [why for ok, why in rules if not ok]
    assert not problems, f"{slug}: " + "; ".join(problems)


def out_dir(slug):
    d = HERE / "out" / slug
    d.mkdir(parents=True, exist_ok=True)
    return d


def word_starts(text, bounds):
    times = []
    for start, dur, w in bounds:
        n = max(1, len(norm(w)))
        times += [start + dur * k / n for k in range(n)]
    out, pos = [], 0
    for word in text.split():
        out.append([round(times[min(pos, len(times) - 1)], 3), word])
        pos += len(norm(word))
    return out


async def speak(text, mp3):
    import edge_tts
    bounds = []
    with open(mp3, "wb") as f:
        async for c in edge_tts.Communicate(text, VOICE, rate=RATE, boundary="WordBoundary").stream():
            if c["type"] == "audio":
                f.write(c["data"])
            elif c["type"] == "WordBoundary":
                bounds.append((c["offset"] / 1e7, c["duration"] / 1e7, c["text"]))
    assert bounds, f"no word timings for {text!r}"
    return bounds


async def voice(slug):
    lint(slug)
    lines, d = load(slug), out_dir(slug)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        all_bounds = await asyncio.gather(*(speak(l[1], tmp / f"{i:02}.mp3") for i, l in enumerate(lines)))
        timing, parts, clock = [], [], 0.0
        for i, ((sid, text, gap, _), bounds) in enumerate(zip(lines, all_bounds)):
            start = max(0.0, bounds[0][0] - 0.03)
            end = bounds[-1][0] + bounds[-1][1] + 0.08
            dur = round((end - start + gap + PAUSE) * 30) / 30
            wav = tmp / f"{i:02}.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp / f"{i:02}.mp3"),
                            "-af", f"atrim={start}:{end},asetpts=PTS-STARTPTS,apad", "-t", f"{dur}",
                            "-ar", str(SR), "-ac", "1", str(wav)], check=True)
            parts.append(f"file '{wav.as_posix()}'")
            timing.append({"id": sid, "start": round(clock, 4), "dur": dur,
                           "words": word_starts(text, [(b[0] - start, b[1], b[2]) for b in bounds])})
            clock += dur
        assert timing[0]["dur"] <= HOOK_SECONDS, f"the hook takes {timing[0]['dur']:.2f}s to say; cut words"
        (tmp / "list.txt").write_text("\n".join(parts), encoding="utf-8")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(tmp / "list.txt"),
                        "-c:a", "pcm_s16le", str(d / "narration.wav")], check=True)
    (d / "timing.json").write_text(json.dumps(timing), encoding="utf-8")
    print(f"{slug}: {len(timing)} lines, {clock:.1f}s, {sum(len(t['words']) for t in timing)} words")


def effects(slug):
    """narration + synthesized effects -> mix.wav"""
    import numpy as np
    d = out_dir(slug)
    timing = json.loads((d / "timing.json").read_text(encoding="utf-8"))
    with wave.open(str(d / "narration.wav"), "rb") as w:
        voice_ = np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32768 * 0.85
    fx = np.zeros_like(voice_)
    rng = np.random.default_rng(1)
    t = lambda s: np.arange(int(s * SR)) / SR
    env = lambda x, k: np.exp(-x * k) * np.minimum(x * 400, 1)

    def sweep(a, b, s, k, gain):
        x = t(s)
        return gain * np.sin(2 * np.pi * np.cumsum(np.linspace(a, b, len(x))) / SR) * env(x, k)

    def noise(s, smoothing, gain):
        n = np.convolve(rng.uniform(-1, 1, int(s * SR)), np.ones(smoothing) / smoothing, "same")
        return n * np.sin(np.linspace(0, np.pi, len(n))) ** 2 * gain

    sounds = {
        "ding": lambda: sweep(1318, 1318, .9, 5, .11) + sweep(1976, 1976, .9, 7, .07),
        "pop": lambda: sweep(300, 900, .12, 18, .25),
        "boing": lambda: sweep(160, 520, .45, 5, .2),
        "whoosh": lambda: noise(.6, 24, .5),
        "thud": lambda: sweep(110, 45, .45, 9, .45),
        "buzz": lambda: sum(sweep(f, f, .6, 2, .05) for f in (110, 117, 233)),
        "rise": lambda: sweep(200, 1200, .9, 1.5, .09),
        "fall": lambda: sweep(1100, 150, .8, 1.5, .12),
        "roar": lambda: noise(1.0, 120, 2.2) + sweep(95, 60, 1.0, 1.5, .15),
    }
    for (sid, _, _, cues), line in zip(load(slug), timing):
        for name, word in cues:
            at = line["start"]
            if word:
                at += next(x for x, w in line["words"] if norm(w) == norm(word))
            i = int(at * SR)
            part = sounds[name]()[: len(fx) - i]
            fx[i:i + len(part)] += part
    looping = json.loads((HERE / "stories.json").read_text(encoding="utf-8"))[slug]["meta"].get("send_to")
    mix = np.clip(voice_ + fx + music(len(voice_), fade=not looping), -0.98, 0.98)
    with wave.open(str(d / "mix.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((mix * 32767).astype(np.int16).tobytes())


def music(n, fade=True):
    """A soft plucked loop (C, Am, F, G), far under the voice. Made in code, so no licence to track.
    Looping stories keep it at full level to the last sample."""
    import numpy as np
    chords = [(261.6, 329.6, 392.0), (220.0, 261.6, 329.6), (174.6, 220.0, 261.6), (196.0, 246.9, 293.7)]
    step, out = int(SR * 60 / 112 / 2), np.zeros(n)
    x = np.arange(int(SR * .45)) / SR
    for k in range(n // step + 1):
        chord = chords[(k // 8) % 4]
        f = chord[(0, 1, 2, 1, 0, 2, 1, 2)[k % 8]] * 2
        note = (np.sin(2 * np.pi * f * x) + .3 * np.sin(4 * np.pi * f * x)) * np.exp(-x * 9) * np.minimum(x * 300, 1) * .028
        if k % 4 == 0:
            note += np.sin(np.pi * chord[0] * x) * np.exp(-x * 5) * np.minimum(x * 200, 1) * .05
        i = k * step
        out[i:i + len(note)] += note[: max(0, n - i)]
    return out * np.clip((n - np.arange(n)) / SR, 0, 1) if fade else out


def prepare(slug):
    import anim
    check_words(slug)
    d = out_dir(slug)
    timing = json.loads((d / "timing.json").read_text(encoding="utf-8"))
    kit = (SKILL / "template.html").read_text(encoding="utf-8")
    cut = kit.index("// #  SCENE")
    head = kit[: kit.rfind("\n// ####", 0, cut) + 1]
    page = (head + (HERE / "engine.js").read_text(encoding="utf-8")
            + (HERE / f"{slug}.js").read_text(encoding="utf-8") + "\nstart(COVER);\n</script>\n</div>\n</body></html>\n")
    template = d / "template.html"
    template.write_text(page, encoding="utf-8")
    dur = timing[-1]["start"] + timing[-1]["dur"]
    work = d / ".work"
    anim.prepare(template, {"lines": timing}, dur, work, three=True)
    return anim, work, timing, d


def shoot(work, frames, *what):
    """render.cjs: parallel headless Chrome pages, much faster than the kit's snapshot and render"""
    for f in frames.glob("*.jpg") if frames.exists() else []:
        f.unlink()
    subprocess.run(["node", str(HERE / "render.cjs"), str(work), str(frames), os.environ.get("PAGES", "4"), *what], check=True)


def cover(slug):
    anim, work, timing, d = prepare(slug)
    shots = d / "cover"
    shoot(work, shots, "-1")
    (shots / "f00000.jpg").replace(d / "cover.jpg")


def snap(slug, times=None):
    anim, work, timing, d = prepare(slug)
    times = times or [round(l["start"] + l["dur"] * 0.7, 2) for l in timing]
    shots = d / "snaps"
    shoot(work, shots, ",".join(f"{t:g}" for t in times))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(shots / "f%05d.jpg"),
                    "-vf", f"scale=270:480,tile=7x{-(-len(times) // 7)}", "-frames:v", "1", str(d / "sheet.jpg")], check=True)
    print(d / "sheet.jpg")


def integrated_lufs(path, chain=""):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn",
                        "-af", f"{chain},ebur128" if chain else "ebur128", "-f", "null", "-"],
                       capture_output=True, encoding="utf-8", errors="replace", check=True)
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)[-1])


def loudness_filter(wav):
    """Gain then limiter, corrected for what the limiter takes off; one-pass loudnorm landed 1.2 LU low."""
    gain = -14 - integrated_lufs(wav)
    for _ in range(3):
        gain += -14 - integrated_lufs(wav, f"volume={gain:.2f}dB,alimiter=limit=0.79:level=false")
    return f"volume={gain:.2f}dB,alimiter=limit=0.79:level=false"


def render(slug):
    anim, work, timing, d = prepare(slug)
    dur = timing[-1]["start"] + timing[-1]["dur"]
    frames = d / "frames"
    shoot(work, frames, "--fps", "30", f"{dur:.3f}")
    effects(slug)
    final = d / f"{slug}.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", "30", "-i", str(frames / "f%05d.jpg"), "-i", str(d / "mix.wav"),
                    "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-af", loudness_filter(d / "mix.wav"),
                    "-ar", str(SR), "-c:a", "aac", "-b:a", "192k", "-shortest", str(final)], check=True)
    print("done", final)


def metadata(meta):
    """Copy-ready text in the headings src/backend/sideplot_youtube_schedule.py reads."""
    tags = meta["hashtags"].replace("#", "").replace(" ", ", ")
    body = f"{meta['hook']}\n{meta['question']} 👇"
    return (f"YOUTUBE SHORTS\n==============\nTITLE\n=====\n{meta['title']}\n"
            f"DESCRIPTION\n===========\n{body}\nSubscribe for more 🍿\n\n{meta['hashtags']}\n"
            f"TAGS\n====\n{tags}\n\n"
            f"INSTAGRAM REELS\n===============\nCAPTION\n=======\n{body}\nFollow for more 🍿\n"
            f"HASHTAGS\n========\n{' '.join(meta['hashtags'].split()[:5])}\nALT TEXT\n========\n{meta['alt']}\n")


def export(slug, root=Path("C:/Yt_Videos/Sideplot")):
    """One finished video per new Video_N folder; never overwrites."""
    import shutil
    d = out_dir(slug)
    master, art = d / f"{slug}.mp4", d / "cover.jpg"
    assert master.exists() and art.exists(), "render and cover first"
    used = [int(m.group(1)) for p in root.iterdir() if (m := re.fullmatch(r"Video_(\d+)", p.name))]
    target = root / f"Video_{max(used, default=0) + 1}"
    target.mkdir()
    shutil.copy(master, target / "master.mp4")
    shutil.copy(art, target / "cover.jpg")
    meta = json.loads((HERE / "stories.json").read_text(encoding="utf-8"))[slug]["meta"]
    (target / "metadata.txt").write_text(metadata(meta), encoding="utf-8")
    print(slug, "->", target)


def qa_run(slug, folder):
    """out/<slug>/run: the exported master plus the evidence `python -m pipeline.roblox.qa` reads."""
    import shutil
    from pipeline.qa import frame_checks as fc
    folder, d = Path(folder), out_dir(slug)
    run = d / "run"
    run.mkdir(exist_ok=True)
    shutil.copy(folder / "master.mp4", run / "master.mp4")
    timing = json.loads((d / "timing.json").read_text(encoding="utf-8"))
    captions = []
    for line in timing:
        times = [line["start"] + t for t, _ in line["words"]] + [line["start"] + line["dur"]]
        captions += [{"text": w, "start": round(times[i], 3), "end": round(min(times[i + 1], times[i] + 1.0), 3)}
                     for i, (_, w) in enumerate(line["words"])]
    total = timing[-1]["start"] + timing[-1]["dur"]
    boxes = [e["box"] for e in fc.caption_boxes(run / "master.mp4", [(c["start"] + c["end"]) / 2 for c in captions][::3],
                                                  (1080, 1920)) if e["box"]]
    first = timing[1]["start"]

    def save(name, data):
        (run / name).write_text(json.dumps(data, indent=1), encoding="utf-8")

    save("claims.json", {"claims": [], "fiction": True})
    save("qa_context.json", {
        "captions": captions, "script": " ".join(c["text"] for c in captions),
        "on_screen_hook": load(slug)[0][1], "hook_audio_end": round(first, 3),
        "target_duration": round(total, 3), "min_duration": 15, "max_duration": 60,
        "cover_path": str(folder / "cover.jpg"),
        "caption_style": {"rendered_left_x": min(b[0] for b in boxes), "rendered_right_x": max(b[2] for b in boxes),
                          "rendered_bottom_y": max(b[3] for b in boxes), "safe_max_y": 1250, "safe_right_x": 900},
        "asset_licenses": ["Animation made in code with three.js and the claude-animation-skills character kit",
                           "Narration: Microsoft online TTS through edge-tts, as used elsewhere in this project",
                           "Sound effects and music: synthesized by make.py"],
    })
    save("qa_extra.json", {
        "hook_start_s": captions[0]["start"], "anomaly_start_s": 0.0,
        "anomaly_description": json.loads((HERE / "stories.json").read_text(encoding="utf-8"))[slug]["meta"]["alt"],
        "alignment": {"aligned": True, "source": "TTS word boundaries"},
    })
    print(run, f"{total:.2f}s", len(captions), "captions")


def selftest():
    assert norm("Zara's!") == "zara's"
    assert word_starts("hi there", [(0.0, 0.2, "hi"), (0.3, 0.5, "there")]) == [[0.0, "hi"], [0.3, "there"]]
    for slug in json.loads((HERE / "stories.json").read_text(encoding="utf-8")):
        if (HERE / f"{slug}.js").exists():
            check_words(slug)
            print(slug, "ok")


if __name__ == "__main__":
    if sys.argv[1] == "--selftest":
        selftest()
    elif sys.argv[2] == "check":
        lint(sys.argv[1])
        print(sys.argv[1], "ok")
    elif sys.argv[2] == "voice":
        asyncio.run(voice(sys.argv[1]))
    elif sys.argv[2] == "snap":
        snap(sys.argv[1], [float(x) for x in sys.argv[3].split(",")] if len(sys.argv) > 3 else None)
    elif sys.argv[2] == "qa":
        sys.path.insert(0, str(HERE.parents[1] / "src"))
        qa_run(sys.argv[1], sys.argv[3])
    elif sys.argv[2] == "export":
        export(sys.argv[1])
    elif sys.argv[2] == "cover":
        cover(sys.argv[1])
    else:
        render(sys.argv[1])
