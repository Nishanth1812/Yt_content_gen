"""Build one Roblox story video with the /roblox skill's kit. Story rules: docs/story-playbook.md.

    python make.py <slug> check            # hook, length, title and caption rules; run before anything else
    python make.py <slug> voice            # narration.wav + timing.json  (needs edge-tts 7.4.x)
    python make.py <slug> snap             # one still per line + contact sheet
    python make.py <slug> render           # out/<slug>/<slug>.mp4 with voice and effects
    python make.py <slug> cover            # out/<slug>/cover.jpg
    python make.py <slug> carousel <id,id,...>  # out/<slug>/carousel: 4:5 Instagram slides, then the question
    python make.py cards                      # cards.json -> out/cards/<group>/: posts (4:5) and stories (9:16)
    python make.py <slug> export           # next C:/Yt_Videos/Sideplot/Video_N: video, cover, metadata
    python make.py <slug> qa <Video_N dir>  # then: python -m pipeline.roblox.qa out/<slug>/run
    python make.py --selftest
"""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import wave
from difflib import SequenceMatcher
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
HERE = Path(os.environ["ROBLOX_STORY_ROOT"]).resolve() if os.environ.get("ROBLOX_STORY_ROOT") else CODE_DIR
SKILL = Path.home() / ".claude" / "skills" / "roblox"
sys.path.insert(0, str(Path.home() / "claude-animation-skills" / "kit"))

VOICE, RATE = "en-US-AndrewNeural", "+0%"
PAUSE = 0.0   # stored line gaps are the whole 0 to 0.1 s budget from the playbook
GAP_MAX = 0.1
LOUDNESS_TARGET = -14.0
LOUDNESS_TOLERANCE = 0.5
# Spoken captions sit near y=1190; townRule is at y=240/340 and Follow for more at y=1420.
SPOKEN_CAPTION_BAND = (0.52, 0.70)
SR = 48000
HOOKS = {"question", "contrarian", "mistake", "result", "story"}
TRIGGERS = {"surprise", "ego", "fear", "desire"}
REACH_TAGS = {"#fyp", "#foryou", "#foryoupage", "#viral"}
# Niche search terms, chosen by the owner on 2026-12-31. Instagram takes 5 hashtags at most.
INSTAGRAM_TAGS = "#roblox #robloxstory #robloxstorytime #storytime #crush"
# Shorts descriptions do not link, so the handle has to be readable.
INSTAGRAM_LINE = "More on Instagram 👉 instagram.com/siedplot"
INSTAGRAM_KEYWORDS = "roblox story, roblox storytime, roblox animation, school crush story, funny story"
YOUTUBE_TAGS = ("roblox, roblox story, roblox storytime, roblox animation, roblox shorts, storytime, "
                "crush story, school story, animated story, funny story")
HOOK_SECONDS = 3.0   # same limit as the sync.hook_timing publish gate
CAST = ("Noah", "Zara", "Tyler", "Max", "Mia")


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
    hooks = (lines[0][1], meta.get("hook", ""))
    unheard = [f"'{word}' in line {sid}" for sid, text, _, cues in lines for _, word in cues
               if word and norm(word) not in {norm(w) for w in text.split()}]
    titles = meta.get("titles", [])
    ids = [l[0] for l in lines]
    stakes, fake = meta.get("stakes"), meta.get("head_fake")
    low, high = (75, 90) if meta.get("short") else (105, 125)
    if meta.get("remake"):                                            # ~22 s recut of a story already posted
        low, high = 50, 70
    posted, title = meta.get("posted"), meta.get("title", "")   # posted stories predate the owner's channel rules
    rules = [
        (posted or lines[0][1].startswith("In this town,"), "line 1 must say the town rule: 'In this town, ...'"),
        (posted or (len(re.findall(r"\b[A-Z]{2,}\b", title)) == 1 and any(ord(c) >= 0x2600 for c in title)),
         "the title needs an emoji and exactly one capitalized word"),
        (not any(re.match(r"(He|She|They|Him|Her)\b", h) for h in hooks),
         "the hook must not open on a pronoun a stranger cannot place"),
        (not any(re.search(rf"\b({'|'.join(CAST)})\b", h) for h in hooks), "the hook must not name a cast member"),
        (not unheard, f"sound cues wait for words their line never says: {', '.join(unheard)}"),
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
        (posted or all(0 <= float(gap) <= GAP_MAX for _, _, gap, _ in lines),
         f"line gaps must stay between 0 and {GAP_MAX} s"),
    ]
    problems = [why for ok, why in rules if not ok]
    assert not problems, f"{slug}: " + "; ".join(problems)
    js = HERE / f"{slug}.js"
    if js.exists():
        check_words(slug)
        loop = re.search(r"^shot\('loop'.*?(?=^shot\(|\Z)", js.read_text(encoding="utf-8"), flags=re.M | re.S)
        assert loop and "opening(" in loop[0], f"{slug}: the loop shot must call opening(), or the rewatch loop breaks"


