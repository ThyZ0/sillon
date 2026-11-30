"""Mix vocal guide par la mesure : profil cible par style, ecarts mesures sur la voix SECHE, reglages calcules
(pas improvises), application verifiee, re-ecoute et preuve avant/apres.

Principe : chaque reglage a une cause mesuree. Rien n'est ajoute "pour faire joli".
"""
import re

import numpy as np

# Equilibre tonal de reference d'une voix lead mixee (dB relatifs a l'energie totale, bandes de audio.BANDS).
# Ordres de grandeur issus de voix pop/rap mixees ; on corrige partiellement l'ecart, jamais a 100 %.
BASE_PROFILE = {"sub": -30, "basses": -11, "bas-medium": -7, "medium": -3.5, "haut-medium": -8,
                "presence": -11, "brillance": -14, "air": -24}

STYLES = {
    "rap moderne": {"keys": "rap|trap|drill|moderne|present|devant|punch",
                    "tilt": {"bas-medium": -1.5, "presence": 2, "brillance": 1.5, "air": 2},
                    "hpf": 100, "ratio": 4.0, "comp_depth": 7, "attack_ms": 8, "release_ms": 80,
                    "reverb": 0.12, "decay_s": 1.2, "predelay_ms": 30, "delay": 0.12, "sat": 0.25, "vs_beat_db": 0.0},
    "aerien": {"keys": "aerien|aérien|ether|éthér|reve|rêve|large|planant|ambient|cloud",
               "tilt": {"bas-medium": -2, "brillance": 2.5, "air": 4},
               "hpf": 120, "ratio": 3.0, "comp_depth": 5, "attack_ms": 15, "release_ms": 120,
               "reverb": 0.35, "decay_s": 3.0, "predelay_ms": 60, "delay": 0.25, "sat": 0.1, "vs_beat_db": -1.5},
    "intime": {"keys": "intime|naturel|proche|doux|douce|acoustique|sec",
               "tilt": {"basses": 1, "presence": 1, "air": 1},
               "hpf": 80, "ratio": 2.5, "comp_depth": 4, "attack_ms": 20, "release_ms": 150,
               "reverb": 0.08, "decay_s": 1.0, "predelay_ms": 15, "delay": 0.0, "sat": 0.05, "vs_beat_db": 0.5},
    "sombre": {"keys": "sombre|dark|grave|lourd|melancol|mélancol|triste",
               "tilt": {"basses": 1, "presence": -1, "brillance": -2, "air": -2},
               "hpf": 90, "ratio": 3.5, "comp_depth": 6, "attack_ms": 12, "release_ms": 100,
               "reverb": 0.25, "decay_s": 2.4, "predelay_ms": 40, "delay": 0.18, "sat": 0.2, "vs_beat_db": -1.0},
    "agressif": {"keys": "agress|enerv|énerv|rage|sature|saturé|crie|hard",
                 "tilt": {"bas-medium": -1, "haut-medium": 2, "presence": 2.5},
                 "hpf": 110, "ratio": 6.0, "comp_depth": 9, "attack_ms": 4, "release_ms": 60,
                 "reverb": 0.1, "decay_s": 1.0, "predelay_ms": 20, "delay": 0.08, "sat": 0.5, "vs_beat_db": 0.5},
    "lofi": {"keys": "lofi|lo-fi|vintage|vieux|cassette|radio|telephone|téléphone",
             "tilt": {"basses": -6, "bas-medium": 1, "medium": 3, "brillance": -5, "air": -10},
             "hpf": 300, "ratio": 4.0, "comp_depth": 7, "attack_ms": 10, "release_ms": 90,
             "reverb": 0.15, "decay_s": 1.4, "predelay_ms": 20, "delay": 0.1, "sat": 0.45, "vs_beat_db": -1.0},
}


def pick_style(text):
    t = (text or "").lower()
    for name, s in STYLES.items():
        if name in t or re.search(s["keys"], t):
            return name
    return "rap moderne"


# ---------------------------------------------------------------- reconnaissance des parametres (FR / EN)
PARAM_KEYS = {  # motifs SANS accents (les noms sont normalises), FR + EN ; verifies sur FL 21 en francais
    "comp_threshold": r"seuil|threshold",
    "comp_ratio": r"ratio",
    "comp_attack": r"attaque|attack",
    "comp_release": r"relach|release",
    "comp_gain": r"^gain|output|makeup",
    "rev_wet": r"niveau de wet|^wet|mouill|reverb level",
    "rev_dry": r"niveau de dry|^dry|^sec",
    "rev_decay": r"temps de descente|declin|decay|duree",
    "rev_predelay": r"pre.?delai|pre.?delay",
    "rev_size": r"taille|size",
    "rev_lowcut": r"coupure des basses|coupe.?bas|low.?cut",
    "rev_highcut": r"coupe.?haut|high.?cut",
}


