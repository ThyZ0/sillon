"""Application Sillon : port MIDI + moteur + serveur local (interface + API pour le serveur MCP)."""
import json
import mimetypes
import pathlib
import queue
import shutil
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

from .agent import Conversations
from .bridge import Bridge
from .engine import Engine, FL_USER

ROOT = pathlib.Path(__file__).parent.parent
UI = ROOT / "ui"
PORT = int(__import__("os").environ.get("SILLON_PORT", "7377"))
PORT_NAME = "Sillon"


def install_fl_script():
    """Copie le script pont dans le dossier Hardware de FL (FL le liste alors dans Options > MIDI)."""
    dst = FL_USER / "Settings" / "Hardware" / "Sillon"
    dst.mkdir(parents=True, exist_ok=True)
    src = ROOT / "fl_script" / "device_Sillon.py"
    target = dst / "device_Sillon.py"
    if not target.exists() or target.read_bytes() != src.read_bytes():
        shutil.copyfile(src, target)
    return target


class App:
    def __init__(self):
        self.bridge = Bridge()
        self.port_error = None
        try:
            if __import__("os").environ.get("SILLON_NO_MIDI"):
                raise OSError("instance de test : pas de port MIDI")
            # le port MIDI vit dans un processus gardien : redemarrer l'app ne coupe pas FL
            from .portkeeper import KeeperClient
            self.port = KeeperClient(self.bridge.feed)
            self.bridge.send = self.port.send
        except OSError as e:
            self.port, self.port_error = None, str(e)
        self.engine = Engine(self.bridge)
        self.clients = []
        self.engine.listeners.append(self.broadcast)
        self.convs = Conversations(self.engine, self.broadcast)
        self.script_path = install_fl_script()
        self.last_connected = None
        threading.Thread(target=self._heartbeat, daemon=True).start()

    def broadcast(self, kind, data):
        msg = "event: %s\ndata: %s\n\n" % (kind, json.dumps(data, ensure_ascii=False, default=str))
        for q in list(self.clients):
            q.put(msg)

    def _heartbeat(self):
        while True:
            ok = False
            if self.bridge.send and not self.engine.activity:
                old = self.bridge.timeout
                try:
                    self.bridge.timeout = 1.5
                    ok = bool(self.bridge.ping())
                except Exception:  # une erreur de transport ne doit jamais tuer la surveillance
                    self.bridge.info, ok = None, False
                finally:
                    self.bridge.timeout = old
            elif self.engine.activity:
                ok = self.last_connected
            if ok != self.last_connected:
                self.last_connected = ok
                self.broadcast("state", self.state())
            if ok and not self.engine.activity:
                self._watch()
            else:
                time.sleep(3)

    def _watch(self):
        """Vigie : pendant la lecture, surveille la crete du master et previent si ca sature."""
        try:
            playing = self.bridge.call("transport", "isPlaying")
        except Exception:
            playing = False
        if not playing:
            time.sleep(3)
            return
        worst = 0.0
        for _ in range(12):
            if self.engine.activity:
                break
            try:
                worst = max(worst, self.bridge.call("mixer", "getTrackPeaks", 0, 2) or 0.0)
            except Exception:
                break
            time.sleep(0.25)
        now = time.time()
        if worst > 1.0 and now - getattr(self, "_last_tip", 0) > 90:
            self._last_tip = now
            import math
            self.broadcast("suggestion", {
                "text": "Le master sature pendant la lecture (crête %+.1f dBFS)." % (20 * math.log10(worst)),
                "prompt": "Mon master sature pendant la lecture. Trouve quelles pistes en sont responsables et corrige-le proprement."})

    def state(self):
        s = self.engine.state()
        s["connected"] = bool(self.last_connected)
        s["port_error"] = self.port_error
        s["script"] = str(self.script_path)
        s["sessions"] = self.convs.list()
        return s


