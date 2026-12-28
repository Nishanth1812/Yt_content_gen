"""Render the brand pictures from the same characters the stories use.

    python build.py            # everything in docs/brand
    python build.py avatar     # only these pictures, into roblox/videos/out/brand/shots
"""
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTFont
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "videos"))
import make as videos  # noqa: E402  (adds the character kit to sys.path)

WORK = Path(os.environ.get("BRAND_WORK", HERE.parent / "videos/out/brand"))
WIDE = {"readme": ("2560x880", "cy=6.3&width=42"), "youtube": ("2560x1440", "cy=6.35&width=84"), "social": ("1280x640", "cy=5.9&width=41")}
PANELS = {"write": "880x556", "voice": "670x556", "build": "620x570", "check": "460x570", "post": "460x570"}
LOOP, FRAMES = 2.9, 44  # must match LOOP in scene.js
CAST = ["noah", "zara", "tyler", "bear", "hamster"]


def untangle(c):
    """The font draws some corners as small loops; cut each loop at the point where its edges cross"""
    i = 0
    while i < len(c):
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = (c[(i + k) % len(c)] for k in range(4))
        det = (bx - ax) * (dy - cy) - (by - ay) * (dx - cx)
        if det:
            s = ((cx - ax) * (dy - cy) - (cy - ay) * (dx - cx)) / det
            u = ((cx - ax) * (by - ay) - (cy - ay) * (bx - ax)) / det
            if 0 < s < 1 and 0 < u < 1:
                drop = {(i + 1) % len(c), (i + 2) % len(c)}
                c = [(ax + s * (bx - ax), ay + s * (by - ay)) if k == (i + 1) % len(c) else q for k, q in enumerate(c) if k not in drop or k == (i + 1) % len(c)]
                i = -1
        i += 1
    return c


def glyphs(word="SIDEPLOT", gap=60):
    """Letter outlines as polygons: [[outer, hole, ...], ...] per letter"""
    font = TTFont(str(ROOT / "assets/fonts/Montserrat-ExtraBold.ttf"))
    names, glyph_set, x, out = font.getBestCmap(), font.getGlyphSet(), 0, []
    for ch in word:
        pen = DecomposingRecordingPen(glyph_set)
        glyph_set[names[ord(ch)]].draw(pen)
        contours, cur = [], []
        for op, pts in pen.value:
            if op == "moveTo":
                cur = [pts[0]]
            elif op == "lineTo":
                cur.append(pts[0])
            elif op == "qCurveTo":
                offs, end = list(pts[:-1]), pts[-1]
                for i, c in enumerate(offs):
                    a = cur[-1]
                    b = end if i == len(offs) - 1 else ((c[0] + offs[i + 1][0]) / 2, (c[1] + offs[i + 1][1]) / 2)
                    cur += [tuple((1 - s) ** 2 * a[k] + 2 * s * (1 - s) * c[k] + s * s * b[k] for k in (0, 1)) for s in (0.2, 0.4, 0.6, 0.8, 1)]
            elif op == "curveTo":
                a, (c1, c2, b) = cur[-1], pts
                cur += [tuple((1 - s) ** 3 * a[k] + 3 * s * (1 - s) ** 2 * c1[k] + 3 * s * s * (1 - s) * c2[k] + s ** 3 * b[k] for k in (0, 1)) for s in (0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1)]
            elif op == "closePath":
                contours.append(untangle(cur[:-1] if cur[0] == cur[-1] else cur))
        area = lambda c: sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(c, c[1:] + c[:1]))
        contours.sort(key=lambda c: -abs(area(c)))
        solid = [c for c in contours if area(c) * area(contours[0]) > 0]  # the bar of the E is its own overlapping outline
        holes = [c for c in contours if c not in solid]
        left = min(p[0] for p in contours[0])
        w = max(p[0] for c in contours for p in c) - left
        shift = lambda c: [[round(px - left, 1), round(py, 1)] for px, py in c]
        out.append({"ch": ch, "x": x, "w": w, "shapes": [[shift(c), *(shift(h) for h in holes if i == 0)] for i, c in enumerate(solid)]})
        x += w + gap
    return {"cap": font["OS/2"].sCapHeight, "width": x - gap, "letters": out}