def plain(text):
    """'Relâchement' (meme avec accents combines) -> 'relachement'."""
    import unicodedata
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


def find_param(params, key, unit=None):
    """params = sortie de plugin_params. Renvoie l'index du parametre correspondant, ou None."""
    rx = re.compile(PARAM_KEYS[key])
    cands = [p for p in params if rx.search(plain(p["name"]))]
    if unit:
        with_unit = [p for p in cands if unit in plain(p.get("display"))]
        cands = with_unit or cands
    return cands[0]["index"] if cands else None


# ---------------------------------------------------------------- calcul du plan
def band_deviation(meas_bands, style):
    tgt = dict(BASE_PROFILE)
    for k, v in STYLES[style]["tilt"].items():
        tgt[k] += v
    # on compare des formes : on retire l'ecart moyen pour ne pas confondre niveau global et equilibre
    keys = [k for k in tgt if k in meas_bands and k != "sub"]
    off = np.mean([meas_bands[k] - tgt[k] for k in keys])
    return {k: round(float(tgt[k] - (meas_bands[k] - off)), 1) for k in keys}, tgt


def plan(meas, style, chain):
    """meas = audio.analyze de la voix seche ; chain = {slot: nom du plugin}. -> liste de decisions."""
    st = STYLES[style]
    dev, target = band_deviation(meas.get("bands_db_rel", {}), style)
    steps, missing = [], []
    eq_slot = next((s for s, n in chain.items() if "parametric eq 2" in n.lower()), None)
    comp_slot = next((s for s, n in chain.items() if n.lower() in ("fruity compressor",)), None)
    rev_slot = next((s for s, n in chain.items() if "reeverb 2" in n.lower() or "luxeverb" in n.lower()), None)

    def eq(band, level=None, freq=None, width=None, kind=None, why=""):
        # Fruity Parametric EQ 2 (verifie en reel) : niveaux 0-6, frequences 7-13, largeurs 14-20, types 21-27
        b = band - 1
        if level is not None:
            steps.append({"slot": eq_slot, "param": b, "target": round(level, 1), "why": why, "what": "EQ bande %d niveau" % band})
        if freq is not None:
            steps.append({"slot": eq_slot, "param": 7 + b, "target": round(freq), "why": why, "what": "EQ bande %d frequence" % band})
        if width is not None:
            steps.append({"slot": eq_slot, "param": 14 + b, "target": width, "why": why, "what": "EQ bande %d largeur" % band})

    if eq_slot is None:
        missing.append("Fruity Parametric EQ 2")
    else:
        low = meas.get("bands_db_rel", {}).get("sub", -40)
        hpf = st["hpf"] + (20 if low > -22 else 0)
        eq(1, freq=hpf, why="coupe le grave inutile (sub mesure %.0f dB rel.)" % low)
        mud = float(np.clip(dev.get("bas-medium", 0) * 0.6, -4, 2))
        if abs(mud) >= 1:
            eq(2, level=mud, freq=300, width=45, why="bas-medium %+.1f dB par rapport a la cible %s" % (-dev["bas-medium"], style))
        # seulement les resonances FIXES (presentes quelle que soit la note chantee), coupe douce : on corrige,
        # on ne creuse pas la voix (le spectre moyen d'une voix chantee montre surtout ses notes)
        res = [r for r in meas.get("stable_resonances", []) if 150 <= r["hz"] <= 6000][:2]
        for k, r in enumerate(res):
            eq(3 + k, level=-2.5, freq=r["hz"], width=18,
               why="resonance fixe a %d Hz (presente %d %% du temps, quelle que soit la note)" % (r["hz"], r["presence"] * 100))
        pres = float(np.clip(dev.get("presence", 0) * 0.6, -3, 3))
        if abs(pres) >= 1:
            eq(5, level=pres, freq=4000, width=40, why="presence %+.1f dB vs cible (intelligibilite)" % (-dev["presence"]))
        sib = (meas.get("sibilance") or {}).get("sibilant_frames_ratio", 0)
        if sib > 0.08:
            eq(6, level=-min(6.0, 2 + sib * 20), freq=7000, width=30,
               why="sibilances sur %.0f %% des passages forts (adoucit les S)" % (sib * 100))
        air = float(np.clip(dev.get("air", 0) * 0.6, -4, 4))
        if abs(air) >= 1:
            eq(7, level=air, freq=12000, why="air %+.1f dB vs cible %s" % (-dev["air"], style))
    if comp_slot is None:
        missing.append("Fruity Compressor")
    else:
        crest = meas.get("crest_factor_db", 15)
        rms = meas.get("rms_dbfs", -20)
        # seuil sous le niveau moyen : plus la voix est dynamique, plus on comprime
        depth = st["comp_depth"] + max(0, crest - 16) * 0.5
        steps += [{"slot": comp_slot, "key": "comp_threshold", "unit": "db", "target": round(rms + 6 - depth, 1),
                   "what": "Compresseur seuil", "why": "facteur de crete %.1f dB -> ~%.0f dB de reduction visee" % (crest, depth)},
                  {"slot": comp_slot, "key": "comp_ratio", "target": st["ratio"], "what": "Compresseur ratio", "why": "style %s" % style},
                  {"slot": comp_slot, "key": "comp_attack", "unit": "ms", "target": st["attack_ms"], "what": "Compresseur attaque",
                   "why": "laisse passer l'attaque des syllabes" if st["attack_ms"] >= 10 else "tient les pics (style %s)" % style},
                  {"slot": comp_slot, "key": "comp_release", "unit": "ms", "target": st["release_ms"], "what": "Compresseur relachement",
                   "why": "suit le debit de la voix"}]
    if rev_slot is None:
        if st["reverb"] >= 0.15:
            missing.append("Fruity Reeverb 2 (style %s : reverb necessaire)" % style)
    else:
        steps += [{"slot": rev_slot, "key": "rev_decay", "unit": "s", "target": st["decay_s"], "what": "Reverb declin", "why": "espace %s" % style},
                  {"slot": rev_slot, "key": "rev_predelay", "unit": "ms", "target": st["predelay_ms"], "what": "Reverb pre-delai",
                   "why": "separe la voix de sa reverb (intelligibilite)"},
                  {"slot": rev_slot, "key": "rev_lowcut", "unit": "hz", "target": 250, "what": "Reverb coupe-bas", "why": "reverb sans boue"},
                  {"slot": rev_slot, "key": "rev_wet", "value": min(0.6, st["reverb"] * 1.6), "what": "Reverb niveau", "why": "dose %s" % style}]
    return {"style": style, "target_profile": target, "deviation_db": dev, "steps": steps, "missing_plugins": missing}


