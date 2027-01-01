"""Default Roblox classroom scene for a script that has no hand-authored shots."""

from __future__ import annotations

import json
import re


def _rule_rows(hook: str) -> list[str]:
    text = re.sub(r"^In this town,\s*", "", hook, flags=re.I).strip(" .")
    words = text.split()
    if len(words) <= 4:
        return [text.upper() or "THE RULE"]
    mid = max(1, len(words) // 2)
    return [" ".join(words[:mid]).upper(), " ".join(words[mid:]).upper()]


def _cover_words(hook: str) -> tuple[str, str]:
    words = [re.sub(r"[^A-Za-z0-9']", "", word) for word in hook.split()]
    words = [word.upper() for word in words if word and word.lower() not in {"in", "this", "town", "a", "the"}]
    first = words[0] if words else "TOWN"
    second = words[1] if len(words) > 1 else "RULE"
    return first[:10], second[:10]


def render_scene(story: dict) -> str:
    """A complete slug.js: one shot per line, town rule on the hook, loop returns to opening()."""
    lines = story["lines"]
    hook = lines[0][1]
    rows = ", ".join(json.dumps(row) for row in _rule_rows(hook))
    cover_a, cover_b = _cover_words(hook)
    shots = []
    for index, (line_id, _text, _gap, _cues) in enumerate(lines):
        face = "shock" if index == 0 else "smile" if index < len(lines) - 1 else "awkward"
        if line_id == "loop":
            shots.append(
                "shot('loop', (c) => opening(c));"
            )
            continue
        shots.append(
            f"shot('{line_id}', (c) => {{\n"
            f"  townRule(c, {rows});\n"
            f"  put(noah, {{ ...POSES.stand(c.t), x: -2.2, z: 0.4, yaw: 18, face: {json.dumps(face)} }});\n"
            f"  put(zara, {{ ...POSES.stand(c.t, 1), x: 2.2, z: 0.2, yaw: -18, face: c.u > .55 ? 'happy' : 'smile' }});\n"
            f"  put(tyler, {{ ...POSES.stand(c.t, 2), x: 0.1, z: -2.4, yaw: 8, face: 'grin' }});\n"
            f"  return {{ set: room, cam: glide(cam(0, 4.6, 0, 16.5), cam(0.2, 4.8, 0, 15.2), c.u) }};\n"
            f"}});"
        )
    body = "\n".join(shots)
    return f"""// Generated classroom scene for a pipeline script. One shot per narrated line.
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER);
const room = makeSet();
makeRoom(room, {{ w: 24, d: 34, back: -10, wall: '#f6e7cb' }});
chalkboard(room, 0, 8.2, -9.8, 10, 4.2, (g, w, h) => chalk(g, 'CLASS 7B', w / 2, h * .34, h * .22, '#ffffff', 4));
for (const x of [-7, 7]) {{ PROPS.desk(room, x, -5); PROPS.chair(room, x, -6.9); }}
PROPS.window(room, 6, 6.6, -9.9);

const opening = (c) => {{
  townRule(c, {rows});
  put(noah, {{ ...POSES.stand(c.t), x: -2.2, z: 0.4, yaw: 18, face: 'shock' }});
  put(zara, {{ ...POSES.stand(c.t, 1), x: 2.2, z: 0.2, yaw: -18, face: 'smile' }});
  put(tyler, {{ ...POSES.stand(c.t, 2), x: 0.1, z: -2.4, yaw: 8, face: 'grin' }});
  return {{ set: room, cam: cam(0, 4.6, 0, 16.5) }};
}};

const coverSet = burst('#ffe27a', '#e8481c');
const COVER = {{ at: 1.0, lines: [[{json.dumps(cover_a)}, 210, '#ffffff', 345, -3], [{json.dumps(cover_b)}, 210, '#ffe03d', 555, -3]], scene: (c) => {{
  put(noah, {{ ...POSES.stand(0), x: -2.0, z: 0.6, yaw: 16, face: 'shock' }});
  put(zara, {{ ...POSES.stand(0, 1), x: 2.0, z: 0.4, yaw: -16, face: 'happy' }});
  return {{ set: coverSet, cam: cam(0, 3.4, 0, 15.5) }};
}} }};

{body}
"""
