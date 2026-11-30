"""Instruments echantillonnes tires des packs d'origine de FL (piano 88 notes, cloches, glockenspiel, choeurs,
cuivres, guitare jazz, basses, nappes). Bien plus realistes que les synthes : utilises en priorite pour la preecoute.

La hauteur de chaque echantillon est MESUREE (les noms de fichiers FL ont parfois une octave d'ecart) et mise en cache.
"""
import json
import os
import pathlib

import numpy as np

from . import produce

SR = produce.SR
CACHE = pathlib.Path(os.environ.get("APPDATA", ".")) / "Sillon" / "sample_roots.json"

# nom du son -> (motif de chemin dans les packs, sustain : tenir la note jusqu'a sa fin, gain)
INSTRUMENTS = {  # gains calibres sur ~0.07 RMS par note (mesure)
    "bell":      (r"Collider Tuned Warp Glock", False, 1.0),      # 4 echantillons : naturel sur toute la tessiture
    "musicbox":  (r"Collider Tuned Warp Glock", False, 1.0),
    "glock":     (r"Collider Tuned Warp Glock", False, 1.0),
    "glassbell": (r"FPC Glass Bell", False, 2.2),
    "analogbell": (r"Attack AnalogBell", False, 1.2),
    "piano": (r"Legacy[\\/]Instruments[\\/]Piano[\\/]Piano 1[\\/]", True, 0.45),
    "choir": (r"Orchestral[\\/]Choir Ahh[\\/]", True, 0.32),
    "choir_ooh": (r"Orchestral[\\/]Choir Ooh[\\/]", True, 0.32),
    "brass": (r"Orchestral[\\/]Brass Section[\\/]", True, 0.3),
    "jazzguitar": (r"Guitar[\\/]Jazz[\\/]", False, 0.5),
    "realbass": (r"FLStudio Bass 01[\\/]", True, 0.3),
    "pad_fantasy": (r"PAD_Fantasy_C3", True, 0.4),
}

_roots = None
_loaded = {}


def _cache():
    global _roots
    if _roots is None:
        try:
            _roots = json.loads(CACHE.read_text("utf-8"))
        except (OSError, ValueError):
            _roots = {}
    return _roots


def _name_pc(path):
    """Classe de hauteur lue dans le nom ('..._C#4OGG' -> 1), ou None."""
    import re
    m = re.findall(r"(?<![A-Za-z])([A-G])(#?)(-?\d)", pathlib.Path(path).stem.replace("ogg", "").replace("OGG", ""))
    if not m:
        return None
    n, sharp, _ = m[-1]
    return ({"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[n] + (1 if sharp else 0)) % 12


def _measure_root(path):
    from .audio import pitch_track
    x = produce.load_sample(path).mean(1)[: SR * 2]
    tr = [m for m, _ in pitch_track(x, SR) if np.isfinite(m)]
    if len(tr) < 3:
        return None
    measured = float(np.median(tr))
    pc = _name_pc(path)
    if pc is None:
        return measured
    # la note du nom fait foi pour la classe de hauteur, la mesure donne l'octave (les packs FL different)
    cands = [12 * o + pc for o in range(0, 11)]
    best = min(cands, key=lambda c: abs(c - measured))
    return float(best) if abs(best - measured) < 2.5 else measured


def files(name):
    import re
    rx = re.compile(INSTRUMENTS[name][0], re.I)
    return sorted(p for p in produce.sample_index() if rx.search(str(p)))


def zones(name):
    """[(hauteur mesuree, chemin)] pour un instrument."""
    roots, changed = _cache(), False
    out = []
    for p in files(name):
        key = str(p)
        if key not in roots:
            try:
                roots[key] = _measure_root(key)
            except Exception:
                roots[key] = None
            changed = True
        if roots[key] is not None:
            out.append((roots[key], key))
    if changed:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(roots), "utf-8")
    return sorted(out)


def available(name):
    return name in INSTRUMENTS and bool(zones(name))


def _load(path):
    if path not in _loaded:
        x = produce.load_sample(path)
        _loaded[path] = x / (np.abs(x).max() + 1e-9)
    return _loaded[path]


def render(name, pitch, dur, vel):
    """Note jouee par l'echantillon le plus proche, transpose (re-echantillonnage, ecart faible donc naturel)."""
    pattern, sustain, gain = INSTRUMENTS[name]
    zs = zones(name)
    root, path = min(zs, key=lambda z: abs(z[0] - pitch))
    smp = _load(path)
    ratio = 2 ** ((pitch - root) / 12)
    max_len = int(len(smp) / ratio)
    n = min(max_len, int((dur + (0.35 if sustain else 2.5)) * SR))
    if n <= 8:
        return np.zeros((8, 2))
    idx = np.arange(n) * ratio
    y = np.stack([np.interp(idx, np.arange(len(smp)), smp[:, c]) for c in range(2)], 1)
    if sustain:  # relache naturel a la fin de la note
        end = int(dur * SR)
        if end < n:
            y[end:] *= np.exp(-np.arange(n - end) / (0.12 * SR))[:, None]
    fade = min(n, int(0.01 * SR))
    y[-fade:] *= np.linspace(1, 0, fade)[:, None]
    return y * (0.35 + 0.65 * vel / 127) * gain
