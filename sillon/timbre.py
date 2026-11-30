"""Reconnaissance de timbre : choisir les sons qui RESSEMBLENT a ceux de l'original.

- Instruments : on rejoue les notes relevees avec chaque son disponible et on compare a la piste separee de
  l'original (couleur du spectre, brillance, attaque, tenue, part de bruit). Le plus proche gagne.
- Batterie : on extrait les vrais coups (kick/snare/hats) de la piste batterie, on les moyenne, et on cherche
  les samples FL les plus proches (empreintes mises en cache).
"""
import json
import os
import pathlib

import numpy as np
from scipy import signal

from . import produce

SR = produce.SR
CACHE = pathlib.Path(os.environ.get("APPDATA", ".")) / "Sillon" / "drum_prints.json"
BANDS = [(30, 80), (80, 160), (160, 320), (320, 640), (640, 1280), (1280, 2560), (2560, 5120), (5120, 10240), (10240, 18000)]
MELODIC = ["piano", "epiano", "bell", "glassbell", "analogbell", "musicbox", "pluck", "guitar", "jazzguitar", "flute",
           "lead", "choir", "choir_ooh", "brass", "strings", "pad", "pad_fantasy"]
CHORD_SOUNDS = ["piano", "epiano", "pad", "strings", "choir", "choir_ooh", "pad_fantasy", "brass", "guitar", "jazzguitar"]
BASS_SOUNDS = ["808", "sub", "realbass"]


def features(x):
    """Empreinte de timbre : couleur (9 bandes), brillance, platitude (bruit), attaque, tenue."""
    m = x.mean(1) if x.ndim > 1 else x
    if np.sqrt(np.mean(m ** 2)) < 1e-5:
        return None
    f, p = signal.welch(m, SR, nperseg=min(4096, len(m)))
    tot = p.sum() + 1e-20
    bands = [10 * np.log10(p[(f >= lo) & (f < hi)].sum() / tot + 1e-12) for lo, hi in BANDS]
    centroid = float((f * p).sum() / tot)
    flat = float(np.exp(np.mean(np.log(p + 1e-20))) / (np.mean(p) + 1e-20))
    env = np.sqrt(signal.lfilter([0.01], [1, -0.99], m ** 2) + 1e-12)
    pk = int(np.argmax(env))
    att = pk / SR
    tail = env[pk: pk + int(0.4 * SR)]
    decay = float(20 * np.log10(tail[-1] / (tail[0] + 1e-12) + 1e-12)) if len(tail) > 10 else 0.0
    return {"bands": bands, "centroid": np.log2(centroid + 1), "flat": flat, "attack": att, "decay": decay}


def distance(a, b):
    if a is None or b is None:
        return 1e9
    d = np.mean(np.abs(np.array(a["bands"]) - np.array(b["bands"])))       # couleur, dB
    d += 3.0 * abs(a["centroid"] - b["centroid"])                         # brillance (octaves)
    d += 20.0 * abs(a["flat"] - b["flat"])                                # bruit / ton
    d += 0.05 * abs(a["decay"] - b["decay"])                              # tenue
    return float(d)


def render_notes(sound, notes, bpm, seconds=12.0):
    spb = 60 / bpm
    n = int(seconds * SR)
    buf = np.zeros((n, 2))
    from . import instruments
    sampled = instruments.available(sound)
    for nt in notes:  # les notes ne sont pas forcement triees : on saute celles hors fenetre
        i = int(nt["start"] * spb * SR)
        if i >= n:
            continue
        y = instruments.render(sound, nt["pitch"], nt["length"] * spb, nt.get("velocity", 100)) if sampled else \
            produce.synth(sound, nt["pitch"], nt["length"] * spb, nt.get("velocity", 100))
        seg = y[: n - i]
        buf[i:i + len(seg)] += seg
    return buf


def best_sound(candidates, notes, bpm, original, t0, seconds=12.0):
    """Rejoue `notes` avec chaque son et garde le plus proche de `original` (piste separee a partir de t0)."""
    if not notes:
        return None, []
    o = original[int(t0 * SR): int((t0 + seconds) * SR)]
    fo = features(o)
    scores = []
    for c in candidates:
        try:
            fc = features(render_notes(c, notes, bpm, seconds))
            scores.append((distance(fo, fc), c))
        except Exception:
            continue
    scores.sort()
    return (scores[0][1] if scores else None), [(c, round(d, 1)) for d, c in scores[:5]]


# ---------------------------------------------------------------- batterie
def _prints(role):
    try:
        cache = json.loads(CACHE.read_text("utf-8"))
    except (OSError, ValueError):
        cache = {}
    changed = False
    for p in produce.find_samples(role, None, limit=0):
        if p not in cache:
            try:
                x = produce.load_sample(p)[: int(0.6 * SR)]
                cache[p] = features(x)
            except Exception:
                cache[p] = None
            changed = True
    if changed:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(cache), "utf-8")
    roles = set(produce.find_samples(role, None, limit=0))
    return {k: v for k, v in cache.items() if k in roles and v}


def hits_from(drum_stem, times, length=0.35):
    """Moyenne des vrais coups de l'original (alignes sur leur attaque)."""
    clips = []
    for t in times:
        a = int(t * SR)
        seg = drum_stem[a: a + int(length * SR)]
        if len(seg) == int(length * SR):
            clips.append(seg / (np.abs(seg).max() + 1e-9))
    return np.mean(clips, axis=0) if clips else None


def match_kit(drum_stem, hit_times):
    """hit_times = {"kick": [t...], "snare": [...], "hat": [...]} -> {role: chemin du sample le plus proche}."""
    kit, report = {}, {}
    for role, times in hit_times.items():
        if len(times) < 2:
            continue
        ref = hits_from(drum_stem, times[:24], 0.25 if role == "hat" else 0.4)
        fr = features(ref) if ref is not None else None
        if fr is None:
            continue
        prints = _prints(role)
        ranked = sorted(prints.items(), key=lambda kv: distance(fr, kv[1]))[:3]
        if ranked:
            kit[role] = ranked[0][0]
            report[role] = [(pathlib.Path(k).stem, round(distance(fr, v), 1)) for k, v in ranked]
    return kit, report
