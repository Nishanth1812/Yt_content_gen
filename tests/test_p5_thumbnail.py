from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Lock
from unittest.mock import patch

from PIL import Image

from pipeline.clipnova.thumbnail import extract_clip_thumbnail, generate_thumbnail_variants


def test_concurrent_extractions_use_isolated_frames_and_failure_cleans_only_its_frame(tmp_path):
    destination = tmp_path / "cover.jpg"
    barrier = Barrier(2)
    lock = Lock()
    seen_frames = []

    def fake_run(args, **kwargs):
        frame = Path(args[-1])
        with lock:
            attempt = len(seen_frames)
            seen_frames.append(frame)
        frame.write_bytes(b"partial")
        barrier.wait(timeout=5)
        if attempt == 0:
            raise RuntimeError("simulated extraction failure")
        Image.new("RGB", (4, 4), "blue").save(frame)

    def attempt():
        try:
            return extract_clip_thumbnail(Path("input.mp4"), destination)
        except RuntimeError:
            return False

    with patch("pipeline.clipnova.thumbnail.shutil.which", return_value="ffmpeg"), patch(
        "pipeline.clipnova.thumbnail.run_checked", side_effect=fake_run
    ):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: attempt(), range(2)))

    assert len(set(seen_frames)) == 2
    assert sorted(results) == [False, True]
    assert all(not path.exists() for path in seen_frames)
    assert destination.exists()


def test_variants_work_offline_when_ffmpeg_is_unavailable(tmp_path):
    base = tmp_path / "base.jpg"
    Image.new("RGB", (8, 8), "white").save(base)

    with patch("pipeline.clipnova.thumbnail.shutil.which", return_value=None):
        variants = generate_thumbnail_variants(base, tmp_path / "variants", "sample")

    assert [path.name for path in variants] == [
        "sample_thumbnail_red.jpg",
        "sample_thumbnail_orange.jpg",
    ]
    assert all(path.exists() for path in variants)