def lint_cards(cards_data):
    """Carousel rules for cards.json: 7 slides, a hook a stranger can follow, the follow line alone at the end."""
    problems = []
    for name, group in cards_data.items():
        texts = [text for _, text in group["slides"]]
        if group.get("story") or len(texts) <= 1:
            continue
        rules = [
            (len(texts) == 7, f"{len(texts)} slides, a carousel takes 7"),
            (not re.match(r"(He|She|They)\b", texts[0]), "slide 1 must not open on a pronoun"),
            ("Follow for more" in texts[-1], "the last slide must say 'Follow for more'"),
            (not any("Follow for more" in t for t in texts[:-1]), "'Follow for more' belongs on the last slide only"),
        ]
        problems += [f"{name}: {why}" for ok, why in rules if not ok]
    return problems


def out_dir(slug):
    d = HERE / "out" / slug
    d.mkdir(parents=True, exist_ok=True)
    return d


def word_starts(text, bounds):
    times = []
    for start, dur, w in bounds:
        n = max(1, len(norm(w)))
        times += [start + dur * k / n for k in range(n)]
    starts, pos = [], 0
    for word in text.split():
        starts.append(round(times[min(pos, len(times) - 1)], 3))
        pos += len(norm(word))
    last_end = round(bounds[-1][0] + bounds[-1][1], 3) if bounds else 0.0
    out = []
    for i, word in enumerate(text.split()):
        end = starts[i + 1] if i + 1 < len(starts) else max(starts[i], last_end)
        out.append([starts[i], word, round(end, 3)])
    return out


def _file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def timing_fingerprint(slug):
    """Hash of the inputs that must still match a voiced timing.json."""
    scene = HERE / ("cards.js" if slug == "cards" else f"{slug}.js")
    payload = {
        "lines": load(slug) if slug != "cards" else json.loads((HERE / "cards.json").read_text(encoding="utf-8")),
        "voice": VOICE,
        "rate": RATE,
        "engine": _file_digest(CODE_DIR / "engine.js"),
        "scene": _file_digest(scene),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def write_timing(slug, timing):
    payload = {"fingerprint": timing_fingerprint(slug), "voice": VOICE, "rate": RATE, "lines": timing}
    (out_dir(slug) / "timing.json").write_text(json.dumps(payload), encoding="utf-8")


def read_timing(slug, *, check=True):
    path = HERE / "out" / slug / "timing.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    if slug == "cards" or not check:
        return raw["lines"] if isinstance(raw, dict) else raw
    assert isinstance(raw, dict) and "lines" in raw and raw.get("fingerprint") == timing_fingerprint(slug), (
        f"{slug}: timing.json does not match the story lines, VOICE/RATE, engine.js or {slug}.js; run voice again")
    return raw["lines"]


def word_end(line, index):
    word = line["words"][index]
    if len(word) > 2:
        return float(word[2])
    if index + 1 < len(line["words"]):
        return float(line["words"][index + 1][0])
    return float(line["dur"])


def hook_audio_end(timing):
    """When the last hook word finishes, not when the next line starts."""
    hook = timing[0]
    return round(hook["start"] + word_end(hook, len(hook["words"]) - 1), 3)


def caption_timeline(timing):
    """Same grouping and hold rules as engine.js, with the last caption held to video end."""
    total = timing[-1]["start"] + timing[-1]["dur"]
    captions = []
    for i, line in enumerate(timing):
        words = line["words"]
        k = 0
        while k < len(words):
            n = 1
            first, second = words[k][1], words[k + 1][1] if k + 1 < len(words) else None
            if second and not re.search(r"[.,!?]$", first) and len(first + second) <= 11:
                n = 2
            t0 = 0.0 if i == 0 and k == 0 else line["start"] + words[k][0]
            if k + n < len(words):
                t1 = line["start"] + words[k + n][0]
            elif i + 1 < len(timing):
                t1 = line["start"] + line["dur"]
            else:
                t1 = total
            text = " ".join(w[1] for w in words[k:k + n])
            captions.append({"text": re.sub(r"[.,]+$", "", text), "start": round(t0, 3), "end": round(t1, 3)})
            k += n
    return captions


def alignment_evidence(slug, timing):
    """TTS word windows plus a script_ratio against the story lines."""
    words = []
    for line in timing:
        for i, item in enumerate(line["words"]):
            start = round(line["start"] + item[0], 3)
            end = round(line["start"] + word_end(line, i), 3)
            words.append({"word": item[1], "text": item[1], "start": start, "end": end})
    script = [norm(w) for line in load(slug) for w in line[1].split()]
    heard = [norm(w["word"]) for w in words]
    ratio = SequenceMatcher(None, script, heard, autojunk=False).ratio() if script or heard else 0.0
    return {"words": words, "script_ratio": round(ratio, 4), "method": "edge-tts-word-boundary",
            "audio_duration": round(timing[-1]["start"] + timing[-1]["dur"], 3)}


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
        hook_end = hook_audio_end(timing)
        assert hook_end <= HOOK_SECONDS, f"the hook takes {hook_end:.2f}s to say; cut words"
        (tmp / "list.txt").write_text("\n".join(parts), encoding="utf-8")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(tmp / "list.txt"),
                        "-c:a", "pcm_s16le", str(d / "narration.wav")], check=True)
    write_timing(slug, timing)
    print(f"{slug}: {len(timing)} lines, {clock:.1f}s, {sum(len(t['words']) for t in timing)} words")


