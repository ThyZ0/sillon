"""Mix d'une voix a partir d'un FICHIER audio (sans FL) : on entend tout de suite le resultat, et on obtient les
reglages exacts a reproduire dans FL.

Chaine : passe-haut -> EQ (boue, resonances fixes, presence, air) -> de-esser dynamique -> compresseur ->
saturation douce parallele -> envois reverb (vraie reponse impulsionnelle FL) et delay cale sur le tempo.
"""
import pathlib

import numpy as np
from scipy import signal

from . import audio, produce, vocal

SR = 44100
IMPULSES = pathlib.Path(r"C:\Program Files\Image-Line\FL Studio 21\Data\Patches\Impulses")
IR_BY_STYLE = {"rap moderne": "Small Rooms/IMP bedroom", "intime": "Small Rooms/IMP bedroom",
               "aerien": "Reverb Devices/IMP Evnt - Hall Warm", "sombre": "Reverb Devices/IMP Evnt - Chamber Warm",
               "agressif": "Reverb Devices/IMP Evnt - Hall Slapback", "lofi": "Small Rooms/IMP bathroom"}


def to_sr(x, sr):
    if x.ndim == 1:
        x = x[:, None]
    if x.shape[1] == 1:
        x = np.repeat(x, 2, 1)
    return signal.resample_poly(x, SR, sr, axis=0) if sr != SR else x


def load_ir(name):
    p = next(iter(IMPULSES.glob(name + ".*")), None) if IMPULSES.exists() else None
    if p is None:
        return produce.reverb_ir(2.0)
    x, sr = produce.read_any(str(p))
    x = to_sr(x, sr)[: SR * 4]
    return x / (np.sqrt((x ** 2).sum(0)) + 1e-9)


def compressor(x, threshold_db, ratio, attack_ms, release_ms):
    lv = 20 * np.log10(np.abs(x).max(1) + 1e-9)
    over = np.maximum(0.0, lv - threshold_db)
    target = over * (1 - 1 / ratio)
    a_a, a_r = np.exp(-1 / (attack_ms * SR / 1000)), np.exp(-1 / (release_ms * SR / 1000))
    gr = np.zeros_like(target)
    g = 0.0
    for i in range(0, len(target), 32):  # suivi d'enveloppe par blocs de 32 echantillons
        tg = target[i:i + 32].max()
        g = tg + (g - tg) * (a_a ** 32 if tg > g else a_r ** 32)
        gr[i:i + 32] = g
    # anticipation : la reduction demarre un temps d'attaque AVANT le transitoire (sinon les attaques de syllabes
    # passent et le compresseur augmente l'ecart crete/moyenne au lieu de le reduire)
    la = int(attack_ms * SR / 1000)
    gr = np.concatenate([gr[la:], np.full(la, gr[-1])]) if la else gr
    from scipy.ndimage import maximum_filter1d
    gr = maximum_filter1d(gr, size=2 * la + 1) if la else gr
    return x * (10 ** (-gr / 20))[:, None], float(np.percentile(gr[lv > threshold_db - 20], 90)) if (lv > threshold_db - 20).any() else 0.0


def deesser(x, depth_db=6.0, band=(5000, 9500)):
    """Ne baisse les aigus QUE quand un S siffle (bande sibilante > voix), contrairement a une coupe d'EQ fixe."""
    sos_s = signal.butter(4, band, "bandpass", fs=SR, output="sos")
    sos_v = signal.butter(2, [300, 3000], "bandpass", fs=SR, output="sos")
    m = x.mean(1)
    es = np.sqrt(signal.lfilter([0.002], [1, -0.998], signal.sosfilt(sos_s, m) ** 2) + 1e-12)
    ev = np.sqrt(signal.lfilter([0.002], [1, -0.998], signal.sosfilt(sos_v, m) ** 2) + 1e-12)
    ratio_db = 20 * np.log10(es / ev)
    red = np.clip((ratio_db + 3) * 1.5, 0, depth_db)  # au-dela de -3 dB d'ecart, on attenue
    g = 10 ** (-red / 20)
    hi = np.stack([signal.sosfilt(sos_s, x[:, c]) for c in range(2)], 1)
    return x - hi * (1 - g)[:, None], float(np.percentile(red, 99))


def level_variation(x):
    """Variation du niveau d'un mot a l'autre (ecart-type de la sonie 400 ms, passages chantes) : ce que le
    compresseur doit reduire. ~3 dB = voix irreguliere, ~1 dB = voix tenue, 'devant'."""
    _, _, blocks = audio.loudness(x, SR)
    if blocks is None or not len(blocks):
        return None
    act = blocks[blocks > blocks.max() - 25]
    return round(float(np.std(act)), 2) if len(act) > 3 else None


