"""Analyse de style d'une prod de reference (lien ou fichier) : tempo, tonalite, accords, groove, structure, son.

Sert a s'inspirer du STYLE (tempo, groove, couleur harmonique, palette) - jamais a recopier une melodie.
"""
import hashlib
import pathlib
import subprocess
import sys

import numpy as np
from scipy import signal

from . import audio

NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
# profils de Krumhansl-Kessler
MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
SR = 22050
HOP = 512


def fetch(url, folder: pathlib.Path):
    """Telecharge l'audio d'un lien (YouTube, SoundCloud...) en wav via yt-dlp + ffmpeg."""
    folder.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(url.encode()).hexdigest()[:12]
    out = folder / (key + ".wav")
    if out.exists():
        return out, None
    from .produce import ffmpeg
    if not url.startswith(("http://", "https://", "ytsearch")):
        url = "ytsearch1:%s instrumental" % url  # "dans le style de X" : Sillon cherche lui-meme
    cmd = [sys.executable, "-m", "yt_dlp", "-x", "--audio-format", "wav", "--no-playlist", "--max-filesize", "80M",
           "--ffmpeg-location", ffmpeg(),
           "--print", "after_move:title", "-o", str(folder / (key + ".%(ext)s")), url]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not out.exists():
        raise RuntimeError("telechargement impossible : " + (r.stderr or r.stdout)[-400:])
    return out, (r.stdout.strip().splitlines() or [None])[-1]


def stft(y):
    f, t, Z = signal.stft(y, SR, nperseg=2048, noverlap=2048 - HOP, boundary=None, padded=False)
    return f, np.abs(Z)


def flux(S, rows):
    L = np.log1p(S[rows] * 100)
    d = np.maximum(0, np.diff(L, axis=1)).sum(0)
    return np.concatenate([[0], d])


def tempo_and_beats(env):
    """Tempo par autocorrelation de l'enveloppe d'attaques, puis grille de temps a phase optimale."""
    fps = SR / HOP
    e = env - env.mean()
    ac = np.correlate(e, e, "full")[len(e) - 1:]
    def at(lag):
        i = int(lag)
        return ac[i] * (1 - (lag - i)) + ac[i + 1] * (lag - i) if i + 1 < len(ac) else 0.0

    cands = []
    for bpm in np.arange(60, 190, 0.25):
        lag = 60 * fps / bpm
        if 4 * lag + 1 >= len(ac):
            continue
        # un vrai temps est aussi periodique a la croche (lag/2), a la blanche et a la mesure
        val = at(lag) + 0.5 * at(lag / 2) + 0.5 * at(2 * lag) + 0.35 * at(4 * lag)
        w = np.exp(-0.5 * (np.log2(bpm / 120) / 0.9) ** 2)  # legere preference autour de 120
        cands.append((val * w, bpm))
    coarse = max(cands)[1]
    # affinage : sur un morceau entier, 1 BPM d'erreur decale la grille de plusieurs temps.
    # on garde le tempo (+-1.5 BPM, pas 0.02) et la phase dont la grille tombe le mieux sur les attaques.
    smooth = np.convolve(env, np.ones(3) / 3, "same")
    best = (-1, coarse, 0.0)
    for bpm in np.arange(coarse - 1.5, coarse + 1.5, 0.02):
        period = 60 * fps / bpm
        for p in np.arange(0, period, 1.0):
            idx = np.round(np.arange(p, len(env) - 1, period)).astype(int)
            sc = smooth[idx].mean()
            if sc > best[0]:
                best = (sc, bpm, p)
    _, bpm, phase = best
    period = 60 * fps / bpm
    beats = np.arange(phase, len(env) - 1, period)
    return round(float(bpm), 2), beats, period


def chroma(S, f):
    sel = (f > 55) & (f < 2000)
    midi = 69 + 12 * np.log2(f[sel] / 440)
    pc = np.round(midi).astype(int) % 12
    C = np.zeros((12, S.shape[1]))
    for k in range(12):
        C[k] = S[sel][pc == k].sum(0)
    return C


