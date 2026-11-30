"""Moteur de production : un plan de morceau (JSON) -> morceau complet.

Sorties : MIDI multipiste (import FL : une piste = un channel, arrangement inclus), stems wav, preecoute mixee
rendue avec les samples d'origine de FL + des synthes integres, et le plan sauvegarde (rejouable/modifiable).
"""
import hashlib
import json
import os
import pathlib
import random
import re

import mido
import numpy as np
from scipy import signal

SR = 44100
PACKS = pathlib.Path(r"C:\Program Files\Image-Line\FL Studio 21\Data\Patches\Packs")
OUT = pathlib.Path(os.environ.get("SILLON_OUT") or pathlib.Path(os.environ.get("USERPROFILE", ".")) / "Documents" / "Sillon Prods")
NOTE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
MAJOR, MINOR = [0, 2, 4, 5, 7, 9, 11], [0, 2, 3, 5, 7, 8, 10]
ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7}
GM_DRUM = {"kick": 36, "snare": 38, "clap": 39, "hat": 42, "openhat": 46, "perc": 37, "rim": 37, "crash": 49,
           "tom": 45, "shaker": 70, "riser": 0}
ROLE_DIRS = {"kick": ["Kicks"], "snare": ["Snares"], "clap": ["Claps"], "hat": ["Hats", "Hi Hats"],
             "openhat": ["Hats", "Hi Hats", "Cymbals"], "perc": ["Percussion"], "rim": ["Rims", "Percussion"],
             "crash": ["Cymbals"], "tom": ["Toms"], "shaker": ["Shakers"], "riser": ["Risers"], "fx": ["SFX"]}


# ---------------------------------------------------------------- theorie
def parse_key(key):
    m = re.match(r"^\s*([A-Ga-g])([#b]?)\s*(m|min|minor|mineur)?", key or "C")
    pc = (NOTE[m.group(1).upper()] + {"#": 1, "b": -1, "": 0}[m.group(2)]) % 12
    return pc, bool(m.group(3))


def chord_notes(sym, key_pc, minor):
    """'F#m7', 'Dmaj7', 'Bbsus2', 'C/E' ou chiffrage romain 'i', 'bVI', 'iv7', 'V' -> (fondamentale pc, intervalles)."""
    s = sym.strip()
    m = re.match(r"^([b#]?)(vii|vi|v|iv|iii|ii|i|VII|VI|V|IV|III|II|I)(°|dim|\+|aug)?(maj7|7|9|add9|sus2|sus4|6)?$", s)
    if m:
        deg = ROMAN[m.group(2).lower()] - 1
        scale = MINOR if minor else MAJOR
        root = (key_pc + scale[deg] + {"b": -1, "#": 1, "": 0}[m.group(1)]) % 12
        qual = "dim" if m.group(3) in ("°", "dim") else "aug" if m.group(3) in ("+", "aug") else \
            ("maj" if m.group(2).isupper() else "min")
        ext = m.group(4) or ""
    else:
        m = re.match(r"^([A-G])([#b]?)(maj7|m7b5|min|m|dim|aug|\+|sus2|sus4)?(maj7|7|9|add9|6|sus2|sus4)?(/[A-G][#b]?)?$", s)
        if not m:
            raise ValueError("accord illisible : %s" % sym)
        root = (NOTE[m.group(1)] + {"#": 1, "b": -1, "": 0}[m.group(2)]) % 12
        q = m.group(3) or ""
        qual = {"m": "min", "min": "min", "dim": "dim", "aug": "aug", "+": "aug", "sus2": "sus2", "sus4": "sus4",
                "maj7": "maj", "m7b5": "dim"}.get(q, "maj")
        ext = m.group(4) or ("maj7" if q == "maj7" else "7" if q == "m7b5" else "")
    iv = {"maj": [0, 4, 7], "min": [0, 3, 7], "dim": [0, 3, 6], "aug": [0, 4, 8], "sus2": [0, 2, 7], "sus4": [0, 5, 7]}[qual]
    if ext.startswith("sus"):
        iv = [0, 2 if ext == "sus2" else 5, 7]
    elif ext == "7":
        iv = iv + [9 if qual == "dim" and "m7b5" not in sym else 10]
    elif ext == "maj7":
        iv = iv + [11]
    elif ext == "9":
        iv = iv + [10, 14]
    elif ext == "add9":
        iv = iv + [14]
    elif ext == "6":
        iv = iv + [9]
    return root, iv


def voice(root, iv, center, prev=None, spread=False):
    """Choisit le renversement le plus proche de l'accord precedent (voice leading)."""
    base = [root + i for i in iv]
    opts = []
    for inv in range(len(base)):
        v = sorted(base[inv:] + [n + 12 for n in base[:inv]])
        shift = round((center - np.mean(v)) / 12) * 12
        opts.append([n + shift for n in v])
    if prev:
        best = min(opts, key=lambda v: abs(np.mean(v) - np.mean(prev)) + 0.3 * sum(min(abs(a - b) for b in prev) for a in v))
    else:
        best = min(opts, key=lambda v: abs(np.mean(v) - center))
    if spread:
        best = [best[0] - 12] + best[1:]
    return best


def scale_pcs(key_pc, minor):
    return [(key_pc + s) % 12 for s in (MINOR if minor else MAJOR)]


# ---------------------------------------------------------------- samples
_index = None


def sample_index():
    global _index
    if _index is None:
        _index = [p for p in PACKS.rglob("*") if p.suffix.lower() in (".wav", ".ogg", ".flac", ".aif", ".aiff", ".wv")] if PACKS.exists() else []
    return _index


def _role_ok(p, role):
    low, stem = str(p).lower(), p.stem.lower()
    if "\\vocals\\" in low or "\\speech\\" in low or re.search(r"(^|[ _])voc[ _]", stem):
        return False  # jamais un sample de voix pour un element de batterie
    in_dir = any(("\\%s\\" % d.lower()) in low for d in ROLE_DIRS.get(role, [role]))
    word = lambda w: re.search(r"(^|[^a-z])%s([^a-z]|$)" % w, stem)  # mot entier : "ThinkThatWasCool" n'est pas un hat
    named = bool(word(role)) or (role == "hat" and re.search(r"(^|[^a-z])(ch|hh|hihat|hi hat|hat|hats|closed)([^a-z]|$)", stem)) \
        or (role == "openhat" and re.search(r"(^|[^a-z])(oh|open)([^a-z]|$)", stem))
    if not (in_dir or named):
        return False
    if role == "openhat":
        return bool(re.search(r"open|\boh\b|_oh|ride", stem))
    if role == "hat":
        return not re.search(r"open|\boh\b|ride|crash", stem)
    return True