def prepare():
    import anim
    kit = (videos.SKILL / "template.html").read_text(encoding="utf-8")
    cut = kit.index("// #  SCENE")
    head = kit[: kit.rfind("\n// ####", 0, cut) + 1]
    head = head.replace("const W = 1080, H = 1920", "const W = innerWidth, H = innerHeight").replace("width:1080px;height:1920px", "width:100vw;height:100vh")
    page = (head + (HERE.parent / "videos/engine.js").read_text(encoding="utf-8")
            + f"\nconst GLYPHS = {json.dumps(glyphs())};\n" + (HERE / "scene.js").read_text(encoding="utf-8") + "\n</script>\n</div>\n</body></html>\n")
    WORK.mkdir(parents=True, exist_ok=True)
    template = WORK / "template.html"
    template.write_text(page, encoding="utf-8")
    anim.prepare(template, {"lines": []}, 3, WORK / "page", three=True)


def shoot(name, size, query, times="0", pages="1", folder="page", png=False):
    out = WORK / "frames" / name
    env = {**os.environ, "SIZE": size, "QUERY": query, "PNG": "1" if png else ""}
    shutil.rmtree(out, ignore_errors=True)
    subprocess.run(["node", str(HERE.parent / "videos/render.cjs"), str(WORK / folder), str(out), pages, times], check=True, env=env)
    return out


def shots(only=()):
    prepare()
    jobs = {n: (s, f"shot=banner&{q}") for n, (s, q) in WIDE.items()}
    jobs["avatar"] = ("800x800", "shot=avatar")
    jobs |= {n: (s, f"shot={n}") for n, s in PANELS.items()} | {n: ("720x800", f"shot={n}") for n in CAST}
    jobs["loop"] = ("1280x440", f"shot=banner&{WIDE['readme'][1]}", ",".join(f"{i * LOOP / FRAMES:.4f}" for i in range(FRAMES)), "3")
    (WORK / "shots").mkdir(exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        for name in pool.map(lambda n: shoot(n, *jobs[n]).name, only or sorted(jobs, key=lambda n: n != "loop")):
            shutil.copy(WORK / "frames" / name / "f00000.jpg", WORK / "shots" / f"{name}.jpg")


def art(name, size):
    return shoot(name, size, f"art={name.split('-')[0]}", folder="art", png=True) / "f00000.png"


def publish():
    """Put the pictures together and save them in docs/brand"""
    out, src = ROOT / "docs/brand", WORK / "shots"
    page = WORK / "art"
    page.mkdir(exist_ok=True)
    for f in (HERE / "art.html", ROOT / "assets/fonts/Montserrat-ExtraBold.ttf", *(src / f"{n}.jpg" for n in PANELS)):
        shutil.copy(f, page / ("index.html" if f.name == "art.html" else f.name))
    shutil.copy(src / "avatar.jpg", page / "face.jpg")
    for folder in ("cast", "channel"):
        (out / folder).mkdir(exist_ok=True)
    save = lambda path, to, size=None, **kw: (Image.open(path).convert(kw.pop("mode", "RGB")).resize(size or Image.open(path).size, Image.LANCZOS)).save(out / to, **kw)
    save(art("comic", "1600x1220"), "how-its-made.jpg", quality=88)
    save(art("youtube", "520x112"), "watch-on-youtube.png", mode="RGBA", optimize=True)
    save(art("instagram", "560x112"), "follow-on-instagram.png", mode="RGBA", optimize=True)
    save(art("face", "300x300"), "channel/watermark.png", (150, 150), mode="RGBA", optimize=True)
    save(art("face", "300x300"), "favicon.png", (96, 96), mode="RGBA", optimize=True)
    save(src / "avatar.jpg", "channel/avatar.png", optimize=True)
    save(src / "youtube.jpg", "channel/youtube-banner.jpg", quality=92)
    save(src / "social.jpg", "social-preview.png", optimize=True)
    save(src / "readme.jpg", "banner.jpg", (1600, 550), quality=88)
    for n in CAST:
        save(src / f"{n}.jpg", f"cast/{n}.jpg", (360, 400), quality=86)
    first, *rest = [Image.open(f) for f in sorted((WORK / "frames/loop").glob("*.jpg"))]
    first.save(out / "banner.webp", save_all=True, append_images=rest, duration=round(1000 * LOOP / FRAMES), loop=0, quality=62, method=4)


if __name__ == "__main__":
    shots(sys.argv[1:])
    if not sys.argv[1:]:
        publish()