def doubles(y, amount=0.5):
    """Doubles automatiques : deux copies decalees (18/27 ms) et legerement desaccordees (+-8 cents), placees a
    gauche et a droite, un peu filtrees. Elargit la voix sans la rendre floue au centre."""
    if amount <= 0:
        return y
    m = y.mean(1)
    out = y.copy()
    for side, delay_ms, cents in ((0, 18, 8), (1, 27, -8)):
        ratio = 2 ** (cents / 1200)
        idx = np.arange(len(m)) * ratio
        cp = np.interp(idx, np.arange(len(m)), m, right=0.0)
        d = int(delay_ms * SR / 1000)
        cp = np.concatenate([np.zeros(d), cp[:-d]])
        cp = signal.sosfilt(signal.butter(2, [150, 9000], "bandpass", fs=SR, output="sos"), cp)
        out[:, side] += cp * 0.45 * amount
    return out


def settings_for(meas, style, profile=None, bpm=None):
    st = vocal.STYLES[style if style in vocal.STYLES else "rap moderne"]
    dev, _ = vocal.band_deviation(meas.get("bands_db_rel", {}), style if style in vocal.STYLES else "rap moderne")
    if profile:  # cible = voix de reference
        keys = [k for k in profile["bands"] if k in meas.get("bands_db_rel", {}) and k != "sub"]
        off = np.mean([meas["bands_db_rel"][k] - profile["bands"][k] for k in keys]) if keys else 0
        dev = {k: profile["bands"][k] - (meas["bands_db_rel"][k] - off) for k in keys}
    eq = [("peak", 300, float(np.clip(dev.get("bas-medium", 0) * 0.6, -4, 2)), 1.0),
          ("peak", 4000, float(np.clip(dev.get("presence", 0) * 0.6, -3, 3)), 0.9),
          ("highshelf", 11000, float(np.clip(dev.get("air", 0) * 0.6, -4, 4)), 0.7)]
    eq += [("peak", r["hz"], -2.5, 4.0) for r in meas.get("stable_resonances", [])[:2]]
    crest = meas.get("crest_factor_db", 15)
    depth = st["comp_depth"] + max(0, crest - 16) * 0.5
    if profile and profile.get("crest_factor_db"):
        depth = max(2.0, crest - profile["crest_factor_db"] + 3)
    rms = meas.get("rms_dbfs", -20)
    rev_mix = st["reverb"]
    if profile and profile.get("reverb_tail_db") is not None:
        rev_mix = float(np.clip(0.06 + (profile["reverb_tail_db"] + 30) / 80, 0.04, 0.4))
    spb = 60 / (bpm or 140)
    return {"hpf_hz": st["hpf"], "eq": [e for e in eq if abs(e[2]) >= 0.8],
            "deess_db": 6.0 if ((meas.get("sibilance") or {}).get("sibilant_frames_ratio") or 0) > 0.05 else 3.0,
            "comp": {"threshold_db": round(rms + 8 - depth, 1), "ratio": st["ratio"], "attack_ms": st["attack_ms"],
                     "release_ms": st["release_ms"]},
            "sat": st["sat"] * 0.5, "reverb": {"ir": IR_BY_STYLE.get(style, "Small Rooms/IMP bedroom"), "mix": rev_mix,
                                               "predelay_ms": st["predelay_ms"]},
            "delay": {"time_s": round(spb * 0.75, 3), "mix": st["delay"], "feedback": 0.3},
            "doubles": {"aerien": 0.6, "rap moderne": 0.35, "sombre": 0.4, "agressif": 0.5}.get(style, 0.0)}


def process(x, s):
    y = signal.sosfilt(signal.butter(2, s["hpf_hz"], "high", fs=SR, output="sos"), x, axis=0)
    for kind, f, g, q in s["eq"]:
        y = signal.sosfilt(produce.biquad(kind, f, g, q), y, axis=0)
    y, deess = deesser(y, s["deess_db"])
    c = s["comp"]
    pre = np.sqrt(np.mean(y ** 2))
    y, gr = compressor(y, c["threshold_db"], c["ratio"], c["attack_ms"], c["release_ms"])
    y *= pre / (np.sqrt(np.mean(y ** 2)) + 1e-12)  # gain de compensation
    if s["sat"]:
        pk = np.abs(y).max() + 1e-9
        y = y * (1 - s["sat"]) + np.tanh(y / pk * 2) / np.tanh(2) * pk * s["sat"]
    # envois : reverb (IR reelle, pre-delai, sans grave) et delay filtre
    send = signal.sosfilt(signal.butter(2, [250, 7000], "bandpass", fs=SR, output="sos"), y, axis=0)
    ir = load_ir(s["reverb"]["ir"])
    pd = int(s["reverb"]["predelay_ms"] * SR / 1000)
    wet = signal.fftconvolve(np.vstack([np.zeros((pd, 2)), send]), ir, axes=0)[: len(y)]
    d = s["delay"]
    dl = np.zeros_like(y)
    k = int(d["time_s"] * SR)
    if d["mix"] > 0 and k < len(y):
        echo = send.copy()
        for n in range(1, 5):
            dl[k * n:] += echo[: len(y) - k * n] * (d["feedback"] ** (n - 1))
    y = doubles(y, s.get("doubles", 0.0))
    out = y + wet * s["reverb"]["mix"] * 0.6 + dl * d["mix"] * 0.5
    return out, {"compression_db": round(gr, 1), "deesser_max_db": round(deess, 1)}