def find_samples(role=None, query=None, limit=30):
    """Les mots-cles sont cherches d'abord dans le NOM du fichier (puis dans le chemin) ; meilleurs resultats en tete."""
    words = (query or "").lower().split()
    scored = []
    for p in sample_index():
        if role and not _role_ok(p, role):
            continue
        stem, low = p.stem.lower(), str(p).lower()
        if words and not all(w in low for w in words):
            continue
        score = sum(2 if re.search(r"\b%s\b" % re.escape(w), stem) else 1 if w in stem else 0 for w in words)
        scored.append((-score - (5 if words and stem == " ".join(words) else 0), str(p)))
    scored.sort()
    out = [p for _, p in scored]
    return out[:limit] if limit else out


def pick_sample(role, choice, seed):
    """Charge le sample choisi (chemin ou mots-cles) ; si illisible, essaie les suivants. -> (chemin, audio)"""
    if choice and os.path.exists(str(choice)):
        cands = [str(choice)]
    else:
        found = find_samples(role, choice, limit=0) if choice else []
        if found:
            cands = found  # deja trie par pertinence
        else:
            if not role:  # recherche libre sans resultat : surtout pas un sample au hasard
                return None, None
            found = sorted(find_samples(role, None, limit=0))
            if not found:
                return None, None
            k = int(hashlib.md5((seed + role + str(choice)).encode()).hexdigest(), 16) % len(found)
            cands = found[k:] + found[:k]
    for path in cands[:20]:
        try:
            return path, load_sample(path)
        except Exception:
            continue
    return None, None


def read_any(path):
    import soundfile as sf
    try:
        return sf.read(path, always_2d=True, dtype="float64")
    except Exception:
        pass
    # beaucoup de .wav FL contiennent un flux Ogg Vorbis brut dans le chunk 'data' (format 0x6750)
    import io
    import struct
    raw = pathlib.Path(path).read_bytes()
    pos = 12
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], struct.unpack("<I", raw[pos + 4:pos + 8])[0]
        if cid == b"data":
            data = raw[pos + 8: pos + 8 + size]
            if data[:4] == b"OggS":
                return sf.read(io.BytesIO(data), always_2d=True, dtype="float64")
            break
        pos += 8 + size + (size & 1)
    # dernier recours : ffmpeg, mis en cache
    import subprocess
    cache = pathlib.Path(os.environ.get("APPDATA", ".")) / "Sillon" / "sample_cache"
    cache.mkdir(parents=True, exist_ok=True)
    out = cache / (hashlib.md5(str(path).encode()).hexdigest() + ".wav")
    if not out.exists():
        subprocess.run([ffmpeg(), "-v", "error", "-y", "-i", str(path), "-ar", str(SR), str(out)], check=True,
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=60)
    return sf.read(str(out), always_2d=True, dtype="float64")


def ffmpeg():
    import shutil
    found = shutil.which("ffmpeg")
    if found:
        return found
    links = pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet"
    for p in list((links / "Links").glob("ffmpeg.exe")) + list((links / "Packages").glob("*FFmpeg*/**/ffmpeg.exe")):
        return str(p)
    raise RuntimeError("ffmpeg introuvable (winget install Gyan.FFmpeg)")


def load_sample(path):
    x, sr = read_any(path)
    if x.shape[1] == 1:
        x = np.repeat(x, 2, 1)
    x = x[:, :2]
    if sr != SR:
        x = signal.resample_poly(x, SR, sr, axis=0)
    return x / (np.abs(x).max() + 1e-9)


# ---------------------------------------------------------------- synthes
def hz(p):
    return 440.0 * 2 ** ((p - 69) / 12)


def env_adsr(n, a, d, s, r, sustain_len):
    t = np.arange(n) / SR
    e = np.where(t < a, t / max(a, 1e-4), s + (1 - s) * np.exp(-(t - a) / max(d, 1e-4)))
    rel = t > sustain_len
    e[rel] *= np.exp(-(t[rel] - sustain_len) / max(r, 1e-4))
    return e


def lowpass(x, fc, order=2):
    fc = min(fc, SR * 0.45)
    return signal.sosfilt(signal.butter(order, fc, "low", fs=SR, output="sos"), x)


def saw(f, t, detune=0.0):
    return 2 * ((f * 2 ** (detune / 1200) * t) % 1.0) - 1


def saw_aa(freq, n, detune=0.0, phase0=0.0):
    """Dent de scie anti-repliement (polyBLEP) : moins de sifflements numeriques qu'une scie naive."""
    f = freq * 2 ** (detune / 1200)
    dt = min(f / SR, 0.45)
    ph = (phase0 + np.arange(n) * dt) % 1.0
    y = 2 * ph - 1
    m = ph < dt
    x = ph[m] / dt
    y[m] -= x + x - x * x - 1
    m = ph > 1 - dt
    x = (ph[m] - 1) / dt
    y[m] -= x * x + x + x + 1
    return y


