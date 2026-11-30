"""Releve de morceau v2 : precis et coherent.

1. Separation 6 pistes (voix, batterie, basse, piano, guitare, autres).
2. Dans l'environnement Python 3.11 (librosa + Basic Pitch), en un seul passage :
   - suivi des temps (librosa) sur la batterie seule -> grille qui suit le tempo reel ;
   - instants des coups de batterie (pour eliminer leurs "fausses notes" dans les autres pistes) ;
   - notes de chaque piste harmonique, separement.
3. Ici : calage de chaque note sur la grille LOCALE (16e entre deux temps reels), nettoyage (fuite de batterie,
   notes parasites, hors tonalite), basse monophonique, accords symbolises par demi-mesure, melodie = ligne haute
   de la piste melodique principale, batterie mesure par mesure.
"""
import json
import subprocess

import numpy as np

from . import notes as nt

SCRIPT = r'''
import json, sys
import numpy as np, librosa
job = json.loads(sys.argv[1])
out = {}
y, sr = librosa.load(job["drums"], sr=22050, mono=True)
tempo, beats = librosa.beat.beat_track(y=y, sr=sr, units="time", start_bpm=job.get("bpm_hint", 120), tightness=200)
out["tempo"] = float(np.atleast_1d(tempo)[0]); out["beats"] = [float(b) for b in beats]
onset_env = librosa.onset.onset_strength(y=y, sr=sr)
on = librosa.onset.onset_detect(onset_envelope=onset_env, sr=sr, units="time", backtrack=False)
out["drum_onsets"] = [float(t) for t in on]
# coups par bande (kick < 150 Hz, snare 1.5-5 kHz, hats > 7 kHz) avec leur force
S = np.abs(librosa.stft(y, n_fft=2048, hop_length=512))
f = librosa.fft_frequencies(sr=sr, n_fft=2048)
times = librosa.frames_to_time(np.arange(S.shape[1]), sr=sr, hop_length=512)
for name, lo, hi in (("kick", 30, 150), ("snare", 1500, 5000), ("hats", 7000, 11000)):
    band = librosa.onset.onset_strength(S=librosa.amplitude_to_db(S[(f >= lo) & (f < hi)]), sr=sr)
    pk = librosa.util.peak_pick(band, pre_max=3, post_max=3, pre_avg=5, post_avg=5, delta=np.percentile(band, 90) * 0.5, wait=2)
    out[name] = [[float(times[i]), float(band[i] / (band.max() + 1e-9))] for i in pk]
from basic_pitch.inference import predict
from basic_pitch import ICASSP_2022_MODEL_PATH
notes = {}
for stem, path in job["stems"].items():
    onset, frame = (0.4, 0.25) if stem == "bass" else (0.55, 0.3)
    _, _, ev = predict(path, ICASSP_2022_MODEL_PATH, onset_threshold=onset, frame_threshold=frame, minimum_note_length=70)
    notes[stem] = [[float(s), float(e), int(p), float(a)] for s, e, p, a, *_ in ev]
out["notes"] = notes
print("JSON" + json.dumps(out))
'''

