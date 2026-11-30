"""Ecoute et analyse audio : capture de la sortie du PC (loopback) ou lecture d'un fichier."""
import numpy as np
from scipy import signal

BANDS = [("sub", 20, 60), ("basses", 60, 250), ("bas-medium", 250, 500), ("medium", 500, 2000),
         ("haut-medium", 2000, 4000), ("presence", 4000, 6000), ("brillance", 6000, 12000), ("air", 12000, 20000)]


def capture(seconds, samplerate=48000):
    """Enregistre ce que joue la carte son par defaut (donc FL si FL sort dessus)."""
    import soundcard as sc
    import warnings
    spk = sc.default_speaker()
    mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # soundcard previent des "discontinuites" a chaque bloc vide
        data = mic.record(samplerate=samplerate, numframes=int(seconds * samplerate))
    return np.asarray(data, dtype=np.float64), samplerate, spk.name


def load(path):
    import soundfile as sf
    data, sr = sf.read(str(path), always_2d=True, dtype="float64")
    return data, sr


def db(x):
    return float(20 * np.log10(max(float(x), 1e-12)))


def k_weight(x, sr):
    # filtres ITU-R BS.1770 (pre-filtre + RLB), coefficients recalcules pour sr
    f0, g, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = np.tan(np.pi * f0 / sr)
    vh = 10 ** (g / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    b1 = [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0]
    a1 = [1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    f0, q = 38.13547087602444, 0.5003270373238773
    k = np.tan(np.pi * f0 / sr)
    a2 = [1, 2 * (k * k - 1) / (1 + k / q + k * k), (1 - k / q + k * k) / (1 + k / q + k * k)]
    b2 = [1, -2, 1]
    return signal.lfilter(b2, a2, signal.lfilter(b1, a1, x, axis=0), axis=0)


def loudness(x, sr):
    """LUFS integre (avec portes absolue/relative) + gamme de sonie approchee (LRA)."""
    y = k_weight(x, sr)
    win, hop = int(0.4 * sr), int(0.1 * sr)
    if len(y) < win:
        return None, None, []
    ms = np.array([np.mean(y[i:i + win] ** 2, axis=0).sum() for i in range(0, len(y) - win + 1, hop)])
    blocks = -0.691 + 10 * np.log10(np.maximum(ms, 1e-12))
    gated = ms[blocks > -70]
    if not len(gated):
        return None, None, blocks
    rel = -0.691 + 10 * np.log10(gated.mean()) - 10
    final = ms[(blocks > -70) & (blocks > rel)]
    lufs = -0.691 + 10 * np.log10(final.mean()) if len(final) else None
    st = blocks[blocks > -70]
    lra = float(np.percentile(st, 95) - np.percentile(st, 10)) if len(st) > 2 else None
    return (None if lufs is None else round(float(lufs), 1)), (None if lra is None else round(lra, 1)), blocks


def spectrum(mono, sr, n=8192):
    f, p = signal.welch(mono, sr, nperseg=min(n, len(mono)))
    return f, p


def analyze(x, sr, label=""):
    if x.ndim == 1:
        x = x[:, None]
    mono = x.mean(axis=1)
    peak = np.abs(x).max() if len(x) else 0
    rms = np.sqrt(np.mean(x ** 2)) if len(x) else 0
    res = {"source": label, "duration_s": round(len(x) / sr, 2), "samplerate": sr, "channels": x.shape[1]}
    if peak < 1e-5:
        res["silence"] = True
        res["warning"] = "signal quasi nul : rien ne jouait, ou FL ne sort pas sur la carte son par defaut"
        return res
    lufs, lra, blocks = loudness(x, sr)
    # oversampling x4 pour estimer le true peak
    over = signal.resample_poly(x[: sr * 30], 4, 1, axis=0)
    tp = np.abs(over[256:-256] if len(over) > 1024 else over).max()  # bords exclus : la coupure cree des faux pics
    res.update({
        "peak_dbfs": round(db(peak), 2), "true_peak_dbtp": round(db(tp), 2), "rms_dbfs": round(db(rms), 2),
        "crest_factor_db": round(db(peak) - db(rms), 1), "lufs_integrated": lufs, "loudness_range_lu": lra,
        "clipped_samples": int((np.abs(x) >= 0.999).sum()),
    })
    # bruit de fond / silences : trames de 50 ms
    fr = int(0.05 * sr)
    frames = np.sqrt(np.array([np.mean(mono[i:i + fr] ** 2) for i in range(0, len(mono) - fr, fr)]) + 1e-20)
    if len(frames):
        fdb = 20 * np.log10(frames)
        res["noise_floor_dbfs"] = round(float(np.percentile(fdb, 5)), 1)
        res["silent_ratio"] = round(float((fdb < db(rms) - 30).mean()), 2)
    # moyenne des spectres par canal (la somme mono cacherait le contenu en opposition de phase)
    f, p = spectrum(x[:, 0], sr)
    for c in range(1, x.shape[1]):
        p = p + spectrum(x[:, c], sr)[1]
    total = p[(f >= 20) & (f <= 20000)].sum() + 1e-20
    res["bands_db_rel"] = {name: round(10 * np.log10(p[(f >= lo) & (f < hi)].sum() / total + 1e-20), 1)
                           for name, lo, hi in BANDS}
    res["spectral_centroid_hz"] = round(float((f * p).sum() / p.sum()), 0)
    res["resonances_hz"] = resonances(f, p)
    res["sibilance"] = sibilance(mono, sr)
    if x.shape[1] >= 2:
        l, r = x[:, 0], x[:, 1]
        corr = np.corrcoef(l, r)[0, 1] if l.std() > 0 and r.std() > 0 else 1.0
        mid, side = (l + r) / 2, (l - r) / 2
        res["stereo"] = {"correlation": round(float(corr), 2),
                         "side_to_mid_db": round(db(np.sqrt(np.mean(side ** 2))) - db(np.sqrt(np.mean(mid ** 2))), 1),
                         "lr_balance_db": round(db(np.sqrt(np.mean(l ** 2))) - db(np.sqrt(np.mean(r ** 2))), 1)}
        if corr < 0:
            res["stereo"]["warning"] = "correlation negative : risque d'annulation de phase en mono"
    return res


def resonances(f, p, lo=120, hi=10000):
    """Pics etroits qui depassent de > 6 dB le spectre lisse a 1/3 d'octave."""
    sel = (f >= lo) & (f <= hi)
    fs, ps = f[sel], 10 * np.log10(p[sel] + 1e-20)
    out = []
    for i in range(1, len(fs) - 1):
        band = (fs > fs[i] / 2 ** (1 / 6)) & (fs < fs[i] * 2 ** (1 / 6))
        if ps[i] >= ps[i - 1] and ps[i] >= ps[i + 1] and ps[i] - np.median(ps[band]) > 6:
            out.append((round(float(fs[i])), round(float(ps[i] - np.median(ps[band])), 1)))
    out.sort(key=lambda t: -t[1])
    return [{"hz": h, "excess_db": e} for h, e in out[:6]]


def stable_resonances(x, sr, chunk_s=1.0, min_presence=0.7, sung_pcs=None):
    """Resonances FIXES (piece, micro, nasalite) : pics qui restent au meme endroit quand la melodie bouge.
    Sur une voix chantee, les pics du spectre moyen sont surtout les NOTES chantees : on les exclut
    (pics a moins de 35 cents d'une note dont la classe de hauteur est tres chantee)."""
    mono = x.mean(1) if x.ndim > 1 else x
    n = int(chunk_s * sr)
    chunks = [mono[i:i + n] for i in range(0, len(mono) - n, n) if np.sqrt(np.mean(mono[i:i + n] ** 2)) > 1e-3]
    if len(chunks) < 4:
        return []
    found = []
    for c in chunks:
        f, p = signal.welch(c, sr, nperseg=4096)
        found.append({r["hz"] for r in resonances(f, p, 150, 8000)} if True else set())
    allf = sorted({h for s in found for h in s})
    out = []
    for h in allf:
        pres = sum(any(abs(np.log2(h2 / h)) < 1 / 24 for h2 in s) for s in found) / len(found)
        if pres < min_presence or any(abs(np.log2(o["hz"] / h)) < 1 / 24 for o in out):
            continue
        midi = 69 + 12 * np.log2(h / 440)
        if sung_pcs is not None and abs(midi - round(midi)) < 0.35 and int(round(midi)) % 12 in sung_pcs:
            continue  # c'est une note chantee, pas une resonance
        out.append({"hz": int(h), "presence": round(pres, 2)})
    return out[:3]


def sibilance(mono, sr):
    """Part des trames de 20 ms ou la bande 5-9 kHz domine fortement la bande 300 Hz-3 kHz."""
    if sr < 20000:
        return None
    sos_s = signal.butter(4, [5000, 9000], "bandpass", fs=sr, output="sos")
    sos_v = signal.butter(4, [300, 3000], "bandpass", fs=sr, output="sos")
    s, v = signal.sosfilt(sos_s, mono), signal.sosfilt(sos_v, mono)
    fr = int(0.02 * sr)
    n = len(mono) // fr
    if not n:
        return None
    es = np.sqrt((s[: n * fr].reshape(n, fr) ** 2).mean(1)) + 1e-12
    ev = np.sqrt((v[: n * fr].reshape(n, fr) ** 2).mean(1)) + 1e-12
    loud = ev + es > np.percentile(ev + es, 50)
    ratio = 20 * np.log10(es / ev)
    hits = (ratio > 0) & loud
    return {"sibilant_frames_ratio": round(float(hits.mean()), 3), "worst_ratio_db": round(float(ratio[loud].max()), 1)
            if loud.any() else None}


def pitch_track(mono, sr, fmin=70, fmax=1000):
    """Hauteur par trame (autocorrelation normalisee, facon YIN simplifiee). -> (midi float, clarte) par trame voisee."""
    if sr != 22050:
        mono = signal.resample_poly(mono, 22050, sr)
        sr = 22050
    n, hop = 2048, 256
    lo, hi = int(sr / fmax), int(sr / fmin)
    out = []
    win = np.hanning(n)
    rms_all = np.sqrt(np.mean(mono ** 2)) + 1e-12
    for i in range(0, len(mono) - n, hop):
        fr = mono[i:i + n] * win
        if np.sqrt(np.mean(fr ** 2)) < rms_all * 0.3:
            continue
        spec = np.fft.rfft(fr, 2 * n)
        ac = np.fft.irfft(np.abs(spec) ** 2)[:n]
        ac = ac / (ac[0] + 1e-12)
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] < 0.6:
            continue
        # interpolation parabolique du pic
        a, b, c = ac[k - 1], ac[k], ac[k + 1] if k + 1 < n else ac[k]
        off = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0
        if not np.isfinite(off) or k + off <= 0:
            continue
        f0 = sr / (k + off)
        out.append((69 + 12 * np.log2(f0 / 440), float(ac[k])))
    return out


def analyze_vocal(x, sr):
    """Tonalite chantee, tessiture, justesse (ecart en cents a la note la plus proche)."""
    from .reference import key_of, NOTES
    mono = x.mean(1) if x.ndim > 1 else x
    track = pitch_track(mono, sr)
    if len(track) < 20:
        return {"error": "pas assez de passages chantes/voises detectes (voix trop courte, trop bruitee, ou pas une voix)"}
    midi = np.array([m for m, _ in track])
    hist = np.zeros(12)
    for m in midi:
        hist[int(round(m)) % 12] += 1
    key = key_of(hist)
    cents = (midi - np.round(midi)) * 100
    lo, hi = np.percentile(midi, 5), np.percentile(midi, 95)
    name = lambda m: NOTES[int(round(m)) % 12] + str(int(round(m)) // 12 - 1)
    return {"key": key, "range": [name(lo), name(hi)], "range_semitones": round(float(hi - lo), 1),
            "median_note": name(np.median(midi)), "voiced_frames": len(track),
            "tuning": {"mean_abs_cents": round(float(np.mean(np.abs(cents))), 1),
                       "global_offset_cents": round(float(np.median(cents)), 1)},
            "pitch_classes_histogram": {NOTES[i]: int(hist[i]) for i in range(12) if hist[i]},
            "advice": ("Pitcher : Key = %s, Scale = %s. Ecart moyen %.0f cents : %s" % (
                key["tonic"], "Major" if key["mode"] == "majeur" else "Minor", float(np.mean(np.abs(cents))),
                "correction legere (Speed lente) pour garder le naturel" if np.mean(np.abs(cents)) < 15
                else "correction marquee utile ; Speed rapide pour l'effet autotune moderne"))}


def compare(a, b):
    """Differences de bandes et de sonie entre deux analyses (ex: ta voix vs une reference)."""
    out = {"bands_diff_db": {k: round(a["bands_db_rel"][k] - b["bands_db_rel"][k], 1) for k in a.get("bands_db_rel", {})
                             if k in b.get("bands_db_rel", {})}}
    for k in ("lufs_integrated", "crest_factor_db", "loudness_range_lu", "spectral_centroid_hz"):
        if a.get(k) is not None and b.get(k) is not None:
            out[k + "_diff"] = round(a[k] - b[k], 1)
    return out
