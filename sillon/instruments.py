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


def _name_midi(path):
    """Note lue dans le nom ('..._C#4OGG' -> 12*4+1), ou None."""
    import re
    m = re.findall(r"(?<![A-Za-z])([A-G])(#?)(-?\d)", pathlib.Path(path).stem.replace("ogg", "").replace("OGG", ""))
    if not m:
        return None
    n, sharp, octave = m[-1]
    return 12 * int(octave) + {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[n] + (1 if sharp else 0)


def _measure(path):
    from .audio import pitch_track
    x = produce.load_sample(path).mean(1)[: SR * 2]
    tr = [m for m, _ in pitch_track(x, SR) if np.isfinite(m)]
    return float(np.median(tr)) if len(tr) >= 3 else None


def files(name):
    import re
    rx = re.compile(INSTRUMENTS[name][0], re.I)
    return sorted(p for p in produce.sample_index() if rx.search(str(p)))


def zones(name):
    """[(hauteur, chemin)] pour un instrument. Les noms de fichiers donnent la note ; l'octave de reference du pack
    est fixee par vote sur toutes les mesures (la mesure seule se trompe dans l'extreme aigu/grave)."""
    roots, changed = _cache(), False
    fs = [str(p) for p in files(name)]
    for key in fs:
        if key not in roots:
            try:
                roots[key] = _measure(key)
            except Exception:
                roots[key] = None
            changed = True
    if changed:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(roots), "utf-8")
    named = [(k, _name_midi(k)) for k in fs]
    votes = [round((roots[k] - n) / 12) * 12 for k, n in named if n is not None and roots[k] is not None]
    offset = max(set(votes), key=votes.count) if votes else 12
    out = []
    for k, n in named:
        if n is not None:
            out.append((float(n + offset), k))
        elif roots[k] is not None:
            out.append((roots[k], k))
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
