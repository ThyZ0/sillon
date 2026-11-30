"""Releve de notes polyphonique (Basic Pitch, Spotify, modele local) dans un environnement Python 3.11 isole.

Sillon tourne en Python 3.12 ; Basic Pitch exige des dependances plus anciennes : il vit dans
%APPDATA%/Sillon/basic-pitch-env et est appele en sous-processus. Absent -> on retombe sur le releve maison.
"""
import json
import os
import pathlib
import subprocess

ENV = pathlib.Path(os.environ.get("APPDATA", ".")) / "Sillon" / "basic-pitch-env"
PY = ENV / "Scripts" / "python.exe"

SCRIPT = r'''
import json, sys
from basic_pitch.inference import predict
from basic_pitch import ICASSP_2022_MODEL_PATH
_, _, notes = predict(sys.argv[1], ICASSP_2022_MODEL_PATH, onset_threshold=float(sys.argv[2]),
                      frame_threshold=float(sys.argv[3]), minimum_note_length=80)
print(json.dumps([[float(s), float(e), int(p), float(a)] for s, e, p, a, *_ in notes]))
'''


def available():
    return PY.exists()


def detect(path, onset=0.5, frame=0.3, timeout=900):
    """-> [(debut_s, fin_s, midi, amplitude)] pour toutes les notes jouees (polyphonie)."""
    if not available():
        raise RuntimeError("Basic Pitch absent (environnement %s)" % ENV)
    r = subprocess.run([str(PY), "-c", SCRIPT, str(path), str(onset), str(frame)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines = [l for l in r.stdout.strip().splitlines() if l.startswith("[")]
    if r.returncode != 0 or not lines:
        raise RuntimeError("Basic Pitch a echoue : " + (r.stderr or r.stdout)[-400:])
    return [tuple(n) for n in json.loads(lines[-1])]


def to_grid(events, t0, step_s, n_steps, lo=0, hi=127):
    """Notes -> grille de 16e : pour chaque pas, la liste des hauteurs qui sonnent (dans [lo, hi])."""
    grid = [[] for _ in range(n_steps)]
    for s, e, p, a in events:
        if not lo <= p <= hi:
            continue
        a_i = int(round((s - t0) / step_s))
        b_i = max(a_i + 1, int(round((e - t0) / step_s)))
        for k in range(max(0, a_i), min(n_steps, b_i)):
            grid[k].append(p)
    return grid


def notes_in(events, t0, step_s, n_steps, lo=0, hi=127, min_steps=1):
    """Notes quantifiees au 16e, en beats depuis t0 (4 pas = 1 beat)."""
    out = []
    for s, e, p, a in sorted(events):
        if not lo <= p <= hi:
            continue
        a_i = int(round((s - t0) / step_s))
        b_i = int(round((e - t0) / step_s))
        if a_i < 0 or a_i >= n_steps or b_i - a_i < min_steps:
            continue
        out.append({"pitch": p, "start": a_i * 0.25, "length": max(1, b_i - a_i) * 0.25,
                    "velocity": int(min(127, 40 + a * 90))})
    return out


def skyline(grid):
    """Melodie = la note la plus haute a chaque pas (ou None)."""
    return [max(g) if g else None for g in grid]
