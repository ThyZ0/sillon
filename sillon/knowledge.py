"""Memoire musicale persistante + inventaire des plugins installes."""
import json
import os
import pathlib
import re
import threading

FL_DIR = pathlib.Path(r"C:\Program Files\Image-Line")
VST_DIRS = [pathlib.Path(p) for p in (r"C:\Program Files\Common Files\VST3", r"C:\Program Files\VSTPlugins",
                                      r"C:\Program Files\Steinberg\VstPlugins", r"C:\Program Files\Common Files\VST2",
                                      r"C:\Program Files\Common Files\CLAP")]


class Memory:
    """global = preferences generales ; projects[titre] = contexte d'un morceau ; chains = chaines sauvegardees."""

    def __init__(self, path: pathlib.Path):
        self.path = path
        self.lock = threading.Lock()
        self.data = {"global": {}, "projects": {}, "chains": {}, "research": {}}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text("utf-8")))
            except ValueError:
                pass

    def get(self, project=None):
        out = {"global": self.data["global"], "chains": sorted(self.data["chains"]),
               "research": sorted(self.data["research"])}
        if project:
            out["project"] = self.data["projects"].get(project, {})
        return out

    def set(self, scope, key, value, project=None):
        if scope not in ("global", "project", "chains", "research"):
            raise ValueError("scope = global | project | chains | research")
        with self.lock:
            if scope == "project":
                if not project:
                    raise ValueError("projet inconnu : FL n'est pas connecte")
                box = self.data["projects"].setdefault(project, {})
            else:
                box = self.data[scope]
            if value in (None, ""):
                box.pop(key, None)
            else:
                box[key] = value
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), "utf-8")
        return {"saved": key, "scope": scope}

    def chain(self, name):
        return self.data["chains"].get(name) or self.data["research"].get(name)


def project_key(title):
    """'Mon son.flp - FL Studio 21' -> 'Mon son'"""
    t = re.sub(r"\s*-\s*FL Studio.*$", "", title or "").strip()
    return re.sub(r"\.flp$", "", t, flags=re.I).strip() or None


def plugin_inventory():
    fl = sorted(FL_DIR.glob("FL Studio*"))
    root = fl[-1] / "Plugins" / "Fruity" if fl else None
    stock_fx = sorted(p.name for p in (root / "Effects").iterdir() if p.is_dir()) if root and (root / "Effects").exists() else []
    stock_gen = sorted(p.name for p in (root / "Generators").iterdir() if p.is_dir()) if root and (root / "Generators").exists() else []
    third = []
    for d in VST_DIRS:
        if d.exists():
            for p in d.rglob("*"):
                if p.suffix.lower() in (".vst3", ".dll", ".clap") and not any(s.suffix.lower() == ".vst3" for s in p.parents):
                    third.append({"name": p.stem, "format": p.suffix.lower().lstrip("."), "path": str(p)})
    db = pathlib.Path(os.environ.get("USERPROFILE", "")) / "Documents" / "Image-Line" / "FL Studio" / "Presets" / "Plugin database" / "Installed"
    fav = sorted(p.stem for p in db.rglob("*.nfo")) if db.exists() else []
    return {"fl_stock_effects": stock_fx, "fl_stock_generators": stock_gen, "third_party": third,
            "fl_plugin_database": fav,
            "note": "Les dossiers d'origine FL sont listes meme si ton edition ne debloque pas tous les plugins : "
                    "un plugin non debloque s'ouvre en mode demo. Verifie avec l'utilisateur en cas de doute."}