def key_of(cvec):
    best = None
    for i in range(12):
        for prof, mode in ((MAJ, "majeur"), (MIN, "mineur")):
            r = np.corrcoef(np.roll(prof, i), cvec)[0, 1]
            if best is None or r > best[0]:
                best = (r, NOTES[i], mode)
    return {"tonic": best[1], "mode": best[2], "confidence": round(float(best[0]), 2),
            "name": best[1] + ("m" if best[2] == "mineur" else "")}


def chord_of(cvec):
    best = (-1, "N")
    n = cvec / (np.linalg.norm(cvec) + 1e-9)
    for i in range(12):
        for q, iv in (("", (0, 4, 7)), ("m", (0, 3, 7))):
            t = np.zeros(12)
            t[[(i + x) % 12 for x in iv]] = 1
            s = float(n @ (t / np.sqrt(3)))
            if s > best[0]:
                best = (s, NOTES[i] + q)
    return best[1]


def drum_grid(bands, beats, period, n_bars):
    """Probabilite de frappe par pas de 16e sur une mesure, pour kick / snare / hats."""
    out = {}
    for name, env in bands.items():
        hits = np.zeros((n_bars, 16))
        for b in range(n_bars):
            for s in range(16):
                pos = beats[b * 4] + s * period / 4 if b * 4 < len(beats) else None
                if pos is None or pos + 2 >= len(env):
                    continue
                i = int(round(pos))
                hits[b, s] = env[max(0, i - 1): i + 2].max()
        # seulement les mesures ou cet element joue vraiment, et seulement les pas qui ressortent de leur mesure
        strength = hits.max(1)
        active = strength > np.percentile(strength, 40) * 0.8 if n_bars > 2 else strength > 0
        rel = hits[active] / (hits[active].max(1, keepdims=True) + 1e-9)
        med = np.median(rel, axis=1, keepdims=True)
        prob = ((rel > 0.45) & (rel > med * 1.8)).mean(0) if len(rel) else np.zeros(16)
        out[name] = {"pattern": "".join("x" if p > 0.5 else "o" if p > 0.25 else "." for p in prob),
                     "probabilities": [round(float(p), 2) for p in prob]}
    return out


def align_drums(grid):
    """Recale la grille (rotation en 16e) : kick sur le 1, snare sur 2 et 4 ou sur 3 (backbeat / half-time)."""
    k, s = np.array(grid["kick"]["probabilities"]), np.array(grid["snare"]["probabilities"])
    if not k.any() and not s.any():
        return grid
    def score(r):
        kk, ss = np.roll(k, -r), np.roll(s, -r)
        return kk[0] + max(ss[4] + ss[12], ss[8] * 1.5) - 0.3 * (ss[0] + kk[4] * 0.5)
    best = max(range(16), key=score)
    if best == 0 or score(best) <= score(0) + 0.15:
        return grid
    out = {}
    for name, v in grid.items():
        p = list(np.roll(np.array(v["probabilities"]), -best))
        out[name] = {"pattern": "".join("x" if q > 0.5 else "o" if q > 0.25 else "." for q in p),
                     "probabilities": [round(float(q), 2) for q in p]}
    out["realigned_by_16th_steps"] = best
    return out


def swing_amount(env, beats, period):
    """Decalage moyen des 16e paires (0 = droit, ~0.33 = triolet)."""
    offs = []
    for b in beats[:-1]:
        for k in (1, 3):
            center = b + k * period / 4
            lo, hi = int(center - period / 8), int(center + period / 6)
            if hi < len(env) and lo > 0:
                seg = env[lo:hi]
                if seg.max() > np.percentile(env, 80):
                    offs.append((lo + int(np.argmax(seg)) - center) / (period / 4))
    return round(float(np.clip(np.median(offs), 0, 0.5)), 2) if offs else 0.0


