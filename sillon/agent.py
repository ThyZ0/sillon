"""Conversations : chaque conversation pilote un processus `claude -p` (stream-json) qui utilise
l'abonnement Claude de l'utilisateur, avec les outils Sillon (MCP) + la recherche web."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time

ROOT = pathlib.Path(__file__).parent.parent
PROMPT = ROOT / "sillon" / "prompt.md"


class Conversation:
    def __init__(self, conv_id, store: pathlib.Path, emit, engine):
        self.id = conv_id
        self.path = store / ("%s.json" % conv_id)
        self.emit, self.engine = emit, engine
        self.proc = None
        self.busy = False
        self.data = {"id": conv_id, "title": "Nouvelle session", "session_id": None, "created": time.strftime("%Y-%m-%d %H:%M"),
                     "messages": []}
        if self.path.exists():
            self.data = json.loads(self.path.read_text("utf-8"))

    def save(self):
        self.path.write_text(json.dumps(self.data, ensure_ascii=False), "utf-8")

    # -------------------------------------------------------------- processus
    def _start(self):
        exe = shutil.which("claude")
        if not exe:
            raise RuntimeError("Claude Code (commande `claude`) introuvable : installe-le et connecte-toi une fois.")
        mcp = self.engine.data / "mcp.json"
        servers = {"sillon": {"command": sys.executable, "args": ["-m", "sillon.mcp_proxy"], "env": {
            "PYTHONPATH": str(ROOT), "SILLON_URL": "http://127.0.0.1:%s" % os.environ.get("SILLON_PORT", "7377")}}}
        allowed = ["mcp__sillon", "WebSearch", "WebFetch"]
        # navigateur (Spectra, s'il est installe) : sert a remplir le formulaire du distributeur pour une sortie
        spectra = pathlib.Path(os.environ.get("USERPROFILE", "")) / ".cargo" / "bin" / "spectra-server.exe"
        if spectra.exists() and not os.environ.get("SILLON_NO_BROWSER"):
            servers["spectra"] = {"command": str(spectra), "args": []}
            allowed.append("mcp__spectra")
        mcp.write_text(json.dumps({"mcpServers": servers}), "utf-8")
        work = self.engine.data / "workspace"
        work.mkdir(exist_ok=True)
        cmd = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages", "--mcp-config", str(mcp), "--strict-mcp-config",
               "--setting-sources", "project", "--append-system-prompt-file", str(PROMPT),
               "--allowedTools", *allowed,
               "--tools", "WebSearch", "WebFetch"]
        if os.environ.get("SILLON_MODEL"):
            cmd += ["--model", os.environ["SILLON_MODEL"]]
        if self.data["session_id"]:
            cmd += ["--resume", self.data["session_id"]]
        env = dict(os.environ, MCP_TOOL_TIMEOUT="1800000", PYTHONPATH=str(ROOT))
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     cwd=str(work), env=env, encoding="utf-8", bufsize=1,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._read_err, args=(self.proc,), daemon=True).start()

    def send(self, text):
        if self.busy:
            raise RuntimeError("une reponse est deja en cours")
        if not self.data["messages"]:
            self.data["title"] = text[:60]
        self.data["messages"].append({"role": "user", "text": text, "time": time.strftime("%H:%M")})
        self.data["messages"].append({"role": "assistant", "blocks": [], "time": time.strftime("%H:%M")})
        self.save()
        self.busy = True
        self.engine.begin_turn(text[:80])
        self._push()
        if not self.proc or self.proc.poll() is not None:
            self._start()
        self.proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
        self.proc.stdin.flush()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        self._finish(error="interrompu")

    # -------------------------------------------------------------- lecture du flux
    def _current(self):
        return self.data["messages"][-1]["blocks"]

    def _read(self, proc):
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            try:
                self._on_event(ev)
            except Exception as e:  # un evenement inattendu ne doit pas couper le flux
                print("sillon agent:", e, file=sys.stderr)
        if self.busy and proc is self.proc:
            self._finish(error="le processus Claude s'est arrete (code %s)" % proc.poll())

    def _read_err(self, proc):
        self.stderr = ""
        for line in proc.stderr:
            self.stderr = (self.stderr + line)[-2000:]

    def _on_event(self, ev):
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            self.data["session_id"] = ev.get("session_id")
            self.save()
        elif t == "stream_event":
            e = ev.get("event", {})
            if e.get("type") == "content_block_delta" and e.get("delta", {}).get("type") == "text_delta":
                self.emit("delta", {"conv": self.id, "text": e["delta"]["text"]})
        elif t == "assistant":
            for blk in ev.get("message", {}).get("content", []):
                if blk.get("type") == "text" and blk.get("text", "").strip():
                    self._current().append({"type": "text", "text": blk["text"]})
                elif blk.get("type") in ("tool_use", "server_tool_use"):
                    name = blk.get("name", "")
                    short = name.replace("mcp__sillon__", "")
                    label = self.engine.tools.get(short, {}).get("label") or {"WebSearch": "Recherche web",
                                                                              "WebFetch": "Lecture de page"}.get(short, short)
                    self._current().append({"type": "tool", "id": blk.get("id"), "name": short, "label": label,
                                            "input": blk.get("input", {}), "result": None})
            self.save()
            self._push()
        elif t == "user":
            content = ev.get("message", {}).get("content", [])
            for blk in content if isinstance(content, list) else []:
                if blk.get("type") == "tool_result":
                    for b in self._current():
                        if b.get("type") == "tool" and b.get("id") == blk.get("tool_use_id"):
                            b["result"] = summarize(blk.get("content"))
                            b["error"] = bool(blk.get("is_error"))
            self.save()
            self._push()
        elif t == "result":
            self._finish(error=ev.get("result") if ev.get("is_error") else None, cost=ev.get("total_cost_usd"))

    def _finish(self, error=None, cost=None):
        if not self.busy:
            return
        self.busy = False
        if error:
            detail = (getattr(self, "stderr", "") or "").strip()[-400:]
            self._current().append({"type": "error", "text": str(error) + ("\n" + detail if detail and "interrompu" not in str(error) else "")})
        self.engine.end_turn()
        self.save()
        self._push()
        self.emit("done", {"conv": self.id, "error": error})

    def _push(self):
        self.emit("conv", dict(self.data, busy=self.busy))


def summarize(content):
    if isinstance(content, list):
        content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    text = str(content or "")
    return text if len(text) < 30000 else text[:30000] + "..."


class Conversations:
    def __init__(self, engine, emit):
        self.engine, self.emit = engine, emit
        self.store = engine.data / "sessions"
        self.items = {}

    def list(self):
        out = []
        for p in sorted(self.store.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
            try:
                d = json.loads(p.read_text("utf-8"))
                out.append({"id": d["id"], "title": d["title"], "created": d["created"]})
            except (ValueError, KeyError):
                pass
        return out

    def get(self, conv_id=None):
        conv_id = conv_id or time.strftime("%Y%m%d-%H%M%S")
        if conv_id not in self.items:
            self.items[conv_id] = Conversation(conv_id, self.store, self.emit, self.engine)
        return self.items[conv_id]