def supersaw(f, n, voices=7, spread=18, seed=0):
    rng = np.random.default_rng(seed)
    l, r = np.zeros(n), np.zeros(n)
    for v in range(voices):
        d = (v - (voices - 1) / 2) / ((voices - 1) / 2) * spread
        y = saw_aa(f, n, d, rng.random()) * (1.0 if v == voices // 2 else 0.7)
        if v % 2:
            l += y
        else:
            r += y
    return l / voices * 2, r / voices * 2


def karplus(f, n, damp=0.996, bright=0.6, seed=0):
    """Corde pincee (Karplus-Strong) : pluck, guitare, harpe."""
    rng = np.random.default_rng(seed)
    N = max(2, int(SR / f))
    x = np.zeros(n)
    burst = rng.uniform(-1, 1, min(N, n))
    x[:len(burst)] = lowpass(burst, 1500 + 9000 * bright)
    a = np.zeros(N + 2)
    a[0], a[N], a[N + 1] = 1.0, -damp * 0.5, -damp * 0.5
    return signal.lfilter([1.0], a, x)


def chorus(x, depth_ms=3.0, rate=0.7, mix=0.45):
    """Chorus stereo (ligne a retard modulee), applique a une piste entiere."""
    n = len(x)
    t = np.arange(n)
    out = x.copy()
    for c, ph in ((0, 0.0), (1, np.pi / 2)):
        d = (15 + depth_ms * np.sin(2 * np.pi * rate * t / SR + ph)) * SR / 1000
        idx = np.clip(t - d, 0, n - 1)
        out[:, c] = (1 - mix) * x[:, c] + mix * np.interp(idx, t, x[:, c])
    return out


def _synth(sound, pitch, dur, vel, glide_from=None):
    """Renvoie un signal stereo pour une note (niveau brut, voir synth)."""
    tail = {"pad": 0.7, "strings": 0.9, "keys": 0.8, "epiano": 0.8, "piano": 1.2, "bell": 1.8, "musicbox": 1.8,
            "pluck": 0.6, "arp": 0.4, "guitar": 1.0, "808": 0.08, "sub": 0.05, "lead": 0.25, "flute": 0.25}.get(sound, 0.3)
    n = int((dur + tail) * SR)
    t = np.arange(n) / SR
    f = hz(pitch)
    a = vel / 127
    seed = int(pitch * 131 + dur * 1000) % 9973
    if sound in ("808", "sub"):
        if glide_from is not None:
            fr = hz(glide_from) + (f - hz(glide_from)) * np.minimum(t / 0.06, 1)
        else:
            fr = f * (1 + (0.9 if sound == "808" else 0) * np.exp(-t / 0.025))
        y = np.sin(2 * np.pi * np.cumsum(fr) / SR)
        e = env_adsr(n, 0.002, 1.4 if sound == "808" else 5, 0.0 if sound == "808" else 1, 0.03, dur)
        y = np.tanh(y * e * (2.2 if sound == "808" else 1.0)) * 0.42  # ~ niveau du kick (mesure : +10 dB sinon)
        return np.stack([y, y], 1) * a
    if sound in ("pad", "strings"):
        l, r = supersaw(f, n, 7, 14 if sound == "pad" else 10, seed)
        fc = 1600 + 900 * a if sound == "pad" else 2800 + 1200 * a
        e = env_adsr(n, 0.35 if sound == "pad" else 0.5, 1.0, 0.85, tail / 2, dur)
        return np.stack([lowpass(l, fc), lowpass(r, fc)], 1) * e[:, None] * a * 0.16
    if sound in ("keys", "epiano"):
        # Rhodes : FM 1:1 avec indice qui decroit, petite "tine" aigue, tremolo stereo
        idx = (1.2 + 1.8 * a) * np.exp(-t * 3.5)
        y = np.sin(2 * np.pi * f * t + idx * np.sin(2 * np.pi * f * t))
        y += 0.12 * a * np.sin(2 * np.pi * f * 7.1 * t) * np.exp(-t * 18)
        y *= np.exp(-t * 0.9) * env_adsr(n, 0.002, 9, 1, 0.25, dur)
        trem = 0.18 * np.sin(2 * np.pi * 4.5 * t)
        return np.stack([y * (1 + trem), y * (1 - trem)], 1) * a * 0.32
    if sound == "piano":
        B = 0.0004
        y = np.zeros(n)
        bright = 0.5 + a
        for k in range(1, 11):
            fk = k * f * np.sqrt(1 + B * k * k)
            if fk > SR * 0.45:
                break
            amp = (1 / k ** 1.25) * (bright ** (k / 4))
            dec = np.exp(-t * (0.5 + 0.35 * k) * (1 + (pitch - 60) / 48))
            y += amp * dec * (np.sin(2 * np.pi * fk * t) + 0.6 * np.sin(2 * np.pi * fk * 1.0007 * t))
        rng = np.random.default_rng(seed)
        ham = lowpass(rng.normal(0, 1, n) * np.exp(-t * 400), 3000) * 0.3 * a
        y = (y + ham) * env_adsr(n, 0.001, 9, 1, 0.15, dur)
        return np.stack([y, np.roll(y, 12)], 1) * a * 0.18
    if sound in ("bell", "musicbox"):
        # boite a musique / glockenspiel : partiels inharmoniques, aigus qui s'eteignent vite, attaque douce
        y = np.zeros(n)
        for ratio, amp, dec in ((1.0, 1.0, 1.6), (2.756, 0.32, 3.5), (5.404, 0.12, 6.0), (8.933, 0.05, 9.0)):
            if f * ratio < SR * 0.45:
                y += amp * np.sin(2 * np.pi * f * ratio * t) * np.exp(-t * dec)
        y *= np.minimum(t / 0.004, 1)
        y = lowpass(y, 7000)
        return np.stack([y, np.roll(y, 90)], 1) * a * 0.3
    if sound in ("pluck", "arp", "guitar"):
        y = karplus(f, n, 0.997 if sound == "guitar" else 0.994, 0.35 if sound == "guitar" else 0.4 + 0.5 * a, seed)
        if sound == "guitar":
            y = y + 0.4 * signal.sosfilt(signal.butter(2, [90, 250], "bandpass", fs=SR, output="sos"), y)
        y *= env_adsr(n, 0.001, 9, 1, 0.12, dur)
        return np.stack([y, np.roll(y, 25)], 1) * a * 0.45
    if sound == "flute":
        vib = 1 + 0.005 * np.sin(2 * np.pi * 5.2 * t) * np.clip((t - 0.25) / 0.3, 0, 1)
        ph = 2 * np.pi * np.cumsum(f * vib) / SR
        rng = np.random.default_rng(seed)
        breath = signal.sosfilt(signal.butter(2, [f * 0.8, min(f * 4, SR * 0.4)], "bandpass", fs=SR, output="sos"),
                                rng.normal(0, 1, n)) * 0.25
        y = (np.sin(ph) + 0.12 * np.sin(2 * ph) + breath) * env_adsr(n, 0.06, 0.3, 0.85, 0.12, dur)
        return np.stack([y, y], 1) * a * 0.3
    # lead : supersaw filtree + vibrato
    l, r = supersaw(f, n, 7, 16, seed)
    e = env_adsr(n, 0.008, 0.4, 0.8, 0.15, dur)
    return np.stack([lowpass(l, 5200), lowpass(r, 5200)], 1) * e[:, None] * a * 0.14


# niveaux calibres (mesures RMS par son) : une note de chaque instrument sort a ~0.07 RMS, les nappes a ~0.035
LEVEL = {"lead": 3.5, "flute": 0.55, "bell": 1.1, "musicbox": 1.1, "piano": 0.8, "keys": 0.85, "epiano": 0.85,
         "pluck": 2.4, "arp": 2.2, "guitar": 3.0, "pad": 2.0, "strings": 2.0}


def synth(sound, pitch, dur, vel, glide_from=None):
    return _synth(sound, pitch, dur, vel, glide_from) * LEVEL.get(sound, 1.0)


def pitched_sample(smp, pitch, dur, vel, root=60):
    """Joue un sample a la hauteur `pitch` (re-echantillonnage : plus aigu = plus court, facon vocal chop)."""
    ratio = 2 ** ((pitch - root) / 12)
    n = min(int(len(smp) / ratio), int((dur + 0.05) * SR))
    if n <= 0:
        return np.zeros((1, 2))
    idx = np.arange(n) * ratio
    y = np.stack([np.interp(idx, np.arange(len(smp)), smp[:, c]) for c in range(2)], 1)
    fade = min(n, int(0.01 * SR))
    y[-fade:] *= np.linspace(1, 0, fade)[:, None]
    return y * (vel / 127) * 0.6


def texture(kind, length, level_db, seed=5):
    """Couche d'ambiance sous tout le morceau : vinyl, tape (souffle), rain."""
    rng = np.random.default_rng(seed)
    g = 10 ** (level_db / 20)
    if kind == "vinyl":
        y = lowpass(rng.normal(0, 0.15, length), 4000)
        clicks = (rng.random(length) < 8 / SR) * rng.normal(0, 3, length)
        y = y + lowpass(clicks, 6000)
    elif kind == "rain":
        y = signal.sosfilt(signal.butter(2, [800, 9000], "bandpass", fs=SR, output="sos"), rng.normal(0, 0.5, length))
        y *= 0.7 + 0.3 * np.abs(lowpass(rng.normal(0, 1, length), 3))
    else:  # tape
        y = lowpass(np.cumsum(rng.normal(0, 0.02, length)) * 0.02 + rng.normal(0, 0.1, length), 7000)
    y = y / (np.abs(y).max() + 1e-9)
    return np.stack([y, np.roll(y, 37)], 1) * g


def master_color(x, cfg):
    """Couleur globale DOSEE (une saturation sur tout le mix a plein niveau = son ecrase, vecu en vrai) :
    lofi (0..1) : filtre + legere reduction de bits ; warmth (0..1) : saturation douce EN PARALLELE, a niveau maitrise ;
    width (0..2) : largeur stereo (basses gardees au centre)."""
    lofi = min(float(cfg.get("lofi", 0)), 1.0)
    if lofi > 0:
        x = np.stack([lowpass(x[:, c], 16000 - 7000 * lofi) for c in range(2)], 1)
        q = 2 ** (16 - 3 * lofi)
        x = np.round(x * q) / q
    w = min(float(cfg.get("warmth", 0) or 0), 1.0)
    if w > 0:
        pk = np.abs(x).max() + 1e-9
        y = x / pk * 0.5  # niveau maitrise avant saturation
        sat = np.tanh(y * (1 + 2 * w)) / np.tanh(1 + 2 * w) * 0.5
        x = (y * (1 - 0.5 * w) + sat * 0.5 * w) / 0.5 * pk  # melange parallele, niveau d'origine
    if cfg.get("width") is not None:
        mid, side = (x[:, 0] + x[:, 1]) / 2, (x[:, 0] - x[:, 1]) / 2
        lo = signal.sosfilt(signal.butter(2, 150, "low", fs=SR, output="sos"), side)
        side = lo + (side - lo) * float(cfg["width"])
        x = np.stack([mid + side, mid - side], 1)
    return x


def biquad(kind, f0, gain_db, q=0.9):
    """Filtres RBJ (cookbook) : 'peak', 'lowshelf', 'highshelf' -> sos."""
    A = 10 ** (gain_db / 40)
    w = 2 * np.pi * min(f0, SR * 0.45) / SR
    cw, sw = np.cos(w), np.sin(w)
    alpha = sw / (2 * q)
    if kind == "peak":
        b = [1 + alpha * A, -2 * cw, 1 - alpha * A]
        a = [1 + alpha / A, -2 * cw, 1 - alpha / A]
    else:
        sq = 2 * np.sqrt(A) * alpha
        if kind == "lowshelf":
            b = [A * ((A + 1) - (A - 1) * cw + sq), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - sq)]
            a = [(A + 1) + (A - 1) * cw + sq, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - sq]
        else:
            b = [A * ((A + 1) + (A - 1) * cw + sq), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - sq)]
            a = [(A + 1) - (A - 1) * cw + sq, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - sq]
    return np.array([[b[0] / a[0], b[1] / a[0], b[2] / a[0], 1.0, a[1] / a[0], a[2] / a[0]]])


