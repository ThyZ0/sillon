"""Note de fidelite : a quel point un rendu ressemble a une reference (0-100 par dimension + global).

- harmonie : similarite des chromas temps par temps, au meilleur calage
- rythme   : correlation des enveloppes d'attaques (la batterie tombe-t-elle au meme endroit ?)
- spectre  : ecart moyen d'equilibre par bande
- sonie    : ecart de LUFS
Sert a comparer objectivement deux versions (et a l'IA pour savoir si elle s'ameliore).
"""
import numpy as np

from . import audio
from . import reference as ref


def _beat_chroma(y, start, nbeats, spb):
    out = []
    for k in range(nbeats):
        seg = y[int((start + k * spb) * ref.SR): int((start + (k + 1) * spb) * ref.SR)]
        if len(seg) < 4096:
            break
        f, S = ref.stft(seg)
        c = ref.chroma(S, f).sum(1)
        out.append(c / (np.linalg.norm(c) + 1e-9))
    return np.array(out)


def _onset_env(y):
    f, S = ref.stft(y)
    e = ref.flux(S, slice(None))
    return (e - e.mean()) / (e.std() + 1e-9)


def score(render_path, original_path, bpm=None, seconds=30.0):
    yr, yo = ref._mono(render_path), ref._mono(original_path)
    bpm = bpm or ref.analyze_style(render_path)["bpm"]
    spb = 60 / bpm
    nb = int(min(seconds, len(yr) / ref.SR - 1) / spb)
    cr = _beat_chroma(yr, 0.0, nb, spb)
    best = (-1.0, 0.0)
    max_t = max(0.0, len(yo) / ref.SR - nb * spb - 1)
    for t0 in np.arange(0, min(max_t, 180.0), spb / 2):  # calage : ou la reference ressemble le plus au rendu
        co = _beat_chroma(yo, t0, len(cr), spb)
        if len(co) < len(cr):
            break
        s = float(np.mean(np.sum(co * cr, 1)))
        if s > best[0]:
            best = (s, t0)
    harm = max(0.0, (best[0] - 0.5) / 0.5) * 100  # 0.5 = harmonies sans rapport, 1 = identiques
    seg_o = yo[int(best[1] * ref.SR): int((best[1] + nb * spb) * ref.SR)]
    seg_r = yr[: len(seg_o)]
    er, eo = _onset_env(seg_r), _onset_env(seg_o)
    n = min(len(er), len(eo))
    lag = int(0.05 * ref.SR / ref.HOP)
    xc = max(float(np.mean(er[max(0, k):n + min(0, k)] * eo[max(0, -k):n - max(0, k)])) for k in range(-lag, lag + 1))
    rhythm = max(0.0, min(1.0, xc / 0.6)) * 100
    ar = audio.analyze(np.stack([seg_r, seg_r], 1), ref.SR)
    ao = audio.analyze(np.stack([seg_o, seg_o], 1), ref.SR)
    diff = np.mean([abs(ar["bands_db_rel"][k] - ao["bands_db_rel"][k]) for k in ar["bands_db_rel"] if k != "air"])
    spectrum = max(0.0, 100 - diff * 12)
    dl = abs((ar.get("lufs_integrated") or -20) - (ao.get("lufs_integrated") or -20))
    loud = max(0.0, 100 - dl * 10)
    overall = 0.4 * harm + 0.25 * rhythm + 0.25 * spectrum + 0.1 * loud
    return {"global": round(overall), "harmonie": round(harm), "rythme": round(rhythm), "spectre": round(spectrum),
            "sonie": round(loud), "aligned_at_s": round(best[1], 1), "band_diff_db": round(float(diff), 1),
            "lecture": "harmonie = memes notes au meme moment ; rythme = coups aux memes endroits ; "
                       "spectre = meme equilibre grave/medium/aigu ; > 75 = tres proche, < 50 = eloigne"}
