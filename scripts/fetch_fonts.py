"""Fetch the typefaces the design system specifies into assets/fonts/.

Montserrat (ExtraBold/Bold/Regular) and Anton are the faces the caption and
hook-card styles are designed around. libass can only see fonts that live in a
directory it is told about, so the renderer passes `fontsdir=assets/fonts`.

Montserrat ships as a variable font, so the static weights are cut from it with
fontTools' instancer. That matters: libass cannot pick a variable-font axis, so
an untreated `Montserrat[wght].ttf` would render as Regular, not ExtraBold.

Run:  .venv-impl\\Scripts\\python.exe scripts/fetch_fonts.py
"""
from __future__ import annotations

import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FONT_DIR = ROOT / "assets" / "fonts"

GITHUB_RAW = "https://github.com/google/fonts/raw/main"

SOURCES: tuple[tuple[str, str], ...] = (
    ("ofl/montserrat/Montserrat%5Bwght%5D.ttf", "Montserrat-Variable.ttf"),
    ("ofl/anton/Anton-Regular.ttf", "Anton-Regular.ttf"),
)

# (weight axis value, output filename)
INSTANCES: tuple[tuple[int, str, str], ...] = (
    # (weight axis value, output filename, style name)
    (800, "Montserrat-ExtraBold.ttf", "ExtraBold"),
    (700, "Montserrat-Bold.ttf", "Bold"),
    (400, "Montserrat-Regular.ttf", "Regular"),
)


def fetch(url: str, timeout: int = 120) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def is_ttf(data: bytes) -> bool:
    return len(data) > 10_000 and data[:4] in (b"\x00\x01\x00\x00", b"true", b"OTTO", b"ttcf")


def cut_instance(variable: Path, weight: int, target: Path) -> bool:
    """Write a static instance of a variable font at the requested weight."""
    command = [
        sys.executable,
        "-m",
        "fontTools.varLib.instancer",
        str(variable),
        f"wght={weight}",
        "-o",
        str(target),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0 or not target.is_file():
        print(f"  instancer failed for wght={weight}: {result.stderr.strip()[:300]}")
        return False
    return True


def name_instance(path: Path, family: str, style: str) -> None:
    """Give a cut font instance correct name records.

    fontTools' instancer leaves the name table describing the variable font's
    default instance, so the file says "Montserrat Thin" even though it is the
    ExtraBold cut. FreeType reads the legacy family name first and libass
    matches styles by family, so the names have to be right.
    """
    from fontTools.ttLib import TTFont

    font = TTFont(str(path))
    records = {
        1: family,
        2: style,
        3: f"{family}-{style}; outline",
        4: f"{family} {style}",
        6: f"{family}-{style}",
        16: family,
        17: style,
    }
    for name_id, value in records.items():
        font["name"].setName(value, name_id, 3, 1, 0x409)
        font["name"].setName(value, name_id, 1, 0, 0)
    font.save(str(path))


def main() -> int:
    FONT_DIR.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []

    for path, filename in SOURCES:
        target = FONT_DIR / filename
        if target.is_file() and target.stat().st_size > 10_000:
            print(f"  have {filename}")
            continue
        try:
            data = fetch(f"{GITHUB_RAW}/{path}")
            if not is_ttf(data):
                raise RuntimeError(f"payload is not a TrueType file ({len(data)} bytes)")
            target.write_bytes(data)
            print(f"  fetched {filename} ({len(data)} bytes)")
        except Exception as error:
            failures.append(f"{filename}: {error}")
            print(f"  FAILED {filename}: {error}")

    variable = FONT_DIR / "Montserrat-Variable.ttf"
    if variable.is_file():
        for weight, filename, style in INSTANCES:
            target = FONT_DIR / filename
            if target.is_file() and target.stat().st_size > 10_000:
                print(f"  have {filename}")
                continue
            if cut_instance(variable, weight, target):
                try:
                    name_instance(target, "Montserrat", style)
                except Exception as error:
                    print(f"  naming failed for {filename}: {error}")
                print(f"  cut {filename} (wght={weight}, {target.stat().st_size} bytes)")

    print(f"\nfonts in {FONT_DIR}:")
    for path in sorted(FONT_DIR.glob("*.ttf")):
        print(f"  {path.name}  {path.stat().st_size} bytes")
    if failures:
        print("\nFAILURES:")
        for failure in failures:
            print(f"  {failure}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