def match_spectrum(x, target_bands, strength=0.7, passes=2):
    """EQ du master vers l'equilibre spectral d'une reference (bandes relatives de audio.analyze)."""
    from .audio import analyze
    from .doctor import match_eq
    applied = []
    for _ in range(passes):
        cur = analyze(x[: SR * 60], SR).get("bands_db_rel", {})
        eq = match_eq(cur, target_bands, strength)
        if not eq:
            break
        for e in eq:
            kind = {"low shelf": "lowshelf", "high shelf": "highshelf"}.get(e["type"], "peak")
            sos = biquad(kind, e["freq_hz"], e["gain_db"], 0.7 if kind != "peak" else e["q"])
            x = signal.sosfilt(sos, x, axis=0)
        applied.append(eq)
    return x, applied


def reverb_ir(seconds=1.8, seed=1):
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    e = np.exp(-np.arange(n) / SR * 6.9 / seconds)
    ir = rng.normal(0, 1, (n, 2)) * e[:, None]
    ir[:, 0], ir[:, 1] = lowpass(ir[:, 0], 6000), lowpass(ir[:, 1], 6000)
    return ir / np.sqrt((ir ** 2).sum(0))


# ---------------------------------------------------------------- arrangement
def steps_of(pattern):
    """'x..o r...' -> liste (pas, velocite, roll). Longueur libre (16 = 1 mesure)."""
    out = []
    for i, c in enumerate(pattern.replace(" ", "").replace("|", "")):
        if c in "xX":
            out.append((i, 115 if c == "X" else 105, 0))
        elif c == "o":
            out.append((i, 70, 0))
        elif c in "r3":
            out.append((i, 85, 3))
        elif c == "4":
            out.append((i, 85, 4))
    return out, len(pattern.replace(" ", "").replace("|", ""))


