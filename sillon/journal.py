"""Historique des modifications : chaque demande = un groupe annulable en un clic."""
import json
import time
import threading


class Journal:
    def __init__(self, path=None, on_change=None):
        self.path = path
        self.on_change = on_change
        self.lock = threading.Lock()
        self.groups = []
        if path and path.exists():
            try:
                self.groups = json.loads(path.read_text("utf-8"))
            except ValueError:
                self.groups = []
        self.current = None

    def begin(self, label):
        with self.lock:
            self.current = {"id": int(time.time() * 1000), "label": label, "time": time.strftime("%H:%M:%S"),
                            "entries": []}
            self.groups.append(self.current)
        return self.current

    def end(self):
        with self.lock:
            if self.current and not self.current["entries"]:
                self.groups.remove(self.current)
            self.current = None
        self.save()

    def record(self, desc, undo, why="", target=None):
        with self.lock:
            if self.current is None:
                self.current = {"id": int(time.time() * 1000), "label": "Action manuelle",
                                "time": time.strftime("%H:%M:%S"), "entries": []}
                self.groups.append(self.current)
            self.current["entries"].append({"desc": desc, "why": why, "undo": [list(c) for c in undo],
                                            "target": target or {}, "time": time.strftime("%H:%M:%S")})
        self.save()

    def last_active(self):
        for g in reversed(self.groups):
            if any(not e.get("undone") for e in g["entries"]):
                return g
        return None

    def find(self, gid):
        return next((g for g in self.groups if g["id"] == gid), None)

    def save(self):
        if self.path:
            self.path.write_text(json.dumps(self.groups[-200:], ensure_ascii=False, indent=1), "utf-8")
        if self.on_change:
            self.on_change()