def effects(slug):
    """narration + synthesized effects -> mix.wav"""
    import numpy as np
    d = out_dir(slug)
    timing = read_timing(slug)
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
                at += next(item[0] for item in line["words"] if norm(item[1]) == norm(word))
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
    if slug != "cards":   # cards are stills with no narration to wait for
        check_words(slug)
    d = out_dir(slug)
    timing = read_timing(slug)
    kit = (SKILL / "template.html").read_text(encoding="utf-8")
    cut = kit.index("// #  SCENE")
    head = kit[: kit.rfind("\n// ####", 0, cut) + 1]
    page = (head + (CODE_DIR / "engine.js").read_text(encoding="utf-8")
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
    subprocess.run(["node", str(CODE_DIR / "render.cjs"), str(work), str(frames), os.environ.get("PAGES", "4"), *what], check=True)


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


def slide_texts(slug, ids):
    """One slide per chosen line, then the question with a follow line."""
    lines = {l[0]: l[1] for l in load(slug)}
    meta = json.loads((HERE / "stories.json").read_text(encoding="utf-8"))[slug]["meta"]
    assert len(ids) == 6 and len(set(ids)) == 6 and set(ids) <= set(lines), (
        f"pick 6 line ids from {list(lines)}; the question slide makes 7")
    return [lines[i] for i in ids] + [f"{meta['question']}\nFollow for more"]


def carousel(slug, ids):
    texts = slide_texts(slug, ids)
    anim, work, timing, d = prepare(slug)
    at = {l["id"]: round(l["start"] + l["dur"] * 0.7, 2) for l in timing}
    shots = d / "carousel"
    os.environ["QUERY"] = "bare"   # engine.js leaves the video captions off
    stakes = json.loads((HERE / "stories.json").read_text(encoding="utf-8"))[slug]["meta"]["stakes"]
    shoot(work, shots, ",".join(f"{at[i]:g}" for i in ids + [stakes]))
    for n, text in enumerate(texts):
        lettered(shots / f"f{n:05}.jpg", text, shots / f"slide{n + 1}.jpg", slide_num=n + 1, slide_total=len(texts))
    for f in shots.glob("f*.jpg"):
        f.unlink()
    print(shots)


def lettered(source, text, target, story=False, slide_num=None, slide_total=None):
    """Words on a still. Posts are cut to 4:5 with words and counter inside the centre square, which Meta can crop to."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.open(source)
    if not story:
        img = img.crop((0, 100, 1080, 1450))
    draw = ImageDraw.Draw(img)
    size = 84
    font = ImageFont.truetype("C:/Windows/Fonts/ariblk.ttf", size)
    rows = []
    for part in text.split("\n"):
        row = ""
        for word in part.split():
            if row and draw.textlength(f"{row} {word}", font) > 960:
                rows.append(row)
                row = word
            else:
                row = f"{row} {word}".strip()
        rows.append(row)
    y = (1520 if story else 1190) - len(rows) * size * 1.2
    for row in rows:
        draw.text((540, y), row, font=font, fill="#ffffff", stroke_width=10, stroke_fill="#111111", anchor="ma")
        y += size * 1.2
    if not story and slide_total and slide_total > 1:   # progress, and a swipe cue until the last slide
        cue = f"{slide_num}/{slide_total}" + ("  SWIPE >" if slide_num < slide_total else "")
        small = ImageFont.truetype("C:/Windows/Fonts/ariblk.ttf", 38)
        draw.text((1030, 155), cue, font=small, fill="#ffffff", stroke_width=6, stroke_fill="#111111", anchor="ra")
    img.save(target, quality=93)


def cards():
    groups = json.loads((HERE / "cards.json").read_text(encoding="utf-8"))
    problems = lint_cards(groups)
    assert not problems, "; ".join(problems)
    slides = [(sid, text) for g in groups.values() for sid, text in g["slides"]]
    timing = [{"id": sid, "start": float(i), "dur": 1.0, "words": [[0.0, w] for w in text.split()]}
              for i, (sid, text) in enumerate(slides)]
    d = out_dir("cards")
    (d / "timing.json").write_text(json.dumps(timing), encoding="utf-8")
    anim, work, timing, d = prepare("cards")
    os.environ["QUERY"] = "bare"
    shots = d / "shots"
    shoot(work, shots, ",".join(f"{i + .5:g}" for i in range(len(slides))))
    frames = (shots / f"f{i:05}.jpg" for i in range(len(slides)))
    for name, group in groups.items():
        folder, story = d / name, group.get("story", False)
        folder.mkdir(exist_ok=True)
        for n, (sid, text) in enumerate(group["slides"], 1):
            lettered(next(frames), text, folder / f"{sid}.jpg", story, n, len(group["slides"]))
        for old in folder.glob("*.jpg"):   # a deleted or renamed slide must not get posted
            if old.stem not in {sid for sid, _ in group["slides"]}:
                old.unlink()
        if not story and group.get("hook") and group.get("question"):
            (folder / "caption.txt").write_text(instagram_caption(group["hook"], group["question"]), encoding="utf-8")
    print(d)


def integrated_lufs(path, chain=""):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn",
                        "-af", f"{chain},ebur128" if chain else "ebur128", "-f", "null", "-"],
                       capture_output=True, encoding="utf-8", errors="replace", check=True)
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)[-1])


def loudness_filter(wav):
    """Gain then limiter, remeasured only while the result is outside tolerance."""
    gain = LOUDNESS_TARGET - integrated_lufs(wav)
    chain = f"volume={gain:.2f}dB,alimiter=limit=0.79:level=false"
    for _ in range(3):
        measured = integrated_lufs(wav, chain)
        if abs(measured - LOUDNESS_TARGET) <= LOUDNESS_TOLERANCE:
            return chain
        gain += LOUDNESS_TARGET - measured
        chain = f"volume={gain:.2f}dB,alimiter=limit=0.79:level=false"
    return chain


def render(slug):
    lint(slug)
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


def instagram_caption(hook, question):
    """Ready to paste: hook, question, follow line, keywords, then the hashtags as the last block."""
    ask = question if "👇" in question else f"{question} 👇"
    return f"{hook}\n{ask}\nFollow for more 🍿\n\n{INSTAGRAM_KEYWORDS}\n\n{INSTAGRAM_TAGS}"


def metadata(meta):
    """Copy-ready text in the headings src/backend/sideplot_youtube_schedule.py reads."""
    body = f"{meta['hook']}\n{meta['question']} 👇"
    caption, _, hashtags = instagram_caption(meta["hook"], meta["question"]).rpartition("\n\n")
    return (f"YOUTUBE SHORTS\n==============\nTITLE\n=====\n{meta['title']}\n"
            f"DESCRIPTION\n===========\n{body}\nSubscribe for more 🍿\n{INSTAGRAM_LINE}\n\n{meta['hashtags']}\n"
            f"TAGS\n====\n{YOUTUBE_TAGS}\n\n"
            f"INSTAGRAM REELS\n===============\nCAPTION\n=======\n{caption}\n"
            f"HASHTAGS\n========\n{hashtags}\nALT TEXT\n========\n{meta['alt']}\n")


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
    timing = read_timing(slug)
    captions = caption_timeline(timing)
    alignment = alignment_evidence(slug, timing)
    total = timing[-1]["start"] + timing[-1]["dur"]
    boxes = [e["box"] for e in fc.caption_boxes(run / "master.mp4", [(c["start"] + c["end"]) / 2 for c in captions][::3],
                                                  (1080, 1920), caption_band=SPOKEN_CAPTION_BAND) if e["box"]]
    assert boxes, "no spoken caption box found in the caption band"

    def save(name, data):
        (run / name).write_text(json.dumps(data, indent=1), encoding="utf-8")

    measured = bool(alignment["words"]) and alignment["script_ratio"] is not None
    save("claims.json", {"claims": [], "fiction": True})
    save("qa_context.json", {
        "captions": captions, "script": " ".join(item[1] for line in timing for item in line["words"]),
        "alignment": alignment,
        "on_screen_hook": load(slug)[0][1], "hook_audio_end": hook_audio_end(timing),
        "target_duration": round(total, 3), "min_duration": 15, "max_duration": 60,
        "cover_path": str(folder / "cover.jpg"),
        "caption_style": {"rendered_left_x": min(b[0] for b in boxes), "rendered_right_x": max(b[2] for b in boxes),
                          "rendered_bottom_y": max(b[3] for b in boxes), "safe_max_y": 1250, "safe_right_x": 900,
                          "caption_band": list(SPOKEN_CAPTION_BAND)},
        "asset_licenses": ["Animation made in code with three.js and the claude-animation-skills character kit",
                           "Narration: Microsoft online TTS through edge-tts, as used elsewhere in this project",
                           "Sound effects and music: synthesized by make.py"],
    })
    extra_alignment = {"source": "TTS word boundaries", "script_ratio": alignment["script_ratio"]}
    if measured:
        extra_alignment["aligned"] = alignment["script_ratio"] >= 0.98
    save("qa_extra.json", {
        "hook_start_s": captions[0]["start"], "anomaly_start_s": 0.0,
        "anomaly_description": json.loads((HERE / "stories.json").read_text(encoding="utf-8"))[slug]["meta"]["alt"],
        "alignment": extra_alignment,
    })
    print(run, f"{total:.2f}s", len(captions), "captions")


def selftest():
    assert norm("Zara's!") == "zara's"
    assert word_starts("hi there", [(0.0, 0.2, "hi"), (0.3, 0.5, "there")]) == [[0.0, "hi", 0.3], [0.3, "there", 0.8]]
    for slug in json.loads((HERE / "stories.json").read_text(encoding="utf-8")):
        if (HERE / f"{slug}.js").exists():
            lint(slug)
            ids = [line[0] for line in load(slug)]
            chosen = ids[:6]
            assert slide_texts(slug, chosen)[0] == load(slug)[0][1] and len(slide_texts(slug, chosen)) == 7
            for bad in ([], ["no-such-line"], chosen[:5], chosen + chosen[:1], [chosen[0]] * 6):
                try:
                    slide_texts(slug, bad)
                except AssertionError:
                    continue
                raise AssertionError(f"slide_texts took {bad}")
            print(slug, "ok")
    groups = json.loads((HERE / "cards.json").read_text(encoding="utf-8"))
    problems = lint_cards(groups)
    assert not problems, "; ".join(problems)
    ids = [sid for g in groups.values() for sid, _ in g["slides"]]
    shots = re.findall(r"^shot\('(\w+)'", (HERE / "cards.js").read_text(encoding="utf-8"), flags=re.M)
    assert len(ids) == len(set(ids)) and sorted(ids) == sorted(shots), f"cards and shots differ: {set(ids) ^ set(shots)}"
    assert all(len(g["slides"]) <= 10 for g in groups.values() if not g.get("story")), "Instagram takes 10 slides"
    print("cards ok")


if __name__ == "__main__":
    if sys.argv[1] == "--selftest":
        selftest()
    elif sys.argv[1] == "cards":
        cards()
    elif sys.argv[2] == "check":
        lint(sys.argv[1])
        print(sys.argv[1], "ok")
    elif sys.argv[2] == "voice":
        asyncio.run(voice(sys.argv[1]))
    elif sys.argv[2] == "snap":
        snap(sys.argv[1], [float(x) for x in sys.argv[3].split(",")] if len(sys.argv) > 3 else None)
    elif sys.argv[2] == "qa":
        sys.path.insert(0, str(CODE_DIR.parents[1] / "src"))
        qa_run(sys.argv[1], sys.argv[3])
    elif sys.argv[2] == "carousel":
        carousel(sys.argv[1], sys.argv[3].split(","))
    elif sys.argv[2] == "export":
        export(sys.argv[1])
    elif sys.argv[2] == "cover":
        cover(sys.argv[1])
    else:
        render(sys.argv[1])
