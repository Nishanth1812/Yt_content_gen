"""Write the two scripts into the open place. usage: push.py <spike dir> <time_scale> <studio_id>  -> push.json for: mcp.py call execute_luau @push.json"""
import json, sys
spike, scale = sys.argv[1], sys.argv[2]
sys.path.insert(0, spike)
from build import client_source, read_source, SERVER
client = client_source().replace("= 1 --[[TIME_SCALE]]", f"= {scale} --[[TIME_SCALE]]")
assert f"= {scale} --[[TIME_SCALE]]" in client
code = []
for path, src in (("game.ServerScriptService.StoryServer", read_source(SERVER)),
                  ("game.StarterPlayer.StarterPlayerScripts.StoryClient", client)):
    assert "]=====]" not in src
    code.append(f"{path}.Source = [=====[\n{src}]=====]")
code.append('print(#game.ServerScriptService.StoryServer.Source, #game.StarterPlayer.StarterPlayerScripts.StoryClient.Source, workspace.StreamingEnabled, game.Players.CharacterAutoLoads)')
sid = sys.argv[3]  # from: mcp.py call list_roblox_studios {}
json.dump({"code": "\n".join(code), "datamodel_type": "Edit", "studio_id": sid}, open("push.json", "w", encoding="utf-8"))
