"""Protocole SysEx entre Sillon et le script FL (fl_script/device_Sillon.py)."""
import ast
import threading
import time

HEAD = bytes([0xF0, 0x7D, 0x53, 0x4C])
REQ, RESP = 1, 2
CHUNK = 256


class FLError(Exception):
    pass


class NotConnected(FLError):
    pass


def encode(kind, msg_id, text):
    raw = text.encode("ascii")
    chunks = [raw[i:i + CHUNK] for i in range(0, len(raw), CHUNK)] or [b""]
    total = len(chunks)
    return [HEAD + bytes([kind, msg_id // 128, msg_id % 128, i // 128, i % 128, total // 128, total % 128]) + c + b"\xF7"
            for i, c in enumerate(chunks)]


class Bridge:
    """Envoie des lots d'appels a FL et attend la reponse. `send` ecrit un message MIDI brut."""

    def __init__(self, send=None, timeout=4.0):
        self.send = send
        self.timeout = timeout
        self.lock = threading.Lock()
        self.next_id = 1
        self.waiting = {}   # msg_id -> [event, {idx: part}, total]
        self.info = None    # dernier ping reussi
        self.last_ok = 0.0
        self.on_traffic = None  # callback(nb_appels, duree) pour l'interface

    # --- reception -------------------------------------------------------
    def feed(self, msg: bytes):
        if len(msg) < 12 or msg[:4] != HEAD or msg[4] != RESP:
            return
        msg_id = msg[5] * 128 + msg[6]
        idx, total = msg[7] * 128 + msg[8], msg[9] * 128 + msg[10]
        slot = self.waiting.get(msg_id)
        if not slot:
            return
        slot[1][idx] = msg[11:-1].decode("ascii")
        slot[2] = total
        if len(slot[1]) == total:
            slot[0].set()

    # --- envoi -----------------------------------------------------------
    def batch(self, calls, timeout=None):
        """calls = [(module, fonction, [args])]. Renvoie [("ok", valeur) | ("err", message)]."""
        if not self.send:
            raise NotConnected("port MIDI Sillon absent")
        with self.lock:
            msg_id = self.next_id
            self.next_id = self.next_id % 16000 + 1
        slot = [threading.Event(), {}, None]
        self.waiting[msg_id] = slot
        t0 = time.time()
        try:
            for m in encode(REQ, msg_id, ascii({"calls": [list(c) for c in calls]})):
                self.send(m)
            if not slot[0].wait(timeout or self.timeout):
                raise NotConnected("FL Studio ne repond pas (script Sillon Bridge actif ? FL ouvert ?)")
            text = "".join(slot[1][i] for i in range(slot[2]))
        finally:
            self.waiting.pop(msg_id, None)
        try:
            reply = ast.literal_eval(text)
        except ValueError:
            # FL renvoie -inf dB (volume nul) ou nan : repr() donne inf/nan, que literal_eval refuse
            reply = eval(text, {"__builtins__": {}}, {"inf": float("inf"), "nan": float("nan")})
        if "error" in reply:
            raise FLError(reply["error"])
        self.last_ok = time.time()
        if self.on_traffic:
            self.on_traffic(len(calls), time.time() - t0)
        return [tuple(r) for r in reply["results"]]

    def call(self, mod, fn, *args):
        status, value = self.batch([(mod, fn, list(args))])[0]
        if status != "ok":
            raise FLError("%s.%s: %s" % (mod, fn, value))
        return value

    def values(self, calls, default=None):
        """Comme batch, mais remplace les erreurs par `default` (lecture tolerante)."""
        return [v if s == "ok" else default for s, v in self.batch(calls)]

    def ping(self):
        try:
            self.info = self.call("sillon", "ping")
        except (FLError, OSError, ValueError, SyntaxError):
            self.info = None
        return self.info
