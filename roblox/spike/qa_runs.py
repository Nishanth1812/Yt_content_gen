"""Put each exported part in runs/partN with the measured evidence the publish checks read.
usage: qa_runs.py <part 1 Video_N> <part 2 Video_N>   then: python -m pipeline.qa.requalify roblox/spike/runs/partN"""
import json
import shutil
import sys
from pathlib import Path

from pipeline.qa import frame_checks as fc

HERE = Path(__file__).resolve().parent
PART_1_SHOTS = 13  # matches the cut made between voice.py's two marked lines


def main(folders: list[str]) -> None:
    timing = json.loads((HERE / "timing.json").read_text(encoding="utf-8"))
    for number, (folder, shots) in enumerate(zip(folders, (timing[:PART_1_SHOTS], timing[PART_1_SHOTS:])), 1):
        captions, start = [], 0.0
        for shot in shots:
            times = [t for t, _ in shot["words"]] + [shot["speech"]]
            captions += [{"text": w, "start": round(start + t, 3), "end": round(start + times[i + 1], 3)}
                         for i, (t, w) in enumerate(shot["words"])]
            start += shot["dur"]
        first_line = " ".join(w for _, w in shots[0]["words"])
        run = HERE / "runs" / f"part{number}"
        run.mkdir(parents=True, exist_ok=True)
        shutil.copy(Path(folder) / "master.mp4", run / "master.mp4")

        def save(name: str, data: object) -> None:
            (run / name).write_text(json.dumps(data, indent=1), encoding="utf-8")

        save("claims.json", {"claims": [], "fiction": True})
        # where the burned-in captions actually landed, measured on the delivered frames
        size = (1080, 1920)
        times = [(c["start"] + c["end"]) / 2 for c in captions]
        boxes = [e["box"] for e in fc.caption_boxes(run / "master.mp4", times[::3], size) if e["box"]]
        save("qa_context.json", {
            "captions": captions, "script": " ".join(c["text"] for c in captions),
            "on_screen_hook": first_line, "hook_audio_end": shots[0]["speech"],
            "target_duration": round(start, 3), "min_duration": 15, "max_duration": 60,
            "cover_path": str(Path(folder) / "cover.jpg"),
            "caption_style": {"rendered_left_x": min(b[0] for b in boxes), "rendered_right_x": max(b[2] for b in boxes),
                              "rendered_bottom_y": max(b[3] for b in boxes), "safe_max_y": 1250, "safe_right_x": 900},
            "asset_licenses": ["Roblox catalog items and engine, used inside Roblox Studio under the Roblox Terms of Use",
                               "Narration: Microsoft online TTS through edge-tts, as used elsewhere in this project",
                               "Sound effects: synthesized by sfx.py"],
        })
        save("qa_extra.json", {
            "hook_start_s": captions[0]["start"], "anomaly_start_s": 0.0,
            "anomaly_description": "The scoreboard love meter is already high in the first frame",
            "alignment": {"aligned": True, "source": "TTS word boundaries"},
        })
        print(run, f"{start:.2f}s", len(captions), "captions")


if __name__ == "__main__":
    main(sys.argv[1:3])