def mix_file(vocal_path, out_dir, style="rap moderne", beat_path=None, profile=None, bpm=None, vs_beat_db=None,
             autotune=None, width=None):
    """autotune = None | {"key": "D#m" (sinon detectee), "strength": 0..1, "speed_ms": 10 (hard) .. 120 (naturel)}"""
    tune_info = None
    if autotune is not None:
        from . import tune as tn
        from .produce import parse_key, MINOR, MAJOR
        from .reference import NOTES
        if tn.available():
            if autotune.get("key"):
                kpc, minor = parse_key(autotune["key"])
            else:
                xv, svr = audio.load(vocal_path)
                k = audio.analyze_vocal(xv, svr).get("key") or {"tonic": "C", "mode": "majeur"}
                kpc, minor = NOTES.index(k["tonic"]), k["mode"] == "mineur"
            pcs = [(kpc + d) % 12 for d in (MINOR if minor else MAJOR)]
            tuned = pathlib.Path(out_dir) / (pathlib.Path(vocal_path).stem + " - accordee.wav")
            tuned.parent.mkdir(parents=True, exist_ok=True)
            tune_info = tn.tune(vocal_path, tuned, pcs, autotune.get("strength", 0.8), autotune.get("speed_ms", 60))
            tune_info["tonalite"] = NOTES[kpc] + ("m" if minor else "")
            vocal_path = tuned
        else:
            tune_info = {"error": "autotune indisponible (pyworld absent de l'environnement 3.11)"}
    x, sr = audio.load(vocal_path)
    x = to_sr(x, sr)
    meas = audio.analyze(x, SR, pathlib.Path(vocal_path).name)
    try:
        v = audio.analyze_vocal(x, SR)
        from .reference import NOTES
        hist = v.get("pitch_classes_histogram") or {}
        top = sorted(hist, key=hist.get, reverse=True)[:6]
        meas["stable_resonances"] = audio.stable_resonances(x, SR, sung_pcs={NOTES.index(n) for n in top})
    except Exception:
        meas["stable_resonances"] = []
    s = settings_for(meas, style, profile, bpm)
    if width is not None:
        s["doubles"] = float(width)
    y, info = process(x, s)
    import soundfile as sf
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = pathlib.Path(vocal_path).stem
    voc_out = out_dir / ("%s - voix mixee.wav" % stem)
    peak = np.abs(y).max()
    sf.write(str(voc_out), (y / max(peak, 1.0) * 0.89).astype(np.float32), SR, subtype="PCM_24")
    info["level_variation_db"] = [level_variation(x), level_variation(y)]
    if tune_info:
        info["autotune"] = tune_info
    res = {"vocal_mixed": str(voc_out), "settings": s, "info": info,
           "before": {k: meas.get(k) for k in ("lufs_integrated", "crest_factor_db", "bands_db_rel")}}
    after = audio.analyze(y, SR)
    res["after"] = {k: after.get(k) for k in ("lufs_integrated", "crest_factor_db", "bands_db_rel")}
    if beat_path:
        b, bsr = audio.load(beat_path)
        b = to_sr(b, bsr)
        n = max(len(b), len(y))
        bb = np.pad(b, ((0, n - len(b)), (0, 0)))
        yy = np.pad(y, ((0, n - len(y)), (0, 0)))
        lb, lv = audio.loudness(bb, SR)[0], audio.loudness(yy, SR)[0]
        want = vs_beat_db if vs_beat_db is not None else vocal.STYLES.get(style, vocal.STYLES["rap moderne"])["vs_beat_db"]
        if lb is not None and lv is not None:
            yy = yy * 10 ** (((lb + want) - lv) / 20)  # voix placee par rapport a la prod
        mix = produce.master(bb + yy, -10)
        full = out_dir / ("%s - mix avec instru.wav" % stem)
        sf.write(str(full), mix.astype(np.float32), SR, subtype="PCM_24")
        res["full_mix"] = str(full)
    return res
