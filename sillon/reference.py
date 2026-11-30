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
    meta = folder / (key + ".title")
    if out.exists():
        return out, (meta.read_text("utf-8") if meta.exists() else None)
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
    title = (r.stdout.strip().splitlines() or [None])[-1]
    if title:
        meta.write_text(title, "utf-8")
    return out, title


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


def relative_fix(key, bars, C, f, S):
    """Majeur et relatif mineur ont les MEMES notes : on tranche avec les accords joues (quel accord de tonique
    revient le plus) et la basse (sur quelle note elle se pose). Sans ca, une prod sombre en Si mineur est lue
    'Re majeur' et la composition devient joyeuse."""
    t = NOTES.index(key["tonic"])
    if key["mode"] == "majeur":
        maj, mino = NOTES[t], NOTES[(t + 9) % 12] + "m"
    else:
        mino, maj = NOTES[t] + "m", NOTES[(t + 3) % 12]
    chords = [c for b in bars for c in b["chords"]]
    c_min, c_maj = chords.count(mino), chords.count(maj)
    # basse : energie 40-160 Hz par classe de hauteur
    sel = (f > 40) & (f < 160)
    pcs = np.round(69 + 12 * np.log2(f[sel] / 440)).astype(int) % 12
    lowE = np.array([S[sel][pcs == k].sum() for k in range(12)])
    b_min, b_maj = lowE[NOTES.index(mino[:-1])], lowE[NOTES.index(maj)]
    score_min = c_min - c_maj + (1.5 if b_min > b_maj * 1.15 else -1.5 if b_maj > b_min * 1.15 else 0)
    out = dict(key)
    if score_min > 0:
        out.update(tonic=mino[:-1], mode="mineur", name=mino)
    elif score_min < 0:
        out.update(tonic=maj, mode="majeur", name=maj)
    out["relative_check"] = {"accords_%s" % mino: c_min, "accords_%s" % maj: c_maj, "basse_favorise": mino if b_min > b_maj else maj}
    return out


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