def make_handler(app: App):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def _local_only(self):
            # protection : seules les pages servies par Sillon (ou le proxy MCP sans Origin) peuvent appeler l'API
            origin = self.headers.get("Origin")
            return origin in (None, "http://127.0.0.1:%d" % PORT, "http://localhost:%d" % PORT)

        def do_GET(self):
            url = urlparse(self.path)
            p = url.path
            if p == "/api/events":
                return self._sse()
            if p == "/api/state":
                return self._json(app.state())
            if p == "/api/tools":
                return self._json([{"name": n, "description": t["description"], "inputSchema": t["schema"]}
                                   for n, t in app.engine.tools.items()])
            if p == "/api/conv":
                cid = parse_qs(url.query).get("id", [None])[0]
                c = app.convs.get(cid)
                return self._json(dict(c.data, busy=c.busy))
            if p == "/api/file":  # lecture des preecoutes : uniquement dans Documents\Sillon Prods
                from .produce import OUT
                f = pathlib.Path(parse_qs(url.query).get("p", [""])[0]).resolve()
                if OUT.resolve() not in f.parents or not f.is_file():
                    return self._json({"error": "refuse"}, 403)
                body = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(f.name)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            f = (UI / (p.lstrip("/") or "index.html")).resolve()
            if UI.resolve() not in f.parents or not f.is_file():
                return self._json({"error": "introuvable"}, 404)
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", (mimetypes.guess_type(f.name)[0] or "text/plain") + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self._local_only():
                return self._json({"error": "origine refusee"}, 403)
            p = urlparse(self.path).path
            b = self._body()
            e = app.engine
            try:
                if p == "/api/call":
                    return self._json(e.call(b["name"], b.get("args")))
                if p == "/api/chat":
                    c = app.convs.get(b.get("conv"))
                    c.send(b["text"])
                    return self._json({"conv": c.id})
                if p == "/api/stop":
                    app.convs.get(b["conv"]).stop()
                    return self._json({"ok": True})
                if p == "/api/mode":
                    e.set_mode(b["mode"])
                elif p == "/api/approve":
                    e.decide(b["id"], b["decision"], b.get("note", ""), b.get("all", False))
                elif p == "/api/ask":
                    item = e.asks.get(b["id"])
                    if item:
                        item["decision"] = b["decision"]
                        item["event"].set()
                elif p == "/api/undo":
                    res = e.undo(b.get("group"))
                    app.broadcast("state", app.state())
                    return self._json(res)
                elif p == "/api/open":  # ouvrir le dossier d'une prod dans l'Explorateur
                    import os
                    from .produce import OUT
                    f = pathlib.Path(b["path"]).resolve()
                    if OUT.resolve() != f and OUT.resolve() not in f.parents:
                        return self._json({"error": "refuse"}, 403)
                    os.startfile(str(f))
                elif p == "/api/reveal":  # Explorateur avec le fichier selectionne (pour le glisser dans FL)
                    import subprocess
                    from .produce import OUT
                    f = pathlib.Path(b["path"]).resolve()
                    if OUT.resolve() not in f.parents or not f.is_file():
                        return self._json({"error": "refuse"}, 403)
                    subprocess.Popen(["explorer", "/select,", str(f)])
                elif p == "/api/tool":  # boutons de l'interface (ex: rafraichir le projet)
                    return self._json(e.call(b["name"], b.get("args")))
                else:
                    return self._json({"error": "inconnu"}, 404)
                app.broadcast("state", app.state())
                return self._json({"ok": True})
            except Exception as ex:
                return self._json({"error": "%s: %s" % (type(ex).__name__, ex)}, 400)

        def _sse(self):
            q = queue.Queue()
            app.clients.append(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                q.put("event: state\ndata: %s\n\n" % json.dumps(app.state(), ensure_ascii=False, default=str))
                while True:
                    try:
                        msg = q.get(timeout=15)
                    except queue.Empty:
                        msg = ": ping\n\n"
                    self.wfile.write(msg.encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                app.clients.remove(q)

    return H


def serve():
    app = App()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(app))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return app, srv