def expand(bp):
    """Transforme le plan en evenements : {piste: [(debut_beats, duree_beats, pitch, velocite, extra)]}."""
    rng = random.Random(bp.get("seed", 7))
    key_pc, minor = parse_key(bp.get("key", "Am"))
    prog = bp.get("progression") or (["i", "VI", "III", "VII"] if minor else ["I", "V", "vi", "IV"])
    chords_per_bar = bp.get("chords_per_bar", 1)
    drums = bp.get("drums", {})
    patterns = drums.get("patterns", {})
    tracks_cfg = bp.get("tracks") or [{"name": "Chords", "sound": "pad", "role": "chords"},
                                      {"name": "808", "sound": "808", "role": "bass"},
                                      {"name": "Lead", "sound": "bell", "role": "melody", "auto": True}]
    sections = bp.get("sections") or [{"name": "Intro", "bars": 4, "play": ["Chords"]},
                                      {"name": "Hook", "bars": 8, "drums": "main", "play": ["Chords", "808", "Lead"]}]
    ev = {}
    markers = []
    bar = 0
    swing = float(bp.get("swing", 0))
    prev_voicing = None
    loops = {t["name"]: (t.get("notes") or (auto_melody(key_pc, minor, prog, t, rng, chords_per_bar)
                                            if t.get("role") == "melody" and t.get("auto") else []))
             for t in tracks_cfg}

    groove = bp.get("groove") or []

    def sw(step16):  # swing des 16e impaires + micro-timing de la reference (groove), en fraction de 16e
        g = groove[step16 % 16] if len(groove) == 16 else 0.0
        return step16 * 0.25 + (swing * 0.25 if step16 % 2 == 1 else 0) + g * 0.25

    for si, sec in enumerate(sections):
        nb = int(sec.get("bars", 4))
        start = bar * 4
        markers.append((start, sec.get("name", "Section %d" % (si + 1))))
        play = set(sec.get("play", []))
        energy = float(sec.get("energy", 1.0))
        pat = patterns.get(sec.get("drums")) if sec.get("drums") else None
        # --- batterie
        if pat:
            for inst, p in pat.items():
                steps, length = steps_of(p)
                if not length:
                    continue
                total = nb * 16
                for rep in range(0, total, length):
                    for st, vel, roll in steps:
                        s16 = rep + st
                        # variation : roll de hats en fin de chaque 4e mesure (evite la boucle mecanique)
                        if drums.get("variation", True) and inst == "hat" and not roll and s16 % 16 == 12                                 and (s16 // 16) % 4 == 3:
                            roll = 3
                        if s16 >= total or (sec.get("fill", True) and s16 >= total - 4 and inst in ("kick", "snare", "clap") and si < len(sections) - 1):
                            continue
                        t0 = start + sw(s16 % 16) + (s16 // 16) * 4
                        v = int(vel * (0.85 + 0.15 * energy) + rng.randint(-6, 6))
                        if roll:
                            for k in range(roll):
                                ev.setdefault(inst, []).append((t0 + k * 0.25 / roll, 0.25 / roll, GM_DRUM.get(inst, 37), max(30, v - 12 + k * 4), None))
                        else:
                            ev.setdefault(inst, []).append((t0, 0.25, GM_DRUM.get(inst, 37), max(1, min(127, v)), None))
            if sec.get("fill", True) and si < len(sections) - 1:
                fb = start + nb * 4 - 1
                for k in range(4 if energy < 0.8 else 8):
                    step = 1 / (4 if energy < 0.8 else 8)
                    ev.setdefault("snare", []).append((fb + k * step, step, 38, 60 + k * 8, None))
        nxt = sections[si + 1] if si + 1 < len(sections) else None
        if nxt and nxt.get("drums") and float(nxt.get("energy", 1)) > energy and drums.get("riser", True):
            ev.setdefault("riser", []).append((start + nb * 4 - min(nb, 2) * 4, min(nb, 2) * 4, 0, 90, None))
        if pat and drums.get("crash", True) and (si == 0 or not sections[si - 1].get("drums") or energy >= 0.9):
            ev.setdefault("crash", []).append((start, 1, 49, 100, None))
        # --- pistes melodiques
        for t in tracks_cfg:
            name = t["name"]
            if name not in play:
                continue
            role, sound = t.get("role", "melody"), t.get("sound", "pluck")
            if role == "chords":
                rhythm = t.get("rhythm", "sustain")
                for b in range(nb):
                    for c in range(chords_per_bar):
                        idx = ((bar + b) * chords_per_bar + c) % len(prog)
                        root, iv = chord_notes(prog[idx], key_pc, minor)
                        notes = voice(root, iv, 12 * (t.get("octave", 4) + 1) + 2, prev_voicing, t.get("voicing") == "spread")
                        prev_voicing = notes
                        cstart = start + b * 4 + c * 4 / chords_per_bar
                        clen = 4 / chords_per_bar
                        if rhythm == "sustain":
                            hits = [(0, clen)]
                        elif rhythm == "arp":
                            hits = [(k * 0.25, 0.25) for k in range(int(clen * 4))]
                        else:
                            st, ln = steps_of(rhythm)
                            hits = [(s * 0.25, 0.5) for s, _, _ in st if s * 0.25 < clen]
                        for k, (off, dur) in enumerate(hits):
                            if rhythm == "arp":
                                order = notes + [n + 12 for n in notes[1:]]
                                ev.setdefault(name, []).append((cstart + off, dur, order[k % len(order)], 90, None))
                            else:
                                for n in notes:
                                    ev.setdefault(name, []).append((cstart + off, dur, n, int(80 + 15 * energy), None))
            elif role == "bass":
                mode = t.get("mode", "808" if sound == "808" else "roots")
                octave = t.get("octave", 1)
                kick_times = sorted(e[0] for e in ev.get("kick", []) if start <= e[0] < start + nb * 4)
                for b in range(nb):
                    for c in range(chords_per_bar):
                        idx = ((bar + b) * chords_per_bar + c) % len(prog)
                        root, _ = chord_notes(prog[idx], key_pc, minor)
                        pitch = 12 * (octave + 1) + root
                        if pitch < 12 * (octave + 1) + 5 - 12:
                            pitch += 12
                        cs = start + b * 4 + c * 4 / chords_per_bar
                        ce = cs + 4 / chords_per_bar
                        if t.get("notes"):
                            continue
                        if mode == "808" and kick_times:
                            ks = [k for k in kick_times if cs <= k < ce] or [cs]
                            for j, k in enumerate(ks):
                                end = ks[j + 1] if j + 1 < len(ks) else ce
                                ev.setdefault(name, []).append((k, max(0.25, end - k), pitch, 110, None))
                        elif mode == "octaves":
                            for k in range(int(4 / chords_per_bar * 2)):
                                ev.setdefault(name, []).append((cs + k * 0.5, 0.45, pitch + (12 if k % 2 else 0), 100, None))
                        else:
                            ev.setdefault(name, []).append((cs, 4 / chords_per_bar - 0.05, pitch, 105, None))
            if t.get("notes") or (role == "melody" and loops.get(name)):
                loop = loops[name]
                lb = int(t.get("loop_bars", 4))
                for rep in range(0, nb, lb):
                    for n in loop:
                        s = float(n["start"]) + rep * 4
                        if s < nb * 4:
                            ev.setdefault(name, []).append((start + s, min(float(n["length"]), nb * 4 - s), int(n["pitch"]),
                                                            int(n.get("velocity", 100)), n.get("slide")))
        bar += nb
    hum = float(bp.get("humanize", 1.0))
    if hum:
        bass = {t["name"] for t in tracks_cfg if t.get("role") == "bass"}
        for name, notes in ev.items():
            if name in GM_DRUM or name in bass or name == "riser":
                continue
            ev[name] = [(max(0.0, s + rng.gauss(0, 0.01 * hum)), d, p, max(1, min(127, v + int(rng.gauss(0, 6 * hum)))), x)
                        for s, d, p, v, x in notes]
    return ev, markers, bar


def auto_melody(key_pc, minor, prog, cfg, rng, chords_per_bar):
    """Motif de 2 mesures repete et varie. Avec une humeur (cfg["mood"]) : gamme de l'humeur, contour (descendant,
    chromatique...), notes de tension sur les temps forts, fin NON resolue pour le sombre/triste/gore."""
    from . import moods
    m = moods.MOODS.get(cfg.get("mood") or "", {})
    mm = m.get("melody", {})
    lb = int(cfg.get("loop_bars", 4))
    octave = cfg.get("octave", mm.get("octave", 5))
    scale = [(key_pc + d) % 12 for d in moods.SCALES[m["mode"]]] if m else scale_pcs(key_pc, minor)
    density = cfg.get("density", mm.get("density", 0.5))
    if mm.get("long"):
        cells = [[2, 2], [3, 1], [1.5, 2.5], [4], [1, 3]]
    elif density >= 0.5:
        cells = [[1, 1, 1, 1], [1.5, 0.5, 1, 1], [0.5, 0.5, 1, 2], [0.75, 0.75, 0.5, 2], [1, 0.5, 0.5, 2],
                 [0.5, 0.5, 0.5, 0.5, 2]]
    else:
        cells = [[2, 2], [1.5, 0.5, 2], [3, 1], [1, 1, 2]]
    contour = mm.get("contour")
    tension = [(key_pc + d) % 12 for d in mm.get("tension", [])]
    ends = [(key_pc + d) % 12 for d in mm.get("end", [0])]
    motif = [rng.choice(cells), rng.choice(cells)]
    notes, prev = [], 12 * (octave + 1) + key_pc + (7 if contour == "descend" else 0)
    for b in range(lb):
        cell = motif[b % 2] if b < lb - 1 else rng.choice([[2, 2], [1, 3], [4]])
        idx = (b * chords_per_bar) % len(prog)
        root, iv = chord_notes(prog[idx], key_pc, minor)
        tones = [(root + i) % 12 for i in iv]
        t = 0.0
        for k, d in enumerate(cell):
            strong = t in (0, 2)
            pool = tones if strong or k == len(cell) - 1 else scale
            if contour == "chromatic" and not strong:
                pool = scale + [(x + 1) % 12 for x in scale]  # demi-tons glissants
            if tension and strong and rng.random() < 0.35:
                pool = tension  # appui sur une note de tension (b2, b6, triton...)
            cands = [p for p in range(prev - 7, prev + 8) if p % 12 in pool]
            last = b == lb - 1 and k == len(cell) - 1
            if last:
                cands = [p for p in range(prev - 7, prev + 8) if p % 12 in ends] or cands
            if not cands:
                cands = [p for p in range(prev - 7, prev + 8) if p % 12 in scale]

            def cost(q):
                c = abs(q - prev) + rng.random() * 3
                if contour == "descend":
                    c += 2.5 if q > prev else 0  # la ligne tombe plus qu'elle ne monte
                if contour == "repeat":
                    c = abs(q - prev) * 2 + rng.random()
                return c
            p = min(cands, key=cost)
            notes.append({"pitch": p, "start": b * 4 + t, "length": d * 0.9, "velocity": 100 if strong else 85})
            prev, t = p, t + d
            if t >= 4:
                break
    return notes


# ---------------------------------------------------------------- rendu
def render(bp, ev, total_bars):
    bpm = float(bp.get("bpm", 140))
    spb = 60 / bpm
    length = int((total_bars * 4 * spb + 3) * SR)
    seed = bp.get("name", "prod")
    kit = bp.get("drums", {}).get("kit", {})
    mixcfg = bp.get("mix", {})
    stems, used = {}, {}
    rng = np.random.default_rng(3)
    for inst, notes in ev.items():
        buf = np.zeros((length, 2))
        if inst in GM_DRUM or inst == "fx":
            path, smp = pick_sample(inst, kit.get(inst), seed)
            if path is None:
                used[inst] = "AUCUN SAMPLE TROUVE pour '%s' (piste ignoree dans la preecoute, presente dans le MIDI)" % inst
                continue
            used[inst] = path
            if inst == "riser":
                for s, d, *_ in notes:
                    i = int(s * spb * SR)
                    seg = smp[: int(d * spb * SR)]
                    buf[i: i + len(seg)] += seg[: max(0, length - i)] * 0.6
            else:
                gain = {"kick": 1.0, "snare": 1.0, "clap": 0.9, "hat": 0.6, "openhat": 0.5, "perc": 0.55, "rim": 0.55,
                        "crash": 0.4, "tom": 0.6, "shaker": 0.35}.get(inst, 0.5)
                pan = {"hat": 0.15, "perc": -0.25, "shaker": 0.3, "rim": -0.15}.get(inst, 0)
                for s, d, p, v, _ in notes:
                    i = int(s * spb * SR + rng.normal(0, 0.003) * SR * (inst not in ("kick",)))
                    i = max(0, i)
                    seg = smp[: max(0, length - i)] * (v / 127) * gain
                    seg = seg * np.array([1 - max(pan, 0), 1 + min(pan, 0)])
                    buf[i: i + len(seg)] += seg
        else:
            cfg = next((t for t in bp.get("tracks", []) if t["name"] == inst), {})
            sound = cfg.get("sound", "pluck")
            smp = None
            if cfg.get("sample"):  # instrument a base de sample (vocal chop, texture jouee...)
                spath, smp = pick_sample(None, cfg["sample"], seed)
                used[inst] = spath or "AUCUN SAMPLE pour '%s' : synthe '%s' utilise" % (cfg["sample"], sound)
            from . import instruments
            sampled = smp is None and cfg.get("synth") is not True and instruments.available(sound)
            if sampled:
                used[inst] = "echantillon FL : %s" % sound
            last = None
            for s, d, p, v, slide in sorted(notes):
                i = int(s * spb * SR)
                p = p + float(cfg.get("detune", 0)) / 100.0  # desaccordage leger (sons "malades", inquietants)
                if smp is not None:
                    y = pitched_sample(smp, p, d * spb, v, int(cfg.get("root", 60)))
                elif sampled:  # vrai instrument echantillonne des packs FL (prioritaire sur le synthe)
                    y = instruments.render(sound, p, d * spb, v)
                else:
                    y = synth(sound, p, d * spb, v, glide_from=last if slide else None)
                seg = y[: max(0, length - i)]
                buf[i: i + len(seg)] += seg
                last = p
            if sound in ("pad", "strings", "lead", "epiano", "keys") and cfg.get("chorus", True):
                buf = chorus(buf)
            if sound in ("pad", "strings", "bell", "musicbox", "pluck", "lead", "keys", "epiano", "piano", "arp",
                         "guitar", "flute") and cfg.get("reverb", 0.25):
                wet = signal.fftconvolve(buf, reverb_ir(2.2 if sound in ("pad", "strings") else 1.5), axes=0)[:length]
                buf = buf + wet * float(cfg.get("reverb", 0.25))
        if inst in ("snare", "clap"):  # petite piece autour de la snare : moins "sample sec", plus de profondeur
            buf = buf + signal.fftconvolve(buf, reverb_ir(0.7, seed=4), axes=0)[:length] * 0.12
        stems[inst] = buf * 10 ** (float(mixcfg.get(inst, 0)) / 20)
    if bp.get("auto_balance", True):
        auto_balance(stems, bp, mixcfg)
    if bp.get("element_balance"):
        element_balance(stems, bp, bp["element_balance"])
    # sidechain : les pistes tenues respirent avec le kick
    if bp.get("sidechain", True) and "kick" in ev:
        duck = np.ones(length)
        for s, *_ in ev["kick"]:
            i = int(s * spb * SR)
            n = min(int(0.18 * SR), length - i)
            if n > 0:
                duck[i:i + n] = np.minimum(duck[i:i + n], 1 - 0.6 * np.exp(-np.arange(n) / (0.06 * SR)))
        for k in stems:
            cfg = next((t for t in bp.get("tracks", []) if t["name"] == k), {})
            if cfg.get("sound") in ("pad", "strings", "keys", "arp", "pluck"):
                stems[k] = stems[k] * duck[:, None]
    tex = bp.get("texture")
    if tex:
        stems["texture"] = texture(tex.get("type", "vinyl"), length, float(tex.get("level_db", -30)))
    mix = sum(stems.values()) if stems else np.zeros((length, 2))
    mix = signal.sosfilt(signal.butter(2, 28, "high", fs=SR, output="sos"), mix, axis=0)
    if bp.get("master"):
        mix = master_color(mix, bp["master"])
    if bp.get("match_bands"):  # equilibre spectral cale sur la reference analysee
        mix, bp["_match_eq_applied"] = match_spectrum(mix, bp["match_bands"])
    if bp.get("match_side_db") is not None:  # largeur stereo calee sur la reference (rapport cotes/centre)
        mid, side = (mix[:, 0] + mix[:, 1]) / 2, (mix[:, 0] - mix[:, 1]) / 2
        cur = 20 * np.log10((np.sqrt(np.mean(side ** 2)) + 1e-9) / (np.sqrt(np.mean(mid ** 2)) + 1e-9))
        k = float(np.clip(10 ** ((float(bp["match_side_db"]) - cur) / 20), 0.5, 2.5))
        lo = signal.sosfilt(signal.butter(2, 150, "low", fs=SR, output="sos"), side)  # basses gardees au centre
        side = lo + (side - lo) * k
        mix = np.stack([mid + side, mid - side], 1)
        bp["_width_factor"] = round(k, 2)
    mix = master(mix, float(bp.get("target_lufs", -10)))
    return mix, stems, used


def limiter(x, ceiling_db=-1.0, lookahead_ms=5.0, release_ms=80.0):
    """Limiteur a anticipation : le gain baisse AVANT la crete puis remonte doucement (pas de distorsion
    de saturation). Plafond en true peak (sur-echantillonnage x4)."""
    from scipy.ndimage import maximum_filter1d
    ceil = 10 ** (ceiling_db / 20)
    la = int(lookahead_ms * SR / 1000)
    env = maximum_filter1d(np.abs(x).max(1), size=2 * la + 1)
    gain = np.minimum(1.0, ceil / (env + 1e-12))
    # relache : le gain remonte avec une constante de temps release_ms (filtre a 1 pole sur la remontee)
    a = np.exp(-1.0 / (release_ms * SR / 1000))
    g_db = 20 * np.log10(gain)
    sm = signal.lfilter([1 - a], [1, -a], g_db)
    g = 10 ** (np.minimum(g_db, sm) / 20)
    y = x * g[:, None]
    tp = np.abs(signal.resample_poly(y, 4, 1, axis=0)).max()
    if tp > ceil:
        y *= ceil / tp * 0.995
    return y, float(-np.percentile(np.minimum(g_db, sm), 1))


def glue(x, ratio=2.0, attack_ms=15.0, release_ms=150.0, depth_db=4.0):
    """Compression de bus douce (RMS, lente) : resserre la dynamique de ~depth_db sans toucher au timbre."""
    rms = np.sqrt(signal.lfilter([1 - np.exp(-1 / (0.01 * SR))], [1, -np.exp(-1 / (0.01 * SR))], (x ** 2).mean(1)) + 1e-12)
    lvl = 20 * np.log10(rms)
    thr = np.percentile(lvl[lvl > lvl.max() - 40], 90) - depth_db  # seuil : sous les passages forts
    over = np.maximum(0.0, lvl - thr)
    gr = over * (1 - 1 / ratio)
    a_att, a_rel = np.exp(-1 / (attack_ms * SR / 1000)), np.exp(-1 / (release_ms * SR / 1000))
    sm = np.empty_like(gr)
    g = 0.0
    for i in range(0, len(gr), 64):  # lissage attaque/relache par blocs de 64 echantillons (rapide en Python)
        target = gr[i:i + 64].max()
        coef = a_att ** 64 if target > g else a_rel ** 64
        g = target + (g - target) * coef
        sm[i:i + 64] = g
    return x * (10 ** (-sm / 20))[:, None]


# niveaux cibles (dB RMS sur les passages ou la piste joue), relatifs au kick : un equilibre de mix "pro" de base
BALANCE = {"kick": 0, "bass": -1, "snare": -2, "clap": -4, "tom": -8, "hat": -11, "perc": -12, "rim": -12,
           "openhat": -13, "shaker": -14, "crash": -16, "riser": -14, "lead": -5, "chords": -8, "pad": -11}


def _active_db(x):
    fr = int(0.05 * SR)
    n = len(x) // fr
    if not n:
        return None
    e = (x[: n * fr] ** 2).mean(1).reshape(n, fr).mean(1)
    db = 10 * np.log10(e + 1e-12)
    act = db[db > db.max() - 30]
    return float(10 * np.log10(np.mean(10 ** (act / 10)))) if len(act) else None


def auto_balance(stems, bp, mixcfg):
    """Place chaque piste a son niveau cible selon son role ; les reglages `mix` du plan s'ajoutent par-dessus."""
    roles = {}
    for t in bp.get("tracks", []):
        r = t.get("role", "melody")
        snd = t.get("sound", "")
        roles[t["name"]] = "bass" if r == "bass" else ("pad" if snd in ("pad", "strings", "choir", "choir_ooh", "pad_fantasy")
                                                     else "chords" if r == "chords" else "lead")
    levels = {k: _active_db(v) for k, v in stems.items() if k != "texture"}
    ref_name = "kick" if levels.get("kick") is not None else max((k for k in levels if levels[k] is not None),
                                                                  key=lambda k: levels[k], default=None)
    if ref_name is None:
        return
    ref = levels[ref_name] - float(mixcfg.get(ref_name, 0)) - BALANCE.get(roles.get(ref_name, ref_name), 0)
    for k, lv in levels.items():
        if lv is None:
            continue
        role = roles.get(k, k)
        if role not in BALANCE:
            continue
        m = float(mixcfg.get(k, 0))
        g = float(np.clip(ref + BALANCE[role] + m - lv, -18, 18))
        stems[k] = stems[k] * 10 ** (g / 20)


def element_balance(stems, bp, target):
    """Reprend les proportions batterie / basse / musique de la reference (dB relatifs a la batterie)."""
    bass = {t["name"] for t in bp.get("tracks", []) if t.get("role") == "bass"}
    groups = {"drums": [k for k in stems if k in GM_DRUM], "bass": [k for k in stems if k in bass],
              "music": [k for k in stems if k not in GM_DRUM and k not in bass and k != "texture"]}
    lv = {g: _active_db(sum(stems[k] for k in ks)) if ks else None for g, ks in groups.items()}
    if lv["drums"] is None:
        return
    for g in ("bass", "music"):
        if lv.get(g) is None or target.get(g) is None:
            continue
        gain = float(np.clip((lv["drums"] + target[g] - target.get("drums", 0)) - lv[g], -12, 12))
        for k in groups[g]:
            stems[k] = stems[k] * 10 ** (gain / 20)


def master(x, target_lufs, max_reduction_db=6.0):
    """Sonie visee SANS ecraser : si la cible demande plus de `max_reduction_db` de limitation, on vise moins fort."""
    from .audio import loudness
    x = glue(x)
    # soft clip des seules cretes (0.3 % des echantillons, transitoires de kick/snare de quelques ms) :
    # inaudible, contrairement a une saturation de tout le mix, et libere ~4 dB pour le limiteur
    ref = np.percentile(np.abs(x), 99.7) + 1e-9
    x = x / ref * 0.85
    knee = 0.85
    mag = np.abs(x)
    over = mag > knee
    x[over] = np.sign(x[over]) * (knee + (1 - knee) * np.tanh((mag[over] - knee) / (1 - knee)))
    lufs, _, _ = loudness(x, SR)
    if lufs is None:
        return x
    gain_db = target_lufs - lufs
    for _ in range(6):
        y, gr = limiter(x * 10 ** (gain_db / 20))
        if gr <= max_reduction_db:
            return y
        gain_db -= gr - max_reduction_db  # trop de limitation : on recule d'autant
    return y


def write_midi(bp, ev, markers, path):
    mf = mido.MidiFile(ticks_per_beat=96)
    meta = mido.MidiTrack()
    mf.tracks.append(meta)
    meta.append(mido.MetaMessage("track_name", name=bp.get("name", "Sillon")))
    meta.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(float(bp.get("bpm", 140)))))
    last = 0
    for t, name in markers:
        tick = int(t * 96)
        meta.append(mido.MetaMessage("marker", text=name, time=tick - last))
        last = tick
    for inst, notes in ev.items():
        if inst in ("riser",):
            continue
        tr = mido.MidiTrack()
        mf.tracks.append(tr)
        tr.append(mido.MetaMessage("track_name", name=inst.capitalize() if inst in GM_DRUM else inst))
        ch = 9 if inst in GM_DRUM else 0
        msgs = []
        for s, d, p, v, _ in notes:
            p, v = min(127, max(0, int(p))), min(127, max(1, int(v)))  # le plan vient de l'IA : on borne
            msgs.append((int(round(s * 96)), 1, mido.Message("note_on", channel=ch, note=p, velocity=v)))
            msgs.append((int(round((s + d) * 96)), 0, mido.Message("note_off", channel=ch, note=p, velocity=0)))
        now = 0
        for tick, _, m in sorted(msgs, key=lambda e: (e[0], e[1])):
            tr.append(m.copy(time=max(0, tick - now)))
            now = max(now, tick)
    mf.save(str(path))


