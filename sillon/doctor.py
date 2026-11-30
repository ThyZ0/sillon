"""Mix Doctor (diagnostic hierarchise, masquage frequentiel entre pistes) et EQ de correspondance a une reference."""
import re

import numpy as np
from scipy import signal

BANDS = [("sub", 20, 60), ("basses", 60, 250), ("bas-medium", 250, 500), ("medium", 500, 2000),
         ("haut-medium", 2000, 4000), ("presence", 4000, 6000), ("brillance", 6000, 12000), ("air", 12000, 20000)]
CENTERS = {"sub": 40, "basses": 120, "bas-medium": 350, "medium": 1000, "haut-medium": 2800, "presence": 5000,
           "brillance": 8500, "air": 14000}
VOCAL = re.compile(r"vo[ci]x|voc|vocal|chant|lead v|rap|adlib|hook", re.I)


def band_levels(x, sr):
    """Energie absolue par bande (dB), moyenne des canaux."""
    if x.ndim == 1:
        x = x[:, None]
    p = None
    for c in range(x.shape[1]):
        f, pc = signal.welch(x[:, c], sr, nperseg=min(8192, len(x)))
        p = pc if p is None else p + pc
    return {n: round(float(10 * np.log10(p[(f >= lo) & (f < hi)].sum() + 1e-20)), 1) for n, lo, hi in BANDS}


def masking(profiles, names):
    """Conflits : deux pistes fortes dans la meme bande, a moins de 6 dB l'une de l'autre."""
    out = []
    ids = list(profiles)
    for a in range(len(ids)):
        for b in range(a + 1, len(ids)):
            i, j = ids[a], ids[b]
            for band, _, _ in BANDS[:7]:
                li, lj = profiles[i][band], profiles[j][band]
                top_i, top_j = max(profiles[i].values()), max(profiles[j].values())
                # la bande doit compter pour les deux pistes (a moins de 10 dB de leur bande principale)
                if abs(li - lj) < 6 and li > top_i - 10 and lj > top_j - 10:
                    out.append({"tracks": [i, j], "names": [names.get(i), names.get(j)], "band": band,
                                "hz": CENTERS[band], "levels_db": [li, lj], "severity": round(12 - abs(li - lj) - (6 if band in ("air", "sub") else 0), 1)})
    out.sort(key=lambda c: -c["severity"])
    return out[:8]


def diagnose(master, meters, profiles, names):
    """Assemble un diagnostic hierarchise a partir des mesures. Chaque point : probleme, preuve, action."""
    issues = []

    def add(prio, problem, evidence, action):
        issues.append({"priority": prio, "problem": problem, "evidence": evidence, "action": action})

    if master and not master.get("silence"):
        if master.get("clipped_samples", 0) > 0 or master.get("true_peak_dbtp", -99) > 0:
            add(1, "Le master sature", "true peak %.1f dBTP, %d echantillons satures" % (master.get("true_peak_dbtp", 0), master.get("clipped_samples", 0)),
                "Baisser le master ou les pistes les plus fortes, limiteur en fin de chaine (plafond -1 dB)")
        st = master.get("stereo") or {}
        if st.get("correlation", 1) < 0.2:
            add(1, "Risque de phase / mix qui s'effondre en mono", "correlation %.2f" % st["correlation"],
                "Verifier les elargisseurs stereo et les doublages ; garder basses et voix au centre")
        b = master.get("bands_db_rel", {})
        if b and max(b.get("sub", -99), b.get("basses", -99)) > -2.5:
            add(2, "Bas du spectre envahissant", "sub %.1f / basses %.1f dB relatifs" % (b.get("sub"), b.get("basses")),
                "Filtrer passe-haut tout ce qui n'est pas kick/basse ; separer kick et 808 (sidechain ou EQ)")
        if b and b.get("presence", -99) > -8:
            add(2, "Haut-medium agressif", "presence %.1f dB relatifs" % b["presence"],
                "Adoucir 3-6 kHz sur les sources brillantes (synthes, hats), de-esser la voix")
        if master.get("crest_factor_db", 99) < 7:
            add(3, "Mix tres compresse, peu de dynamique", "facteur de crete %.1f dB" % master["crest_factor_db"],
                "Alleger la compression bus/master, laisser respirer les transitoires")
        if master.get("loudness_range_lu") is not None and master["loudness_range_lu"] < 2:
            add(3, "Peu de contraste entre les sections", "LRA %.1f LU" % master["loudness_range_lu"],
                "Creer des respirations (retirer des elements en couplet/break), automations de volume/filtre")
    for t, m in (meters or {}).items():
        if m.get("clipping"):
            add(1, "%s depasse 0 dBFS" % names.get(t, "Piste %s" % t), "crete %.1f dB" % m["peak_db"],
                "Baisser le gain en entree de chaine ou le fader de cette piste")
        elif m.get("peak_db", -120) < -45 and m.get("samples", 0) > 3 and t != 0:
            add(3, "%s quasi inaudible" % names.get(t, "Piste %s" % t), "crete %.1f dB" % m["peak_db"],
                "Remonter, ou la couper si elle ne sert pas")
    for c in masking(profiles, names):
        i, j = c["tracks"]
        voc = [k for k in (i, j) if VOCAL.search(names.get(k) or "")]
        keep = voc[0] if voc else (i if c["levels_db"][0] >= c["levels_db"][1] else j)
        other = j if keep == i else i
        add(1 if voc else 2, "Masquage %s / %s en %s (~%d Hz)" % (names.get(i), names.get(j), c["band"], c["hz"]),
            "niveaux %s dB (ecart %.1f dB)" % (c["levels_db"], abs(c["levels_db"][0] - c["levels_db"][1])),
            "Creuser %s de 2-4 dB vers %d Hz (EQ en cloche, Q ~1.5) pour laisser la place a %s%s"
            % (names.get(other), c["hz"], names.get(keep), " (voix prioritaire)" if voc else ""))
    issues.sort(key=lambda d: d["priority"])
    return issues


def match_eq(source_bands_rel, reference_bands_rel, strength=0.7, limit=6.0):
    """Bandes d'EQ pour rapprocher l'equilibre spectral de la source de celui de la reference."""
    out = []
    for band, hz in CENTERS.items():
        if band in source_bands_rel and band in reference_bands_rel:
            diff = reference_bands_rel[band] - source_bands_rel[band]
            gain = float(np.clip(diff * strength, -limit, limit))
            if abs(gain) >= 1.0:
                out.append({"band": band, "freq_hz": hz, "gain_db": round(gain, 1),
                            "type": "low shelf" if band == "sub" else "high shelf" if band == "air" else "peak",
                            "q": 0.9})
    return out