def groove_template(env, beats, period, n_bars):
    """Micro-timing : decalage moyen (en fraction de double-croche) de chaque pas 0-15, la ou il y a un coup.
    C'est le 'feel' du morceau (snare en retard, hats pousses, swing...)."""
    sums, counts = np.zeros(16), np.zeros(16)
    thr = np.percentile(env, 85)
    q = period / 4
    for b in range(min(n_bars, len(beats) // 4)):
        for s in range(16):
            center = beats[b * 4] + s * q
            lo, hi = int(center - q * 0.45), int(center + q * 0.45)
            if lo < 0 or hi >= len(env):
                continue
            seg = env[lo:hi + 1]
            k = int(np.argmax(seg))
            if seg[k] > thr:
                sums[s] += (lo + k - center) / q
                counts[s] += 1
    g = np.where(counts >= 3, sums / np.maximum(counts, 1), 0.0)
    g = g - np.median(g[counts >= 3]) if (counts >= 3).any() else g  # on retire un decalage global (latence)
    return [round(float(np.clip(x, -0.35, 0.35)), 3) for x in g]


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
        "key": relative_fix(key, bars, C, f, S), "bars": n_bars, "time_signature": "4/4 (suppose)",
        "swing": swing_amount(bands["hats"], beats, period),
        "groove": groove_template(env, beats, period, n_bars),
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


# ---------------------------------------------------------------- transcription (pour refaire un morceau)
def _notes_from_steps(pitches, step_beats, min_len=1):
    """[(pas, midi|None)] -> notes fusionnees {pitch, start, length} en temps."""
    notes, cur = [], None
    for i, p in enumerate(pitches):
        if cur and p is not None and abs(p - cur["pitch"]) < 0.6:
            cur["length"] += step_beats
            continue
        if cur and cur["length"] >= min_len * step_beats:
            notes.append(cur)
        cur = {"pitch": int(round(p)), "start": round(i * step_beats, 3), "length": step_beats, "velocity": 100} if p is not None else None
    if cur and cur["length"] >= min_len * step_beats:
        notes.append(cur)
    return notes


def _step_pitch(seg, fmin, fmax, min_clarity=0.6):
    from .audio import pitch_track
    if len(seg) < 600 or np.sqrt(np.mean(seg ** 2)) < 1e-4:
        return None
    tr = [m for m, c in pitch_track(seg, SR, fmin, fmax) if np.isfinite(m) and c >= min_clarity]
    return float(np.median(tr)) if len(tr) >= 1 else None


def _mono(path):
    x, sr = audio.load(path)
    return signal.resample_poly(x.mean(1), SR, sr) if sr != SR else x.mean(1)


def transcribe(path, start_bar=None, bars=8, title=None, stems=None):
    """Releve bar par bar : basse/808, melodie principale, accords, batterie. Avec `stems` (separation Demucs :
    vocals/drums/bass/other), chaque element est releve sur SA piste : bien plus fiable que sur le mix."""
    y = _mono(path)
    if stems:  # tempo et batterie sur la batterie seule
        y_drums, y_bass, y_other = _mono(stems["drums"]), _mono(stems["bass"]), _mono(stems["other"])
        n = min(len(y), len(y_drums), len(y_bass), len(y_other))
        y_full, y = y[:n], y_drums[:n]
    else:
        y_full = y
    f, S = stft(y)
    from scipy.ndimage import median_filter as mf
    H, P = mf(S, size=(1, 17)), mf(S, size=(17, 1))
    Pm = S * (P ** 2 / (P ** 2 + H ** 2 + 1e-12))
    bands = {"kick": flux(Pm, (f >= 30) & (f < 150)), "snare": flux(Pm, (f >= 1500) & (f < 5000)), "hats": flux(Pm, f >= 7000)}
    nz = lambda e: e / (np.percentile(e, 99) + 1e-9)
    bands["snare"] = np.maximum(0, nz(bands["snare"]) - 0.7 * nz(bands["kick"]))
    env = nz(bands["kick"]) + nz(bands["snare"]) + 0.3 * nz(flux(S, slice(None)))
    bpm, beats, period = tempo_and_beats(env)
    kick = bands["kick"]
    off = int(np.argmax([kick[np.round(beats[o::4]).astype(int)].sum() for o in range(4)]))
    beats = beats[off:]
    n_bars = max(1, len(beats) // 4 - 1)
    rms = np.sqrt((S ** 2).sum(0))
    if start_bar is None:  # premier passage "plein" (refrain/drop) : souvent le coeur du morceau
        e = np.array([rms[int(beats[b * 4]):int(beats[b * 4 + 4])].mean() for b in range(n_bars)])
        full = np.where(e > 0.75 * e.max())[0]
        start_bar = int(full[0]) if len(full) else 0
    start_bar = max(0, min(int(start_bar), n_bars - 1))
    bars = max(1, min(int(bars), n_bars - start_bar))
    # signaux separes : grave (basse/808) et partie harmonique filtree (melodie)
    low = signal.sosfilt(signal.butter(4, 260, "low", fs=SR, output="sos"), y_bass if stems else y_full)
    mel = signal.sosfilt(signal.butter(4, [200, 3000], "bandpass", fs=SR, output="sos"), y_other if stems else y_full)
    fps_to_s = HOP / SR
    step_s = period * fps_to_s / 4
    t0 = beats[start_bar * 4] * fps_to_s
    bass_p, mel_p, drums = [], [], {"kick": [], "snare": [], "hats": []}
    for k in range(bars * 16):
        a = int((t0 + k * step_s) * SR)
        b = int((t0 + (k + 1) * step_s) * SR)
        seg_l = low[a:b + int(0.05 * SR)]
        bass_p.append(_step_pitch(seg_l, 30, 250, 0.7))
        mel_p.append(_step_pitch(mel[a:b], 200, 1400, 0.75))
    for name, e in bands.items():
        e = nz(e)
        rows = []
        for bb in range(bars):
            row = ""
            vals = []
            for s in range(16):
                pos = beats[(start_bar + bb) * 4] + s * period / 4
                i = int(round(pos))
                vals.append(e[max(0, i - 1):i + 2].max() if i + 2 < len(e) else 0)
            m = max(vals) or 1
            row = "".join("x" if v > 0.5 * m and v > np.median(vals) * 1.8 else "." for v in vals)
            rows.append(row)
        drums[name] = rows
    fh, Sh = stft(y_other + 0.5 * y_bass) if stems else (f, S)  # harmonie sans batterie ni voix
    C = chroma(Sh, fh)
    chords = []
    for bb in range(bars):
        a = int(beats[(start_bar + bb) * 4]); z = int(beats[(start_bar + bb) * 4 + 4])
        h = (a + z) // 2
        chords.append([chord_of(C[:, a:h].sum(1)), chord_of(C[:, h:z].sum(1))])
    # basse : on enleve les octaves aberrantes (sub tres grave mal mesure) en ramenant pres de la mediane
    vals = [p for p in bass_p if p is not None]
    if vals:
        med = np.median(vals)
        bass_p = [None if p is None else p + 12 * round((med - p) / 12) for p in bass_p]
    engine = "maison"
    poly = None
    from . import notes as nt
    if stems and nt.available():  # releve polyphonique (Basic Pitch) : notes exactes, accords lus sur les notes jouees
        try:
            ev_o = nt.detect(stems["other"])
            ev_b = nt.detect(stems["bass"], onset=0.4, frame=0.25)
            n_steps = bars * 16
            grid = nt.to_grid(ev_o, t0, step_s, n_steps, 48, 100)
            mel_p = nt.skyline(nt.to_grid(ev_o, t0, step_s, n_steps, 55, 100))
            bass_notes_bp = nt.notes_in(ev_b, t0, step_s, n_steps, 20, 62)
            poly = nt.notes_in(ev_o, t0, step_s, n_steps, 36, 100)
            chords = []
            for bb in range(bars):
                row = []
                for half in (0, 8):
                    v = np.zeros(12)
                    for k in range(bb * 16 + half, bb * 16 + half + 8):
                        for pch in grid[k]:
                            v[pch % 12] += 1
                    row.append(chord_of(v) if v.any() else "N")
                chords.append(row)
            engine = "basic-pitch"
        except Exception as e:  # le releve maison reste disponible
            engine = "maison (basic-pitch : %s)" % str(e)[:120]
            bass_notes_bp = None
    else:
        bass_notes_bp = None
    # tonalite : chroma + notes de basse ponderees par leur duree (la basse revient sur la tonique)
    bass_notes = bass_notes_bp if bass_notes_bp else _notes_from_steps(bass_p, 0.25)
    bh = np.zeros(12)
    for n_ in bass_notes:
        bh[n_["pitch"] % 12] += n_["length"]
    cvec = C.sum(1)
    if bh.sum():
        cvec = cvec / (cvec.sum() + 1e-9) + 1.5 * bh / bh.sum()
    return {"title": title, "bpm": bpm, "key": key_of(cvec), "start_bar": start_bar, "bars": bars,
            "separated": bool(stems), "note_engine": engine,
            "all_notes_instruments": poly,
            "bass_notes": bass_notes, "melody_notes": _notes_from_steps(mel_p, 0.25, 2),
            "chords_per_half_bar": chords, "drums_per_bar": drums,
            "note": "Releve automatique a partir du mix : la basse et l'accord sont fiables, la melodie est une "
                    "estimation de la ligne principale (polyphonie, voix et effets la brouillent). Les temps sont en "
                    "beats depuis le debut du passage releve. Corrige a l'oreille/a la theorie si besoin."}
