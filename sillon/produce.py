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
        _index = [p for p in PACKS.rglob("*") if p.suffix.lower() in (".wav", ".ogg", ".flac", ".aif", ".aiff")] if PACKS.exists() else []
    return _index


def _role_ok(p, role):
    low, stem = str(p).lower(), p.stem.lower()
    in_dir = any(("\\%s\\" % d.lower()) in low for d in ROLE_DIRS.get(role, [role]))
    named = role in stem or (role == "hat" and re.search(r"\bch\b|hihat|hi hat|hat", stem)) or \
        (role == "openhat" and re.search(r"\boh\b|open", stem))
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


def synth(sound, pitch, dur, vel, glide_from=None):
    """Renvoie un signal stereo pour une note."""
    tail = {"pad": 0.6, "strings": 0.8, "keys": 0.5, "bell": 1.2, "pluck": 0.4, "808": 0.08, "sub": 0.05,
            "lead": 0.2, "arp": 0.25}.get(sound, 0.3)
    n = int((dur + tail) * SR)
    t = np.arange(n) / SR
    f = hz(pitch)
    a = vel / 127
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
        y = (saw(f, t, -9) + saw(f, t, 9) + 0.6 * saw(f, t, 0) + 0.4 * saw(f / 2, t))
        y = lowpass(y, 2200 if sound == "pad" else 3200)
        e = env_adsr(n, 0.25 if sound == "pad" else 0.45, 1.0, 0.8, tail / 2, dur)
        l, r = y * e, lowpass(saw(f, t, 13) + saw(f, t, -4), 2200) * e
        return np.stack([l, 0.5 * (l + r)], 1) * a * 0.18
    if sound == "keys":
        y = sum(np.sin(2 * np.pi * f * k * t) * np.exp(-t * (1.5 + 1.2 * k)) / k ** 1.3 for k in range(1, 7))
        y *= env_adsr(n, 0.003, 9, 1, 0.12, dur)
        return np.stack([y, y], 1) * a * 0.35
    if sound in ("pluck", "arp"):
        y = saw(f, t, 5) + saw(f, t, -5)
        y = lowpass(y * np.exp(-t * 7), 1800 + 3000 * a)
        y *= env_adsr(n, 0.002, 9, 1, 0.08, dur)
        return np.stack([y, y * 0.92], 1) * a * 0.3
    if sound == "bell":
        y = np.sin(2 * np.pi * f * t + 3.5 * np.exp(-t * 3) * np.sin(2 * np.pi * f * 3.5 * t)) * np.exp(-t * 2.2)
        y *= env_adsr(n, 0.002, 9, 1, 0.3, dur + 0.6)
        return np.stack([y, y], 1) * a * 0.35
    # lead
    vib = 1 + 0.004 * np.sin(2 * np.pi * 5.5 * t) * np.minimum(t / 0.3, 1)
    y = 0.6 * saw(f * vib, t) + 0.4 * np.sign(np.sin(2 * np.pi * f * vib * t))
    y = lowpass(y, 3800) * env_adsr(n, 0.01, 0.4, 0.75, 0.15, dur)
    return np.stack([y, y], 1) * a * 0.2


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
    """lofi (0..1) : filtre + reduction de bits + saturation ; width (0..2) : largeur stereo ; warmth (0..1)."""
    lofi = float(cfg.get("lofi", 0))
    if lofi > 0:
        x = np.stack([lowpass(x[:, c], 16000 - 9000 * lofi) for c in range(2)], 1)
        bits = 16 - 6 * lofi
        q = 2 ** bits
        x = np.round(x * q) / q
    if cfg.get("warmth"):
        d = 1 + 3 * float(cfg["warmth"])
        x = np.tanh(x * d) / np.tanh(d)
    if cfg.get("width") is not None:
        mid, side = (x[:, 0] + x[:, 1]) / 2, (x[:, 0] - x[:, 1]) / 2
        side = side * float(cfg["width"])
        x = np.stack([mid + side, mid - side], 1)
    return x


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

    def sw(step16):  # swing des 16e impaires
        return step16 * 0.25 + (swing * 0.25 if step16 % 2 == 1 else 0)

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
    return ev, markers, bar


def auto_melody(key_pc, minor, prog, cfg, rng, chords_per_bar):
    """Motif de 2 mesures sur les notes des accords + notes de passage, repete et varie sur `loop_bars`."""
    lb = int(cfg.get("loop_bars", 4))
    octave = cfg.get("octave", 5)
    scale = scale_pcs(key_pc, minor)
    density = cfg.get("density", 0.5)
    cells = [[1, 1, 1, 1], [1.5, 0.5, 1, 1], [0.5, 0.5, 1, 2], [0.75, 0.75, 0.5, 2], [1, 0.5, 0.5, 2],
             [0.5, 0.5, 0.5, 0.5, 2]] if density >= 0.5 else [[2, 2], [1.5, 0.5, 2], [3, 1], [1, 1, 2]]
    motif = [rng.choice(cells), rng.choice(cells)]
    notes, prev = [], 12 * (octave + 1) + key_pc
    for b in range(lb):
        cell = motif[b % 2] if b < lb - 1 else rng.choice([[2, 2], [1, 3], [4]])
        idx = (b * chords_per_bar) % len(prog)
        root, iv = chord_notes(prog[idx], key_pc, minor)
        tones = [(root + i) % 12 for i in iv]
        t = 0.0
        for k, d in enumerate(cell):
            strong = t in (0, 2)
            cands = [p for p in range(prev - 7, prev + 8) if p % 12 in (tones if strong or k == len(cell) - 1 else scale)]
            if b == lb - 1 and k == len(cell) - 1:
                cands = [p for p in range(prev - 7, prev + 8) if p % 12 == key_pc] or cands
            p = min(cands, key=lambda q: abs(q - prev) + rng.random() * 3)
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
            last = None
            for s, d, p, v, slide in sorted(notes):
                i = int(s * spb * SR)
                if smp is not None:
                    y = pitched_sample(smp, p, d * spb, v, int(cfg.get("root", 60)))
                else:
                    y = synth(sound, p, d * spb, v, glide_from=last if slide else None)
                seg = y[: max(0, length - i)]
                buf[i: i + len(seg)] += seg
                last = p
            if sound in ("pad", "strings", "bell", "pluck", "lead", "keys", "arp") and cfg.get("reverb", 0.25):
                wet = signal.fftconvolve(buf, reverb_ir(2.2 if sound in ("pad", "strings") else 1.5), axes=0)[:length]
                buf = buf + wet * float(cfg.get("reverb", 0.25))
        stems[inst] = buf * 10 ** (float(mixcfg.get(inst, 0)) / 20)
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
    mix = master(mix, float(bp.get("target_lufs", -10)))
    return mix, stems, used


def master(x, target_lufs):
    from .audio import loudness
    lufs, _, _ = loudness(x, SR)
    if lufs is not None:
        x = x * 10 ** ((target_lufs - lufs) / 20)
    # limiteur doux : saturation tanh au-dessus de -1 dBFS
    ceil = 10 ** (-1 / 20)
    return np.tanh(x / ceil) * ceil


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
