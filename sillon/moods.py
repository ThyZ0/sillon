"""Moteur d'ambiance : une humeur (sombre, triste, gore...) fixe la gamme, les grilles d'accords, la facon d'ecrire
la melodie, les sons, la batterie et la couleur. Sans ca, une prod "sombre" sortait souvent lumineuse :
grilles qui resolvent, melodies qui finissent sur la tonique, sons clairs.
"""
import copy
import random
import re

MOODS = {
    "sombre": {
        "keys": r"sombre|dark|noir|lourd|menac|inquiet|nuit|froid|wasting|drill",
        "mode": "phrygien", "minor": True,
        "progressions": [["i", "bII", "i", "bII"], ["i", "VI", "bII", "i"], ["i", "iv", "bII", "v"], ["i", "i", "VI", "v"]],
        "melody": {"contour": "descend", "tension": [1, 6, 8], "end": [7, 1], "octave": 4, "density": 0.4, "long": True},
        "sounds": {"chords": "piano", "chord_octave": 3, "lead": "piano", "lead_octave": 4, "pad": "choir_ooh"},
        "detune": -8, "bpm": (130, 150), "master": {"warmth": 0.15}, "texture": None,
    },
    "triste": {
        "keys": r"triste|sad|pleur|larme|melancol|mélancol|nostalg|seul|depress|dépress|cass|brise|brisé|emo",
        "mode": "mineur", "minor": True,
        "progressions": [["i", "VI", "iv", "v"], ["i", "v", "VI", "iv"], ["iv", "i", "v", "VI"], ["i", "iv", "VI", "v"]],
        "melody": {"contour": "descend", "tension": [8, 2], "end": [3, 7, 5], "octave": 5, "density": 0.35, "long": True},
        "sounds": {"chords": "piano", "chord_octave": 4, "lead": "piano", "lead_octave": 5, "pad": "strings"},
        "detune": -5, "bpm": (70, 90), "master": {}, "texture": {"type": "rain", "level_db": -36},
    },
    "gore": {
        "keys": r"gore|horror|horreur|memphis|phonk|satan|evil|sang|blood|creepy|flippant|demon|démon",
        "mode": "harmonique", "minor": True,
        "progressions": [["i", "bII", "i", "#vii°"], ["i", "i", "bII", "#iv°"], ["i", "VI", "bII", "#vii°"]],
        "melody": {"contour": "chromatic", "tension": [1, 6, 11], "end": [1, 6], "octave": 4, "density": 0.55, "long": False},
        "sounds": {"chords": "choir", "chord_octave": 3, "lead": "analogbell", "lead_octave": 5, "pad": "brass"},
        "detune": -25, "bpm": (130, 160), "master": {"warmth": 0.25, "lofi": 0.2}, "texture": {"type": "tape", "level_db": -32},
        "kit": {"perc": "808 Cowbell"}, "perc": "..x...x...x.x..x",
    },
    "melancolique": {
        "keys": r"nostalg|douce|doux|rêve|reve|ether|éthér|aerien|aérien|cloud|planant",
        "mode": "dorien", "minor": True,
        "progressions": [["i", "IV", "i", "IV"], ["i7", "IV7", "VImaj7", "v7"], ["ii7", "v7", "i7", "i7"]],
        "melody": {"contour": "arch", "tension": [9, 2], "end": [5, 3], "octave": 5, "density": 0.4, "long": True},
        "sounds": {"chords": "epiano", "chord_octave": 4, "lead": "glassbell", "lead_octave": 5, "pad": "pad"},
        "detune": -6, "bpm": (120, 145), "master": {"width": 1.3}, "texture": None,
    },
    "agressif": {
        "keys": r"agress|vener|vénèr|rage|hard|violent|energ|énerg|bang",
        "mode": "phrygien", "minor": True,
        "progressions": [["i", "i", "bII", "i"], ["i", "bVI", "bVII", "i"]],
        "melody": {"contour": "repeat", "tension": [1], "end": [1, 7], "octave": 4, "density": 0.7, "long": False},
        "sounds": {"chords": "brass", "chord_octave": 3, "lead": "lead", "lead_octave": 4, "pad": None},
        "detune": 0, "bpm": (140, 165), "master": {"warmth": 0.3}, "texture": None,
    },
    "joyeux": {
        "keys": r"joyeu|happy|heureux|ensoleil|summer|été|dansant|positif|feel ?good",
        "mode": "majeur", "minor": False,
        "progressions": [["I", "V", "vi", "IV"], ["I", "IV", "vi", "V"]],
        "melody": {"contour": "arch", "tension": [], "end": [0, 4], "octave": 5, "density": 0.55, "long": False},
        "sounds": {"chords": "piano", "chord_octave": 4, "lead": "pluck", "lead_octave": 5, "pad": "pad"},
        "detune": 0, "bpm": (95, 120), "master": {}, "texture": None,
    },
}
SCALES = {"mineur": [0, 2, 3, 5, 7, 8, 10], "phrygien": [0, 1, 3, 5, 7, 8, 10], "harmonique": [0, 2, 3, 5, 7, 8, 11],
          "dorien": [0, 2, 3, 5, 7, 9, 10], "majeur": [0, 2, 4, 5, 7, 9, 11]}


def match(text):
    t = (text or "").lower()
    for name, m in MOODS.items():
        if name in t or re.search(m["keys"], t):
            return name
    return None


def apply(plan, mood, seed=7):
    """Recolore un plan (modele de genre ou plan de l'IA) selon l'humeur. Ne touche pas aux notes ecrites a la main."""
    m = MOODS[mood]
    rng = random.Random(seed)
    p = copy.deepcopy(plan)
    key = p.get("key", "Am")
    tonic = re.match(r"^\s*([A-G][#b]?)", key).group(1)
    p["key"] = tonic + ("m" if m["minor"] else "")
    p["mood"] = mood
    p["progression"] = rng.choice(m["progressions"])
    lo, hi = m["bpm"]
    if not lo <= float(p.get("bpm", lo)) <= hi:
        p["bpm"] = round((lo + hi) / 2)
    snd = m["sounds"]
    for t in p.get("tracks", []):
        if t.get("role") == "chords" and not t.get("sample"):
            t["sound"], t["octave"] = snd["chords"], snd["chord_octave"]
            t["detune"] = m["detune"]
        elif t.get("role") == "melody" and not t.get("notes") and not t.get("sample"):
            t["sound"], t["octave"] = snd["lead"], snd["lead_octave"]
            t["detune"] = m["detune"]
            t["mood"] = mood
            t["density"] = m["melody"]["density"]
    if snd.get("pad") and not any(t.get("name") == "Nappe" for t in p.get("tracks", [])):
        p.setdefault("tracks", []).append({"name": "Nappe", "sound": snd["pad"], "role": "chords", "octave": 3,
                                           "rhythm": "sustain", "detune": m["detune"], "reverb": 0.4})
        for sec in p.get("sections", []):
            if sec.get("drums"):
                sec.setdefault("play", []).append("Nappe")
    if m.get("master"):
        p["master"] = dict(p.get("master") or {}, **m["master"])
    if m.get("texture"):
        p["texture"] = m["texture"]
    if m.get("kit"):
        p.setdefault("drums", {}).setdefault("kit", {}).update(m["kit"])
        for pat in p["drums"].get("patterns", {}).values():
            pat.setdefault("perc", m["perc"])
    return p
