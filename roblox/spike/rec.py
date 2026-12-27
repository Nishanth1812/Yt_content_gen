"""Record the story from the Studio window in the background.
usage: rec.py <spike dir> <out.mp4> <ffmpeg.exe> [timeout_s]   (rec.py --selftest)
The client slows the story and stamps a 12-bit frame number beside the 9:16 window."""
import json, subprocess, sys, time
import numpy as np
from wincap import Grabber

def find_window(rgb):
    """Bounding box of the magenta calibration card, or None."""
    m = (rgb[..., 0] > 200) & (rgb[..., 1] < 60) & (rgb[..., 2] > 200)
    rows, cols = np.where(m.sum(1) > 200)[0], np.where(m.sum(0) > 300)[0]
    if not len(rows) or not len(cols):
        return None
    return cols[0], rows[0], cols[-1] - cols[0] + 1, rows[-1] - rows[0] + 1

def frame_number(rgb, box):
    """Frame counter left of the window (client.luau layout()), or None if not all 12 blocks show."""
    x0, y0, ww, wh = box
    y, half, n = int(y0 + wh - ww * 0.035 + ww * 0.0125), ww * 0.0125, 0
    for i in range(1, 13):
        x = int(x0 - i * ww * 0.035 + half)
        r, g, b = rgb[y - 2:y + 3, x - 2:x + 3].reshape(-1, 3).mean(0)
        if max(r, g, b) - min(r, g, b) > 25 or r < 30 or 100 < r < 200:
            return None
        n |= (r >= 200) << (i - 1)
    return n

def selftest():
    img = np.zeros((1300, 1600, 3), np.uint8)
    x0, y0, ww, wh = 448, 20, 704, 1250
    img[y0:y0 + wh, x0:x0 + ww] = (255, 0, 255)
    assert find_window(img) == (x0, y0, ww, wh)
    assert find_window(np.zeros_like(img)) is None
    for want in (0, 1, 1698, 4095):
        for i in range(1, 13):
            x, y = int(x0 - i * ww * 0.035), int(y0 + wh - ww * 0.035)
            img[y:y + 18, x:x + 18] = 255 if want >> (i - 1) & 1 else 60
        assert frame_number(img, (x0, y0, ww, wh)) == want
    assert frame_number(np.zeros_like(img), (x0, y0, ww, wh)) is None
    print("selftest ok")

def main(spike, out, ffmpeg, limit):
    total = int(sum(t["dur"] for t in json.load(open(spike + "/timing.json", encoding="utf-8"))) * 30)
    cap = Grabber()
    def grab():
        cap.frame()
        return np.frombuffer(cap.buf, np.uint8).reshape(cap.ht, cap.w, 4)[..., 2::-1]
    box, frames, end = None, {}, time.time() + limit
    print("waiting for the calibration card", flush=True)
    while time.time() < end:
        rgb = grab()
        if box is None:
            box = find_window(rgb)
            if box:
                print("window", box, flush=True)
            continue
        n = frame_number(rgb, box)
        if n == 4095 and frames:
            break
        if n is not None and n < total and n not in frames:
            x, y, w, h = box
            frames[n] = rgb[y:y + h, x:x + w].tobytes()
    if not frames:
        sys.exit("no frames captured")
    print(f"captured {len(frames)}/{total} frames", flush=True)
    enc = subprocess.Popen(
        [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{box[2]}x{box[3]}",
         "-r", "30", "-i", "-", "-i", spike + "/narration.wav", "-vf", "scale=1080:1920:flags=lanczos,format=yuv420p",
         "-c:v", "libx264", "-crf", "18", "-c:a", "aac", "-b:a", "192k", "-shortest", out], stdin=subprocess.PIPE)
    last = frames[min(frames)]
    for n in range(total):
        last = frames.get(n, last)
        enc.stdin.write(last)
    enc.stdin.close()
    if enc.wait():
        sys.exit("ffmpeg failed")
    print("wrote", out)

if __name__ == "__main__":
    if sys.argv[1] == "--selftest":
        selftest()
    else:
        main(sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]) if len(sys.argv) > 4 else 420)