def produce(bp):
    """Point d'entree : renvoie un resume et les chemins des fichiers produits."""
    import soundfile as sf
    name = re.sub(r"[^\w\- ]", "_", bp.get("name", "Prod Sillon"))[:50]
    folder = OUT / name
    (folder / "stems").mkdir(parents=True, exist_ok=True)
    ev, markers, bars = expand(bp)
    mix, stems, used = render(bp, ev, bars)
    sf.write(str(folder / "preview.wav"), mix.astype(np.float32), SR)
    # le morceau complet en WAV 24 bits, nomme comme la prod : a glisser directement dans la playlist FL
    sf.write(str(folder / (name + ".wav")), mix, SR, subtype="PCM_24")
    for k, v in stems.items():
        peak = np.abs(v).max()
        sf.write(str(folder / "stems" / ("%s.wav" % k)), (v / max(peak, 1.0)).astype(np.float32), SR)
    write_midi(bp, ev, markers, folder / (name + ".mid"))
    (folder / "plan.json").write_text(json.dumps(bp, ensure_ascii=False, indent=1), "utf-8")
    return {"folder": str(folder), "preview": str(folder / "preview.wav"), "wav": str(folder / (name + ".wav")),
            "midi": str(folder / (name + ".mid")),
            "stems": sorted(str(p) for p in (folder / "stems").glob("*.wav")), "bars": bars,
            "duration_s": round(bars * 4 * 60 / float(bp.get("bpm", 140)), 1),
            "sections": [m[1] for m in markers], "samples_used": used,
            "tracks": {k: len(v) for k, v in ev.items()}}