def verdict(before, after, style):
    """Compare la voix avant/apres : l'ecart a la cible a-t-il diminue ?"""
    d0, _ = band_deviation(before.get("bands_db_rel", {}), style)
    d1, _ = band_deviation(after.get("bands_db_rel", {}), style)
    e0 = float(np.mean([abs(v) for v in d0.values()])) if d0 else 0
    e1 = float(np.mean([abs(v) for v in d1.values()])) if d1 else 0
    s0 = (before.get("sibilance") or {}).get("sibilant_frames_ratio", 0)
    s1 = (after.get("sibilance") or {}).get("sibilant_frames_ratio", 0)
    return {"tonal_error_db": [round(e0, 1), round(e1, 1)], "improved": e1 < e0,
            "sibilance": [s0, s1], "crest_factor_db": [before.get("crest_factor_db"), after.get("crest_factor_db")],
            "per_band_error_after": d1}


# ---------------------------------------------------------------- profil d'une voix de reference
def reverb_estimate(x, sr):
    """Reverb d'une voix : apres chaque fin de phrase (chute brutale du niveau), combien de son traine et combien de
    temps. -> (niveau de la traine en dB sous la phrase, duree de decroissance approx. en s)."""
    m = x.mean(1) if x.ndim > 1 else x
    fr = int(0.02 * sr)
    n = len(m) // fr
    if n < 50:
        return None, None
    lv = 10 * np.log10((m[: n * fr].reshape(n, fr) ** 2).mean(1) + 1e-12)
    loud = np.percentile(lv, 80)
    tails, decays = [], []
    for i in range(5, n - 25):
        if lv[i - 1] > loud - 6 and lv[i + 2] < lv[i - 1] - 12:  # fin de phrase nette
            seg = lv[i + 2: i + 25]                               # ~460 ms apres
            tails.append(float(np.mean(seg[:5]) - lv[i - 1]))
            below = np.where(seg < lv[i - 1] - 40)[0]
            decays.append(((below[0] if len(below) else len(seg)) + 2) * 0.02)
    if len(tails) < 3:
        return None, None
    return round(float(np.median(tails)), 1), round(float(np.median(decays)), 2)


def reference_profile(meas, x, sr):
    """Profil cible tire d'une vraie voix de reference (separee d'un morceau)."""
    tail, decay = reverb_estimate(x, sr)
    return {"bands": meas.get("bands_db_rel", {}), "crest_factor_db": meas.get("crest_factor_db"),
            "sibilance": (meas.get("sibilance") or {}).get("sibilant_frames_ratio"),
            "reverb_tail_db": tail, "reverb_decay_s": decay}