MAJ = [0, 2, 4, 5, 7, 9, 11]
MIN = [0, 2, 3, 5, 7, 8, 10, 11]  # mineur naturel + sensible (harmonique)
CHORDS = {"": [0, 4, 7], "m": [0, 3, 7], "dim": [0, 3, 6], "sus4": [0, 5, 7], "maj7": [0, 4, 7, 11], "m7": [0, 3, 7, 10],
          "7": [0, 4, 7, 10]}
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def analyze(drums, stems, bpm_hint=None, timeout=1800):
    if not nt.available():
        raise RuntimeError("environnement Basic Pitch/librosa absent")
    job = {"drums": drums, "stems": stems, "bpm_hint": bpm_hint or 120}
    r = subprocess.run([str(nt.PY), "-c", SCRIPT, json.dumps(job)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    line = next((l for l in r.stdout.splitlines() if l.startswith("JSON")), None)
    if r.returncode != 0 or not line:
        raise RuntimeError("analyse echouee : " + (r.stderr or r.stdout)[-500:])
    return json.loads(line[4:])


def beat_grid(beats, bpm_hint=None):
    """Temps reels -> grille de 16e qui suit le tempo (4 subdivisions entre deux temps). Corrige le demi/double tempo."""
    b = np.array(beats)
    if len(b) < 8:
        raise RuntimeError("pas assez de temps detectes")
    ibi = np.median(np.diff(b))
    bpm = 60 / ibi
    if bpm_hint:  # librosa se trompe parfois d'un facteur 2 : on se cale sur l'estimation globale
        if abs(bpm * 2 - bpm_hint) < abs(bpm - bpm_hint) * 0.5:
            b = np.sort(np.concatenate([b, (b[:-1] + b[1:]) / 2]))
        elif abs(bpm / 2 - bpm_hint) < abs(bpm - bpm_hint) * 0.5:
            b = b[::2]
    grid = []
    for i in range(len(b) - 1):
        grid += list(np.linspace(b[i], b[i + 1], 5)[:4])
    grid.append(b[-1])
    return np.array(grid), b, 60 / np.median(np.diff(b))


def downbeat(beats, kicks, snares):
    """Quel temps (0-3) commence la mesure : kick fort sur le 1, snare sur 2/4 ou 3."""
    def strength(evts, t):
        return max([a for (x, a) in evts if abs(x - t) < 0.06] or [0])
    best, score = 0, -1
    for o in range(4):
        sc = 0
        for i in range(o, len(beats) - 4, 4):
            sc += strength(kicks, beats[i]) + 0.7 * max(strength(snares, beats[i + 1]) + strength(snares, beats[i + 3]),
                                                       1.5 * strength(snares, beats[i + 2]))
        if sc > score:
            best, score = o, sc
    return best


def snap(t, grid):
    i = int(np.searchsorted(grid, t))
    cands = [k for k in (i - 1, i) if 0 <= k < len(grid)]
    return min(cands, key=lambda k: abs(grid[k] - t)) if cands else None


def clean_notes(events, grid, drum_onsets, stem):
    """Notes -> (pas_debut, pas_fin, hauteur, amplitude) calees sur la grille, sans fuite de batterie ni parasites."""
    don = np.array(sorted(drum_onsets)) if drum_onsets else np.array([])
    out = []
    for s, e, p, a in events:
        i, j = snap(s, grid), snap(e, grid)
        if i is None or j is None:
            continue
        j = max(j, i + 1)
        short = (j - i) <= 1
        near_drum = len(don) and np.min(np.abs(don - s)) < 0.03
        if stem != "bass" and short and (near_drum or a < 0.45):
            continue  # fuite de batterie / attaque parasite
        if a < 0.25 and (j - i) <= 2:
            continue
        out.append((i, j, p, a))
    return out


def key_from(notes_by_stem):
    w = np.zeros(12)
    for stem, ns in notes_by_stem.items():
        for i, j, p, a in ns:
            w[p % 12] += (j - i) * a * (2.0 if stem == "bass" else 1.0)
    from .reference import key_of
    return key_of(w), w


def in_scale(p, key):
    tonic = NOTES.index(key["tonic"])
    return (p - tonic) % 12 in (MIN if key["mode"] == "mineur" else MAJ)


def chord_symbol(pc_weights, bass_pc=None):
    if pc_weights.sum() == 0:
        return "N"
    v = pc_weights / pc_weights.sum()
    best = (-9, "N")
    for r in range(12):
        for q, iv in CHORDS.items():
            t = np.zeros(12)
            t[[(r + x) % 12 for x in iv]] = 1
            sc = float(v @ t) - 0.15 * float(v @ (1 - t)) - (0.05 * (len(iv) - 3))
            if bass_pc is not None and bass_pc == r:
                sc += 0.08
            if sc > best[0]:
                best = (sc, NOTES[r] + q)
    return best[1]


def transcribe(path, stems, start_bar=None, bars=8, title=None, bpm_hint=None):
    from . import reference as ref
    from scipy import signal
    harmonic = {k: v for k, v in stems.items() if k in ("bass", "piano", "guitar", "other")}
    a = analyze(stems["drums"], harmonic, bpm_hint)
    # tempo : estimateur maison (precis a 0.02 BPM) sur la batterie seule ; chaque temps est ensuite recale sur le
    # coup de batterie le plus proche (<35 ms) pour suivre les petites variations reelles
    yd = ref._mono(stems["drums"])
    f, S = ref.stft(yd)
    from scipy.ndimage import median_filter as mf
    H, P = mf(S, size=(1, 17)), mf(S, size=(17, 1))
    Pm = S * (P ** 2 / (P ** 2 + H ** 2 + 1e-12))
    nz = lambda e: e / (np.percentile(e, 99) + 1e-9)
    bands = {"kick": ref.flux(Pm, (f >= 30) & (f < 150)), "snare": ref.flux(Pm, (f >= 1500) & (f < 5000)),
             "hats": ref.flux(Pm, f >= 7000)}
    bands["snare"] = np.maximum(0, nz(bands["snare"]) - 0.7 * nz(bands["kick"]))
    env = nz(bands["kick"]) + nz(bands["snare"]) + 0.3 * nz(ref.flux(S, slice(None)))
    bpm, beat_frames, period = ref.tempo_and_beats(env)
    fps = ref.SR / ref.HOP
    beats = np.array(beat_frames) / fps
    on = np.array(sorted(a["drum_onsets"]))
    if len(on):
        adj = []
        for t in beats:
            k = np.argmin(np.abs(on - t))
            adj.append(on[k] if abs(on[k] - t) < 0.035 else t)
        beats = np.maximum.accumulate(np.array(adj))
    grid = []
    for i in range(len(beats) - 1):
        grid += list(np.linspace(beats[i], beats[i + 1], 5)[:4])
    grid = np.array(grid + [beats[-1]])
    kick = bands["kick"]
    off = int(np.argmax([kick[np.clip(np.round(beats[o::4] * fps).astype(int), 0, len(kick) - 1)].sum() for o in range(4)]))
    n_bars_total = (len(beats) - off) // 4 - 1
    cleaned = {k: clean_notes(v, grid, a["drum_onsets"], k) for k, v in a["notes"].items()}
    key, _ = key_from(cleaned)
    # passage : premier moment "plein" (batterie ET instruments forts), comme un refrain ; sinon choix utilisateur
    bar0_step = off * 4
    if start_bar is None:
        yi = ref._mono(stems["instrumental"]) if "instrumental" in stems else yd
        sc = []
        for bb in range(max(1, n_bars_total - bars)):
            g0, g1 = bar0_step + bb * 16, bar0_step + (bb + bars) * 16
            if g1 >= len(grid):
                break
            t0_, t1_ = grid[g0], grid[g1]
            seg_i = yi[int(t0_ * ref.SR):int(t1_ * ref.SR)]
            seg_d = yd[int(t0_ * ref.SR):int(t1_ * ref.SR)]
            sc.append(min(np.sqrt(np.mean(seg_i ** 2) + 1e-12), 4 * np.sqrt(np.mean(seg_d ** 2) + 1e-12)))
        if sc:
            full = [i for i, v in enumerate(sc) if v > 0.85 * max(sc)]
            start_bar = full[0]
        else:
            start_bar = 0
    start_bar = int(max(0, min(start_bar, max(0, n_bars_total - bars))))
    s0 = bar0_step + start_bar * 16
    s1 = s0 + bars * 16

    def window(ns, keep_out_of_key=True):
        res = []
        for i, j, p, aa in ns:
            if s0 <= i < s1:
                if not keep_out_of_key and not in_scale(p, key) and (j - i) <= 2 and aa < 0.6:
                    continue
                res.append((i - s0, min(j, s1) - s0, p, aa))
        return res

    # basse monophonique : la plus grave a chaque pas, fusionnee
    bass_raw = [n for n in window(cleaned.get("bass", [])) if 23 <= n[2] <= 50]  # registre de basse/808
    lowest = [None] * (bars * 16)
    for i, j, p, aa in bass_raw:
        for k in range(i, j):
            if lowest[k] is None or p < lowest[k]:
                lowest[k] = p
    bass_notes, cur = [], None
    for k, p in enumerate(lowest + [None]):
        if cur and p == cur["pitch"] and not any(i == k for i, j, pp, aa in bass_raw if pp == p and i == k and k != cur["s"]):
            cur["e"] = k + 1
            continue
        if cur:
            bass_notes.append({"pitch": cur["pitch"], "start": cur["s"] * 0.25, "length": (cur["e"] - cur["s"]) * 0.25, "velocity": 105})
        cur = {"pitch": p, "s": k, "e": k + 1} if p is not None else None
    # piste melodique principale : celle qui a le plus de notes aigues tenues
    mel_src = max([k for k in ("piano", "guitar", "other") if k in cleaned],
                  key=lambda k: sum((j - i) for i, j, p, aa in window(cleaned[k]) if p >= 60), default=None)
    melody = []
    if mel_src:
        top = [None] * (bars * 16)
        for i, j, p, aa in window(cleaned[mel_src], keep_out_of_key=False):
            if p < 58 or p > 84:  # au-dela : harmoniques / erreurs d'octave
                continue
            for k in range(i, j):
                if top[k] is None or p > top[k][0]:
                    top[k] = (p, i)
        cur = None
        for k, tp in enumerate(top + [None]):
            if cur and tp and tp[0] == cur[0] and tp[1] == cur[2]:
                cur[3] = k + 1
                continue
            if cur:
                melody.append({"pitch": cur[0], "start": cur[1] * 0.25, "length": (cur[3] - cur[1]) * 0.25, "velocity": 100})
            cur = [tp[0], k, tp[1], k + 1] if tp else None
        # retire les sauts isoles aberrants (note courte a plus d'une octave de ses voisines)
        melody = [m for idx, m in enumerate(melody) if not (m["length"] <= 0.25 and 0 < idx < len(melody) - 1 and
                  abs(m["pitch"] - melody[idx - 1]["pitch"]) > 12 and abs(m["pitch"] - melody[idx + 1]["pitch"]) > 12)]
    # accords par demi-mesure : notes harmoniques (sans la melodie) ponderees par duree, basse en renfort
    chords = []
    harm = [n for k in ("piano", "guitar", "other") if k in cleaned for n in window(cleaned[k], keep_out_of_key=False)]
    for bb in range(bars):
        row = []
        for h in (0, 8):
            lo, hi = bb * 16 + h, bb * 16 + h + 8
            w = np.zeros(12)
            for i, j, p, aa in harm:
                ov = max(0, min(j, hi) - max(i, lo))
                w[p % 12] += ov * aa
            bpcs = [p % 12 for i, j, p, aa in bass_raw if i < hi and j > lo]
            bpc = max(set(bpcs), key=bpcs.count) if bpcs else None
            if bpc is not None:
                w[bpc] += w.max() * 0.5 if w.max() else 1
            row.append(chord_symbol(w, bpc))
        chords.append(row)
    # batterie mesure par mesure : force de chaque bande a chaque pas de la grille reelle, seuil relatif a la mesure
    drums = {}
    for name, e in bands.items():
        e = nz(e)
        rows = []
        for bb in range(bars):
            vals = []
            for k in range(16):
                gi = s0 + bb * 16 + k
                fi = int(round(grid[gi] * fps)) if gi < len(grid) else len(e)
                vals.append(float(e[max(0, fi - 1):fi + 2].max()) if fi + 2 < len(e) else 0.0)
            m = max(vals) or 1.0
            med = float(np.median(vals))
            rows.append("".join("x" if v > 0.45 * m and v > med * 1.8 and v > 0.15 else "." for v in vals))
        drums[name] = rows
    hit_times = {}
    for name, rows in drums.items():
        role = "hat" if name == "hats" else name
        hit_times[role] = [float(grid[s0 + bb * 16 + k]) for bb, r in enumerate(rows) for k, c in enumerate(r)
                           if c == "x" and s0 + bb * 16 + k < len(grid)]
    return {"title": title, "bpm": round(float(bpm), 2), "key": key, "start_bar": start_bar, "bars": bars,
            "t0_seconds": float(grid[s0]) if s0 < len(grid) else 0.0, "hit_times": hit_times,
            "separated": True, "note_engine": "v2 : librosa (temps reels) + Basic Pitch par piste + nettoyage",
            "melody_source": mel_src, "bass_notes": bass_notes, "melody_notes": melody,
            "chords_per_half_bar": chords, "drums_per_bar": drums,
            "all_notes_instruments": [{"pitch": p, "start": i * 0.25, "length": (j - i) * 0.25,
                                       "velocity": int(40 + 80 * aa)} for i, j, p, aa in harm],
            "note": "Notes calees sur les temps reels du morceau (le tempo peut varier legerement). Accords = symboles "
                    "deduits des notes harmoniques + basse : rejoue-les avec un voicing propre plutot que toutes les notes."}


def plan_from(tr, name=None, kit=None, chord_sound="piano", lead_sound="bell", repeat=2):
    """Releve -> plan de production propre : accords en symboles (voicings enchaines), basse et melodie relevees,
    batterie mesure par mesure. Sert au rendu WAV et a l'export MIDI."""
    bars = tr["bars"]
    prog, last = [], "Cm"
    for row in tr["chords_per_half_bar"]:
        for c in row:
            last = c if c != "N" else last
            prog.append(last)
    drums = {k: "".join(v) for k, v in tr["drums_per_bar"].items() if any("x" in r for r in v)}
    drums = {("hat" if k == "hats" else k): v for k, v in drums.items()}
    return {"name": name or "Releve - %s" % (tr.get("title") or "morceau"), "bpm": tr["bpm"],
            "key": tr["key"]["name"], "seed": 1, "humanize": 0.3, "target_lufs": -10, "sidechain": False,
            "match_bands": False, "progression": prog, "chords_per_bar": 2,
            "drums": {"kit": kit or {"kick": "Attack Kick 03", "snare": "Power ClapSnare 02", "hat": "Attack Hat 02"},
                      "patterns": {"releve": drums}, "crash": False, "riser": False, "variation": False},
            "tracks": [{"name": "Accords", "sound": chord_sound, "role": "chords", "octave": 4, "rhythm": "sustain",
                        "reverb": 0.2},
                       {"name": "808", "sound": "808", "role": "bass", "loop_bars": bars, "notes": tr["bass_notes"]},
                       {"name": "Melodie", "sound": lead_sound, "role": "melody", "loop_bars": bars, "reverb": 0.3,
                        "notes": tr["melody_notes"]}],
            "sections": [{"name": "Releve %d" % (i + 1), "bars": bars, "drums": "releve" if drums else None,
                          "play": ["Accords", "808", "Melodie"], "fill": False} for i in range(repeat)]}
