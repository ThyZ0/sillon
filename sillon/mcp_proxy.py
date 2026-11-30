"""Serveur MCP (stdio) : relaie les outils de l'application Sillon (qui tient la connexion FL).

Utilisable par l'app elle-meme ou directement depuis Claude Code :
    claude mcp add sillon -- python -m sillon.mcp_proxy
"""
import json
import os
import sys
import urllib.request

URL = os.environ.get("SILLON_URL", "http://127.0.0.1:7377")


def http(path, body=None):
    req = urllib.request.Request(URL + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=None) as r:
        return json.loads(r.read())


def reply(msg_id, result=None, error=None):
    out = {"jsonrpc": "2.0", "id": msg_id}
    out.update({"error": error} if error else {"result": result})
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return  # notification
    if method == "initialize":
        reply(mid, {"protocolVersion": msg["params"].get("protocolVersion", "2025-06-18"),
                    "capabilities": {"tools": {}}, "serverInfo": {"name": "sillon", "version": "0.1"}})
    elif method == "tools/list":
        try:
            tools = http("/api/tools")
        except OSError:
            tools = [{"name": "fl_status", "description": "Etat de Sillon/FL Studio.",
                      "inputSchema": {"type": "object", "properties": {}}}]
        reply(mid, {"tools": tools})
    elif method == "tools/call":
        p = msg["params"]
        try:
            res = http("/api/call", {"name": p["name"], "args": p.get("arguments") or {}})
            bad = isinstance(res, dict) and "error" in res
        except OSError as e:
            res, bad = {"error": "Application Sillon injoignable (%s). Lance Sillon.bat." % e}, True
        reply(mid, {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, default=str)}],
                    "isError": bad})
    elif method == "ping":
        reply(mid, {})
    else:
        reply(mid, error={"code": -32601, "message": "methode inconnue: %s" % method})


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if line:
            try:
                handle(json.loads(line))
            except Exception as e:  # ne jamais tuer le serveur sur un message
                sys.stderr.write("sillon mcp: %s\n" % e)


if __name__ == "__main__":
    main()
