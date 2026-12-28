"""Minimal stdio MCP client for Roblox Studio. usage: mcp.py list | mcp.py call <tool> <json-args>"""
import json, sys, subprocess, threading, queue, os, glob, time
exe = sorted(glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Roblox\Versions\*\StudioMCP.exe")))[-1]
p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
q = queue.Queue()
threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
def send(m): p.stdin.write(json.dumps(m) + "\n"); p.stdin.flush()
def rpc(i, method, params, t=20):
    send({"jsonrpc": "2.0", "id": i, "method": method, "params": params}); end = time.time() + t
    while time.time() < end:
        try: m = json.loads(q.get(timeout=1))
        except (queue.Empty, ValueError): continue
        if m.get("id") == i: return m
    return {"error": "timeout"}
rpc(1, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "local", "version": "1"}})
send({"jsonrpc": "2.0", "method": "notifications/initialized"}); time.sleep(3)
if sys.argv[1] == "list":
    r = rpc(2, "tools/list", {})
    for t in r.get("result", {}).get("tools", []): print(t["name"], list(t.get("inputSchema", {}).get("properties", {})))
    if "error" in r: print(r)
    print(json.dumps(rpc(3, "tools/call", {"name": "list_roblox_studios", "arguments": {}}))[:600])
else:
    print(json.dumps(rpc(2, "tools/call", {"name": sys.argv[2], "arguments": json.loads(open(sys.argv[3][1:], encoding="utf-8").read() if sys.argv[3].startswith("@") else sys.argv[3])}, 120))[:4000])
p.kill()