def analyze_style(path, title=None):
    x, sr = audio.load(path)
    sound = audio.analyze(x[: sr * 240], sr, title or pathlib.Path(path).name)
    y = signal.resample_poly(x.mean(1), SR, sr) if sr != SR else x.mean(1)
    f, S = stft(y)
    # separation harmonique/percussive (filtres medians) : la batterie s'analyse sur la partie percussive seule
    from scipy.ndimage import median_filter
    H = median_filter(S, size=(1, 17))
    P = median_filter(S, size=(17, 1))
    Pm = S * (P ** 2 / (P ** 2 + H ** 2 + 1e-12))
    bands = {"kick": flux(Pm, (f >= 30) & (f < 150)), "snare": flux(Pm, (f >= 1500) & (f < 5000)),
             "hats": flux(Pm, f >= 7000)}
    nz = lambda e: e / (np.percentile(e, 99) + 1e-9)
    # le clic du kick deborde dans la bande snare : on retire la part correlee au kick
    bands["snare"] = np.maximum(0, nz(bands["snare"]) - 0.7 * nz(bands["kick"]))
    norm = lambda e: e / (np.percentile(e, 99) + 1e-9)
    # tempo : surtout kick + snare (les hats en croches/triolets creent des faux tempos)
    env = norm(bands["kick"]) + norm(bands["snare"]) + 0.3 * norm(flux(S, slice(None)))
    bpm, beats, period = tempo_and_beats(env)
    # mesure : le decalage de temps (0-3) qui met le plus de kick sur le premier temps
    kick = bands["kick"]
    off = int(np.argmax([kick[np.round(beats[o::4]).astype(int)].sum() for o in range(4)]))
    beats = beats[off:]
    n_bars = max(1, len(beats) // 4)
    # chroma sur une TFCT plus longue : resolution ~2.7 Hz, necessaire pour distinguer les notes graves
    fc, _, Zc = signal.stft(y, SR, nperseg=8192, noverlap=8192 - HOP * 4, boundary=None, padded=False)
    Cc = chroma(np.abs(Zc), fc)
    C = np.repeat(Cc, 4, axis=1)[:, : S.shape[1]]
    if C.shape[1] < S.shape[1]:
        C = np.pad(C, ((0, 0), (0, S.shape[1] - C.shape[1])), mode="edge")
    key = key_of(C.sum(1))
    bars = []
    rms = np.sqrt((S ** 2).sum(0))
    sub = S[(f >= 25) & (f < 90)].sum(0) / (S.sum(0) + 1e-9)
    for b in range(n_bars):
        a = int(beats[b * 4])
        z = int(beats[b * 4 + 4]) if b * 4 + 4 < len(beats) else S.shape[1]
        half = (a + z) // 2
        bars.append({"chords": [chord_of(C[:, a:half].sum(1)), chord_of(C[:, half:z].sum(1))],
                     "energy": float(rms[a:z].mean()), "sub": float(sub[a:z].mean())})
    energies = np.array([b["energy"] for b in bars])
    level = np.digitize(energies / (energies.max() + 1e-9), [0.45, 0.75])
    sections, start = [], 0
    for b in range(1, n_bars + 1):
        if b == n_bars or (level[b] != level[start] and b - start >= 4):
            lab = ["calme (intro/pont/break)", "moyen (couplet)", "plein (refrain/drop)"][int(level[start])]
            sections.append({"bars": "%d-%d" % (start + 1, b), "length": b - start, "energy": lab})
            start = b
    # progression la plus frequente sur 4 mesures (premiere moitie de chaque mesure)
    loops = {}
    for b in range(0, n_bars - 3, 4):
        k = tuple(bars[i]["chords"][0] for i in range(b, b + 4))
        loops[k] = loops.get(k, 0) + 1
    prog = list(max(loops, key=loops.get)) if loops else []
    sub_heavy = float(np.mean([b["sub"] for b in bars])) > 0.25
    drums = align_drums(drum_grid(bands, beats, period, n_bars))
    return {
        "title": title, "bpm": bpm, "bpm_alternatives": [round(bpm / 2, 1), round(bpm * 2, 1)],
        "key": key, "bars": n_bars, "time_signature": "4/4 (suppose)",
        "swing": swing_amount(bands["hats"], beats, period),
        "drums_one_bar": drums,
        "main_progression_4_bars": prog,
        "harmonic_rhythm_example": [b["chords"] for b in bars[:8]],
        "sections": sections,
        "sub_bass_heavy": sub_heavy,
        "sound": {k: sound.get(k) for k in ("lufs_integrated", "true_peak_dbtp", "crest_factor_db", "loudness_range_lu",
                                              "bands_db_rel", "spectral_centroid_hz", "stereo")},
        "notes": "Analyse algorithmique : tempo/tonalite fiables a ~90 %, accords et grille de batterie = estimations. "
                 "Le tempo peut etre double/divise (voir alternatives). S'inspirer du style, ne pas recopier.",
    }