def render_midi(path, name=None, sounds=None, bpm=None):
    """N'importe quel fichier MIDI -> WAV (instruments echantillonnes FL + kit). `sounds` = {piste: son}."""
    mf = mido.MidiFile(str(path))
    tempo = next((m.tempo for t in mf.tracks for m in t if m.type == "set_tempo"), mido.bpm2tempo(120))
    bpm = bpm or round(mido.tempo2bpm(tempo), 2)
    tpb = mf.ticks_per_beat
    tracks, drums, total = [], {}, 0.0
    for i, t in enumerate(mf.tracks):
        tname = next((m.name for m in t if m.type == "track_name"), "Piste %d" % i)
        now, on, notes, ch = 0, {}, [], None
        for m in t:
            now += m.time
            if m.type == "note_on" and m.velocity > 0:
                on[(m.channel, m.note)] = (now, m.velocity)
                ch = m.channel
            elif m.type in ("note_off", "note_on") and (m.channel, m.note) in on:
                st, v = on.pop((m.channel, m.note))
                notes.append({"pitch": m.note, "start": st / tpb, "length": max(0.125, (now - st) / tpb), "velocity": v})
        if not notes:
            continue
        total = max(total, max(n["start"] + n["length"] for n in notes))
        low = tname.lower()
        if ch == 9 or any(k in low for k in ("kick", "snare", "clap", "hat", "drum", "perc")):
            for n in notes:
                role = {36: "kick", 35: "kick", 38: "snare", 40: "snare", 39: "clap", 42: "hat", 44: "hat", 46: "openhat",
                        49: "crash"}.get(n["pitch"], "kick" if "kick" in low else "snare" if "snare" in low else
                                         "clap" if "clap" in low else "hat" if "hat" in low else "perc")
                drums.setdefault(role, []).append(n["start"])
            continue
        avg = sum(n["pitch"] for n in notes) / len(notes)
        snd = (sounds or {}).get(tname) or ("808" if avg < 50 else "piano" if avg < 72 else "bell")
        tracks.append({"name": tname, "sound": snd, "role": "bass" if snd in ("808", "sub", "realbass") else "melody",
                       "notes": notes})
    bars = max(1, int(np.ceil(total / 4)))
    for tr in tracks:
        tr["loop_bars"] = bars
    pats = {r: "".join("x" if any(abs(x - k * 0.25) < 0.06 for x in xs) else "." for k in range(bars * 16))
            for r, xs in drums.items()}
    plan = {"name": name or pathlib.Path(str(path)).stem, "bpm": bpm, "seed": 1, "humanize": 0, "target_lufs": -10,
            "sidechain": False, "drums": {"patterns": {"midi": pats}, "crash": False, "riser": False, "variation": False},
            "tracks": tracks, "sections": [{"name": "MIDI", "bars": bars, "drums": "midi" if pats else None,
                                            "play": [t["name"] for t in tracks], "fill": False}]}
    return produce(plan)
