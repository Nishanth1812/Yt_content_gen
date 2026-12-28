"""Pack server.luau and client.luau into story01.rbxlx (Roblox XML place file).

Run: python build.py   (from anywhere; paths are relative to this file)
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE / "server.luau"
CLIENT = HERE / "client.luau"
OUT = HERE / "story01.rbxlx"


def read_source(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if "]]>" in text:
        sys.exit(f"build failed: {path.name} contains ']]>' which would end the CDATA section")
    return text


def client_source() -> str:
    """client.luau with the narration timings from voice.py filled in."""
    return read_source(CLIENT).replace("__TIMING__", (HERE / "timing.json").read_text(encoding="utf-8"))


class Refs:
    def __init__(self):
        self.n = 0

    def next(self) -> str:
        self.n += 1
        return f"RBX{self.n:04d}"


def script_item(refs: Refs, cls: str, name: str, source: str) -> str:
    return (
        f'<Item class="{cls}" referent="{refs.next()}"><Properties>'
        f'<string name="Name">{name}</string>'
        f'<ProtectedString name="Source"><![CDATA[{source}]]></ProtectedString>'
        f'</Properties></Item>'
    )


def service(refs: Refs, cls: str, name: str, children: str = "", props: str = "") -> str:
    return (
        f'<Item class="{cls}" referent="{refs.next()}"><Properties>'
        f'<string name="Name">{name}</string>{props}</Properties>{children}</Item>'
    )


def build() -> str:
    server_src = read_source(SERVER)
    client_src = client_source()
    refs = Refs()

    lighting_props = (
        '<token name="Technology">3</token>'  # ShadowMap
        '<float name="Brightness">2</float>'
        '<float name="ClockTime">14.5</float>'
        '<float name="GeographicLatitude">41.7</float>'
        '<bool name="GlobalShadows">true</bool>'
        '<Color3 name="Ambient"><R>0.62</R><G>0.6</G><B>0.6</B></Color3>'
        '<Color3 name="OutdoorAmbient"><R>0.55</R><G>0.5</G><B>0.46</B></Color3>'
    )

    workspace = service(refs, "Workspace", "Workspace", props='<bool name="StreamingEnabled">false</bool>')
    players = service(refs, "Players", "Players", props='<bool name="CharacterAutoLoads">false</bool>')
    lighting = service(refs, "Lighting", "Lighting", props=lighting_props)
    sss = service(
        refs, "ServerScriptService", "ServerScriptService",
        children=script_item(refs, "Script", "StoryServer", server_src),
    )
    starter = service(
        refs, "StarterPlayer", "StarterPlayer",
        children=service(
            refs, "StarterPlayerScripts", "StarterPlayerScripts",
            children=script_item(refs, "LocalScript", "StoryClient", client_src),
        ),
    )

    return (
        '<roblox xmlns:xmime="http://www.w3.org/2005/05/xmlmime" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:noNamespaceSchemaLocation="http://www.roblox.com/roblox.xsd" version="4">'
        '<Meta name="ExplicitAutoJoints">true</Meta>'
        + workspace + players + lighting + sss + starter +
        '</roblox>'
    )


def verify(xml_text: str) -> None:
    root = ET.fromstring(xml_text.encode("utf-8"))
    assert root.tag == "roblox", root.tag
    classes = [item.get("class") for item in root.iter("Item")]
    for needed in ("Workspace", "Lighting", "ServerScriptService", "StarterPlayer", "StarterPlayerScripts", "Script", "LocalScript"):
        assert needed in classes, f"missing {needed}"
    sources = {}
    for item in root.iter("Item"):
        if item.get("class") in ("Script", "LocalScript"):
            name = item.find("Properties/string[@name='Name']").text
            sources[name] = item.find("Properties/ProtectedString[@name='Source']").text
    assert sources["StoryServer"] == SERVER.read_text(encoding="utf-8"), "server source changed in packing"
    assert sources["StoryClient"] == client_source(), "client source changed in packing"


if __name__ == "__main__":
    xml_text = build()
    verify(xml_text)
    OUT.write_text(xml_text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