def plan_to_reference(meas, profile, chain, dry_reverb=(None, None)):
    """Comme plan(), mais la cible est la voix de reference mesuree (et non un profil de style generique)."""
    base = plan(meas, "intime", chain)  # squelette (passe-haut, resonances fixes, sibilances) sans couleur de style
    steps = [s for s in base["steps"] if s["what"].startswith(("EQ bande 1", "EQ bande 3", "EQ bande 4", "EQ bande 6"))]
    keys = [k for k in profile["bands"] if k in meas.get("bands_db_rel", {}) and k != "sub"]
    off = np.mean([meas["bands_db_rel"][k] - profile["bands"][k] for k in keys]) if keys else 0
    dev = {k: round(float(profile["bands"][k] - (meas["bands_db_rel"][k] - off)), 1) for k in keys}
    eq_slot = next((s for s, n in chain.items() if "parametric eq 2" in n.lower()), None)
    if eq_slot is not None:
        for band, idx, hz, width in (("bas-medium", 1, 300, 45), ("presence", 4, 4000, 40), ("air", 6, 12000, None)):
            g = float(np.clip(dev.get(band, 0) * 0.7, -4, 4))
            if abs(g) >= 1:
                steps.append({"slot": eq_slot, "param": idx, "target": round(g, 1), "what": "EQ bande %d niveau" % (idx + 1),
                              "why": "%s %+.1f dB pour rejoindre la voix de reference" % (band, dev[band])})
                steps.append({"slot": eq_slot, "param": 7 + idx, "target": hz, "what": "EQ bande %d frequence" % (idx + 1),
                              "why": "idem"})
    comp_slot = next((s for s, n in chain.items() if n.lower() == "fruity compressor"), None)
    if comp_slot is not None and profile.get("crest_factor_db") and meas.get("crest_factor_db"):
        need = max(0.0, meas["crest_factor_db"] - profile["crest_factor_db"])  # dB de dynamique a enlever
        ratio = 2.0 + min(4.0, need / 2)
        steps += [{"slot": comp_slot, "key": "comp_threshold", "unit": "db",
                   "target": round(meas.get("rms_dbfs", -20) + 6 - need * 1.3, 1), "what": "Compresseur seuil",
                   "why": "voix %.1f dB de crete vs %.1f dB dans la reference : ~%.0f dB a resserrer"
                          % (meas["crest_factor_db"], profile["crest_factor_db"], need)},
                  {"slot": comp_slot, "key": "comp_ratio", "target": round(ratio, 1), "what": "Compresseur ratio",
                   "why": "compression comparable a la reference"}]
    rev_slot = next((s for s, n in chain.items() if "reeverb 2" in n.lower() or "luxeverb" in n.lower()), None)
    if rev_slot is not None and profile.get("reverb_decay_s"):
        wet = float(np.clip(0.1 + (profile["reverb_tail_db"] + 30) / 60, 0.05, 0.45)) if profile.get("reverb_tail_db") is not None else 0.25
        steps += [{"slot": rev_slot, "key": "rev_decay", "unit": "s", "target": round(max(0.6, profile["reverb_decay_s"] * 2.5), 1),
                   "what": "Reverb declin", "why": "traine mesuree sur la reference : %.2f s" % profile["reverb_decay_s"]},
                  {"slot": rev_slot, "key": "rev_wet", "value": round(wet, 2), "what": "Reverb niveau",
                   "why": "niveau de traine de la reference : %s dB sous la voix" % profile["reverb_tail_db"]}]
    return {"style": "reference", "target_profile": profile, "deviation_db": dev, "steps": steps,
            "missing_plugins": base["missing_plugins"]}


# ---------------------------------------------------------------- plusieurs voix (lead, doubles, backs, adlibs)
GROUP_RULES = {"lead": (0.0, [0.0]), "double": (-7.0, [-0.35, 0.35]), "back": (-10.0, [-0.6, 0.6]),
               "adlib": (-9.0, [0.45, -0.45])}


def group_plan(levels, roles):
    """levels = {piste: LUFS mesure en solo}, roles = {piste: lead|double|back|adlib}.
    -> [(piste, changement de volume dB, pan)] : niveaux relatifs et placement stereo d'un mix pro."""
    leads = [t for t, r in roles.items() if r == "lead" and levels.get(t) is not None]
    if not leads:
        return []
    ref = levels[leads[0]]
    out, seen = [], {}
    for t, r in roles.items():
        if levels.get(t) is None or r not in GROUP_RULES:
            continue
        rel, pans = GROUP_RULES[r]
        k = seen.get(r, 0)
        seen[r] = k + 1
        out.append((t, round(float(np.clip(ref + rel - levels[t], -15, 15)), 1), pans[k % len(pans)]))
    return out
