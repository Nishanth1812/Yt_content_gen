"""Narrate story01 shot by shot with the free edge-tts voice and record word timings.
Writes narration.wav and timing.json. Needs ffmpeg on PATH."""
import asyncio, json, subprocess, tempfile, sys
from pathlib import Path
import edge_tts

HERE = Path(__file__).resolve().parent
VOICE, RATE = "en-US-AndrewNeural", "+18%"
# (line, extra silence after it). Order must match SHOTS in client.luau.
SHOTS = [
    ("If this number hits one hundred, the whole school finds out who I love.", 0.15),
    ("It's on eighty-five.", 0.35),
    ("In this town, when you like someone, the nearest screen counts it.", 0.1),
    ("At one hundred, it shows their name.", 0.15),
    ("Principal Cruz hit a hundred on Monday. Her name was Donut.", 0.35),
    ("I'm Noah, and I sit right under the school scoreboard.", 0.1),
    ("So for three years, I have not looked at Zara. Not once.", 0.2),
    ("Today, she sat down next to me.", 0.4),
    ("Ninety. I thought about taxes.", 0.1),
    ("Ninety-four. Wet socks.", 0.1),
    ("Ninety-seven. Bro, she's only tying her shoe!", 0.15),
    ("Then Tyler saw it. Noah's about to blow! Look, everyone!", 0.2),
    ("And I was three points away.", 0.8),  # end of part 1
    ("The whole gym is staring at me, because I'm three points from showing them who I love.", 0.3),  # part 2
    ("Tyler wanted to show her a real number. He flexed. He winked.", 0.25),
    ("The screen said three. Then it hit a hundred, and showed his name. Tyler.", 0.45),
    ("He ran.", 0.3),
    ("Ninety-eight. Ninety-nine.", 0.25),
    ("Why won't you look at me? she asked.", 0.3),
    ("So I did.", 0.45),
    ("The scoreboard didn't even count. It just broke.", 0.3),
    ("Then every other screen in the gym lit up. One hundred. One hundred. One hundred.", 0.2),
    ("I didn't do that.", 0.35),
    ("And the name on them was mine.", 0.7),
    ("Tyler's still says Tyler.", 0.8),
]

def norm(s):
    return "".join(ch for ch in s.lower() if ch.isalnum())

def word_starts(text, bounds):
    """Start time of each script word, matched to the voice's boundaries by character position."""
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
    bounds = []
    with open(mp3, "wb") as f:
        async for c in edge_tts.Communicate(text, VOICE, rate=RATE, boundary="WordBoundary").stream():
            if c["type"] == "audio":
                f.write(c["data"])
            elif c["type"] == "WordBoundary":
                bounds.append((c["offset"] / 1e7, c["duration"] / 1e7, c["text"]))
    assert bounds, f"no word timings for {text!r}"
    return bounds

async def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        all_bounds = await asyncio.gather(*(speak(t, tmp / f"{i:02}.mp3") for i, (t, _) in enumerate(SHOTS)))
        timing, parts = [], []
        for i, ((text, gap), bounds) in enumerate(zip(SHOTS, all_bounds)):
            start = max(0.0, bounds[0][0] - 0.03)
            end = bounds[-1][0] + bounds[-1][1] + 0.08
            # whole frames, so the picture and the sound cannot drift apart
            dur = round((end - start + gap) * 30) / 30
            wav = tmp / f"{i:02}.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp / f"{i:02}.mp3"),
                            "-af", f"atrim={start}:{end},asetpts=PTS-STARTPTS,apad", "-t", f"{dur}",
                            "-ar", "48000", "-ac", "1", str(wav)], check=True)
            parts.append(f"file '{wav.as_posix()}'")
            words = word_starts(text, [(b[0] - start, b[1], b[2]) for b in bounds])
            timing.append({"dur": dur, "speech": round(end - start, 3), "words": words})
        (tmp / "list.txt").write_text("\n".join(parts), encoding="utf-8")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(tmp / "list.txt"),
                        "-af", "loudnorm=I=-14:TP=-1.5", "-ar", "48000", str(HERE / "narration.wav")], check=True)
    (HERE / "timing.json").write_text(json.dumps(timing), encoding="utf-8")
    print(f"{len(timing)} shots, {sum(t['dur'] for t in timing):.1f}s, {sum(len(t['words']) for t in timing)} words")

asyncio.run(main())
