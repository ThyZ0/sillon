"""Modeles de genre : groove de batterie, kit, sons, harmonie, arrangement et mix propres a chaque style.

Un modele donne un plan complet et coherent ; l'assistant le personnalise (melodie ecrite a la main, variations),
au lieu de partir de zero et de produire quelque chose de generique.
"""
import copy

H = "x.x.x.x.x.x.x.x."  # hats en croches


def arrangement(play_full, play_verse, intro, length="short"):
    if length == "short":
        return [{"name": "Intro", "bars": 4, "play": intro, "energy": 0.4},
                {"name": "Hook", "bars": 8, "drums": "main", "play": play_full, "energy": 1.0},
                {"name": "Couplet", "bars": 8, "drums": "verse", "play": play_verse, "energy": 0.75},
                {"name": "Hook 2", "bars": 8, "drums": "main", "play": play_full, "energy": 1.0}]
    return [{"name": "Intro", "bars": 8, "play": intro, "energy": 0.4},
            {"name": "Hook", "bars": 8, "drums": "main", "play": play_full, "energy": 1.0},
            {"name": "Couplet 1", "bars": 16, "drums": "verse", "play": play_verse, "energy": 0.75},
            {"name": "Hook", "bars": 8, "drums": "main", "play": play_full, "energy": 1.0},
            {"name": "Couplet 2", "bars": 16, "drums": "verse", "play": play_verse, "energy": 0.8},
            {"name": "Pont", "bars": 4, "play": intro, "energy": 0.5},
            {"name": "Hook final", "bars": 8, "drums": "main", "play": play_full, "energy": 1.0},
            {"name": "Outro", "bars": 4, "play": intro, "energy": 0.3, "fill": False}]


GENRES = {
    "trap": {
        "keys": "trap|travis|future|metro|21 savage",
        "bpm": 140, "key": "C#m", "swing": 0.0, "progression": ["i", "VI", "III", "VII"],
        "kit": {"kick": "Basic 808 Kick", "clap": "Basic 808 Clap", "hat": "808 CH", "openhat": "808 OH", "crash": "808 Crash"},
        "patterns": {"main": {"kick": "x.....x...x.......x...x..x......", "clap": "........x...............x.......",
                              "hat": "x.x.x.x.x.x.x.x.x.x.x.x.r.x.x4x.", "openhat": "..............x...............x."},
                     "verse": {"kick": "x.........x.....x.....x...x.....", "clap": "........x...............x.......",
                               "hat": "x.x.x.x.x.x.x3x.x.x.x.x.x.x.x.x."}},
        "tracks": [{"name": "Piano", "sound": "piano", "role": "chords", "octave": 4, "rhythm": "sustain", "voicing": "spread"},
                   {"name": "Bell", "sound": "musicbox", "role": "melody", "auto": True, "octave": 5, "reverb": 0.35},
                   {"name": "808", "sound": "808", "role": "bass", "mode": "808"}],
        "intro": ["Piano", "Bell"], "verse": ["Piano", "808"], "lufs": -9, "master": {"warmth": 0.2}},
    "drill": {
        "keys": "drill|uk drill|ny drill|fr drill|pop smoke|central cee|gazo|ziak|freeze",
        "bpm": 142, "key": "Fm", "swing": 0.0, "progression": ["i", "VI", "iv", "V"],
        "kit": {"kick": "FLS_Kick 05", "snare": "FLS_Snare 04a", "hat": "FLS_Hatcl 02", "perc": "Grv Perc 04", "openhat": "FLS_Hatop 02"},
        # groove drill : snare sur le 3 + contretemps en 2e mesure, hats en "glissade", kicks rares et decales
        "patterns": {"main": {"kick": "x.........x.......x.......x.....", "snare": "........x..........x....x.......",
                              "hat": "x..x..x.x..x..x.x..x..x.r.x..x..", "perc": "...x.........x.....x.......x...."},
                     "verse": {"kick": "x.........x.......x.............", "snare": "........x...............x.......",
                               "hat": "x..x..x.x..x..x.x..x..x.x..x..x."}},
        "tracks": [{"name": "Piano", "sound": "piano", "role": "chords", "octave": 4, "rhythm": "x.......x..x....", "voicing": "spread"},
                   {"name": "Cordes", "sound": "strings", "role": "chords", "octave": 3, "rhythm": "sustain"},
                   {"name": "Lead", "sound": "piano", "role": "melody", "auto": True, "octave": 5, "reverb": 0.3},
                   {"name": "808", "sound": "808", "role": "bass", "mode": "808"}],
        "intro": ["Cordes", "Lead"], "verse": ["Piano", "808", "Cordes"], "lufs": -9, "master": {"warmth": 0.25},
        "tips": "808 a slides (notes explicites avec \"slide\": true vers la quinte/l'octave), gamme mineure harmonique (V majeur)."},
    "boom bap": {
        "keys": "boom ?bap|90s|old ?school|dilla|nas|griselda|dj premier",
        "bpm": 90, "key": "Dm", "swing": 0.22, "progression": ["i7", "iv7", "VImaj7", "V7"],
        "kit": {"kick": "FPC 3 Kick", "snare": "FPC Snare 3", "hat": "FPC_ClHH_GCsta_001", "rim": "FPC Rim"},
        "patterns": {"main": {"kick": "x.......x.x.....", "snare": "....x..o....x...", "hat": "x.x.x.x.x.x.x.x."},
                     "verse": {"kick": "x.......x.x..x..", "snare": "....x.......x..o", "hat": "x.x.x.xox.x.x.x."}},
        "tracks": [{"name": "Rhodes", "sound": "epiano", "role": "chords", "octave": 4, "rhythm": "sustain"},
                   {"name": "Basse", "sound": "sub", "role": "bass", "mode": "roots", "octave": 1},
                   {"name": "Lead", "sound": "flute", "role": "melody", "auto": True, "octave": 5, "density": 0.4}],
        "intro": ["Rhodes"], "verse": ["Rhodes", "Basse"], "lufs": -11, "texture": {"type": "vinyl", "level_db": -34},
        "master": {"warmth": 0.35, "lofi": 0.15}, "sidechain": False},
    "lofi": {
        "keys": "lo-?fi|chill|study|chillhop|jazzy",
        "bpm": 82, "key": "F", "swing": 0.25, "progression": ["ii7", "V7", "Imaj7", "vi7"],
        "kit": {"kick": "Dead Kick back 1", "snare": "Filtered Snare 1", "hat": "Ekit 3 Hat", "rim": "FLS_Rim 01"},
        "patterns": {"main": {"kick": "x......x..x.....", "snare": "....x.......x...", "hat": "x.o.x.o.x.o.x.o."},
                     "verse": {"kick": "x.........x.....", "rim": "....x.......x...", "hat": "x.o.x.o.x.o.x.o."}},
        "tracks": [{"name": "Rhodes", "sound": "epiano", "role": "chords", "octave": 4, "rhythm": "sustain"},
                   {"name": "Guitare", "sound": "guitar", "role": "melody", "auto": True, "octave": 4, "density": 0.4},
                   {"name": "Basse", "sound": "sub", "role": "bass", "mode": "roots", "octave": 1}],
        "intro": ["Rhodes"], "verse": ["Rhodes", "Basse"], "lufs": -13, "texture": {"type": "vinyl", "level_db": -30},
        "master": {"lofi": 0.45, "warmth": 0.3}, "sidechain": False},
    "rnb": {
        "keys": "r&?n&?b|rnb|soul|the weeknd|sza|brent|bryson|tory",
        "bpm": 68, "key": "Ebm", "swing": 0.1, "progression": ["VImaj7", "v7", "i7", "iv7"],
        "kit": {"kick": "FLS_Kick 02", "clap": "Grv Clap 03", "rim": "FLS_Rim 01", "hat": "Ekit 1 Hat"},
        "patterns": {"main": {"kick": "x......x.x......", "clap": "....x.......x...", "hat": "x.x.x.x.x.x4x.x.", "rim": "..........x....."},
                     "verse": {"kick": "x......x........", "rim": "....x.......x...", "hat": "x.x.x.x.x.x.x.x."}},
        "tracks": [{"name": "Rhodes", "sound": "epiano", "role": "chords", "octave": 4, "rhythm": "sustain", "voicing": "spread"},
                   {"name": "Pad", "sound": "pad", "role": "chords", "octave": 3, "rhythm": "sustain"},
                   {"name": "808", "sound": "808", "role": "bass", "mode": "808"}],
        "intro": ["Rhodes", "Pad"], "verse": ["Rhodes", "808"], "lufs": -11, "master": {"warmth": 0.2, "width": 1.2}},
    "afro": {
        "keys": "afro|amapiano|burna|wizkid|tems|ayra|dancehall",
        "bpm": 106, "key": "G", "swing": 0.12, "progression": ["vi", "IV", "I", "V"],
        "kit": {"kick": "DNC_Kick_2", "rim": "FLS_Rim 02", "perc": "808 Conga", "shaker": "RD_Shaker", "hat": "DNC_Hat_2"},
        "patterns": {"main": {"kick": "x.....x...x.....", "rim": "...x..x...x..x..", "perc": "..x...x..x.x..x.",
                              "shaker": "xoxoxoxoxoxoxoxo", "hat": "..x...x...x...x."},
                     "verse": {"kick": "x.....x...x.....", "rim": "...x..x...x..x..", "shaker": "xoxoxoxoxoxoxoxo"}},
        "tracks": [{"name": "Guitare", "sound": "guitar", "role": "chords", "octave": 4, "rhythm": "x..x..x...x..x.."},
                   {"name": "Basse", "sound": "sub", "role": "bass", "mode": "roots", "octave": 1},
                   {"name": "Lead", "sound": "pluck", "role": "melody", "auto": True, "octave": 5}],
        "intro": ["Guitare"], "verse": ["Guitare", "Basse"], "lufs": -9, "master": {"width": 1.2}, "sidechain": False},
    "house": {
        "keys": "house|deep house|tech ?house|club|dance",
        "bpm": 124, "key": "Am", "swing": 0.08, "progression": ["vi", "IV", "I", "V"],
        "kit": {"kick": "DNC_ClubKick", "clap": "DNC_Clap_3", "hat": "DNC_Hat", "openhat": "909 OH"},
        "patterns": {"main": {"kick": "x...x...x...x...", "clap": "....x.......x...", "hat": "x.x.x.x.x.x.x.x.", "openhat": "..x...x...x...x."},
                     "verse": {"kick": "x...x...x...x...", "openhat": "..x...x...x...x."}},
        "tracks": [{"name": "Stabs", "sound": "pad", "role": "chords", "octave": 4, "rhythm": "..x..x....x..x.."},
                   {"name": "Basse", "sound": "lead", "role": "bass", "mode": "octaves", "octave": 2},
                   {"name": "Lead", "sound": "pluck", "role": "melody", "auto": True, "octave": 5}],
        "intro": ["Stabs"], "verse": ["Stabs", "Basse"], "lufs": -8, "master": {"width": 1.3}},
    "rage": {
        "keys": "rage|playboi carti|carti|ken carson|destroy lonely|opium|hyperpop",
        "bpm": 160, "key": "Bm", "swing": 0.0, "progression": ["i", "i", "VI", "VII"],
        "kit": {"kick": "808 Kick", "snare": "909 Snare", "hat": "909 CH 1", "openhat": "909 OH"},
        "patterns": {"main": {"kick": "x.....x...x...x...x.x.....x.....", "snare": "........x...............x.......",
                              "hat": H + H, "openhat": "......x.......x......x.......x."},
                     "verse": {"kick": "x.........x.....x.........x.....", "snare": "........x...............x.......", "hat": H + H}},
        "tracks": [{"name": "Synth", "sound": "lead", "role": "melody", "auto": True, "octave": 5, "density": 0.6, "reverb": 0.2},
                   {"name": "Nappe", "sound": "pad", "role": "chords", "octave": 4, "rhythm": "sustain"},
                   {"name": "808", "sound": "808", "role": "bass", "mode": "808"}],
        "intro": ["Synth"], "verse": ["Nappe", "808"], "lufs": -7, "master": {"warmth": 0.5, "width": 1.2}},
    "cloud": {
        "keys": "cloud|ambient|plug|pluggnb|ethere|éthéré|atmosph|aerien|aérien",
        "bpm": 130, "key": "Abm", "swing": 0.05, "progression": ["i", "VI", "III", "VII"],
        "kit": {"kick": "Basic 808 Kick", "clap": "Grv Snareclap 05", "hat": "FLS_Hatcl 05", "openhat": "FLS_Hatop 05"},
        "patterns": {"main": {"kick": "x.........x.....x.....x.........", "clap": "........x...............x.......",
                              "hat": "x.x.x.x.x.x.x.x.x.x.x.x.x3x.x.x."},
                     "verse": {"kick": "x.........x.....", "clap": "........x.......", "hat": "x...x...x...x..."}},
        "tracks": [{"name": "Pad", "sound": "pad", "role": "chords", "octave": 4, "rhythm": "sustain", "voicing": "spread", "reverb": 0.5},
                   {"name": "Boite", "sound": "musicbox", "role": "melody", "auto": True, "octave": 6, "reverb": 0.5},
                   {"name": "Voix", "role": "melody", "sample": "Laurie Webb Ahh", "root": 60, "auto": True, "octave": 5, "density": 0.3},
                   {"name": "808", "sound": "808", "role": "bass", "mode": "808"}],
        "intro": ["Pad", "Boite"], "verse": ["Pad", "808", "Voix"], "lufs": -10,
        "texture": {"type": "rain", "level_db": -32}, "master": {"width": 1.4}},
    "jersey": {
        "keys": "jersey|club|sexy drill|bounce",
        "bpm": 142, "key": "Gm", "swing": 0.0, "progression": ["i", "VII", "VI", "VII"],
        "kit": {"kick": "DNC_Kick_3", "clap": "DNC_Clap_2", "hat": "DNC_Hat_3"},
        "patterns": {"main": {"kick": "x..x..x...x.x.x.", "clap": "....x.......x...", "hat": "..x...x...x...x."},
                     "verse": {"kick": "x..x..x...x.....", "clap": "....x.......x..."}},
        "tracks": [{"name": "Chop", "role": "melody", "sample": "Laurie Webb", "root": 60, "auto": True, "octave": 5},
                   {"name": "Synth", "sound": "pluck", "role": "chords", "octave": 4, "rhythm": "x..x..x.........", "voicing": "spread"},
                   {"name": "808", "sound": "808", "role": "bass", "mode": "808"}],
        "intro": ["Synth"], "verse": ["Synth", "808"], "lufs": -8},
    "pop": {
        "keys": "pop|variet|variét|radio|tube|commercial",
        "bpm": 112, "key": "D", "swing": 0.0, "progression": ["I", "V", "vi", "IV"],
        "kit": {"kick": "FLS_Kick 04", "snare": "FLS_Snare 06a", "clap": "FLS_Clap 05", "hat": "FLS_Hatcl 04"},
        "patterns": {"main": {"kick": "x.......x.x.....", "snare": "....x.......x...", "clap": "....x.......x...", "hat": H},
                     "verse": {"kick": "x.......x.......", "snare": "....x.......x...", "hat": "x...x...x...x..."}},
        "tracks": [{"name": "Piano", "sound": "piano", "role": "chords", "octave": 4, "rhythm": "x..x..x.x..x..x."},
                   {"name": "Pad", "sound": "strings", "role": "chords", "octave": 4, "rhythm": "sustain"},
                   {"name": "Basse", "sound": "sub", "role": "bass", "mode": "octaves", "octave": 1},
                   {"name": "Lead", "sound": "pluck", "role": "melody", "auto": True, "octave": 5}],
        "intro": ["Piano"], "verse": ["Piano", "Basse"], "lufs": -9, "master": {"width": 1.2}},
}


def match(text):
    import re
    t = (text or "").lower()
    for name, g in GENRES.items():
        if name in t or re.search(g["keys"], t):
            return name
    return None


# snares modernes (pack ModeAudio) superposees au clap / a la snare d'origine : plus de corps et de claquant
MODERN_SNARE = {"trap": "Power Snare 20", "drill": "Fracture Snare 07", "boom bap": "Hyper GoldenDays Snare 02",
                "lofi": "MA Cirrus Snare", "rnb": "Hyper WinterBeach Snare 01", "afro": "HouseGen Snare 03",
                "house": "HouseGen Snare 09", "rage": "Power CrunchSnare 05", "cloud": "MA SnowSteps Snare",
                "jersey": "HouseGen Snare 07", "pop": "Power Snare 11"}


def template(genre, key=None, bpm=None, name=None, length="short", seed=7):
    g = copy.deepcopy(GENRES[genre])
    g["kit"]["snare"] = MODERN_SNARE.get(genre, g["kit"].get("snare"))
    for pat in g["patterns"].values():  # la snare double le clap quand le genre n'en a pas
        if "snare" not in pat and "clap" in pat:
            pat["snare"] = pat["clap"]
    full = [t["name"] for t in g["tracks"]]
    plan = {"name": name or "Prod %s" % genre, "bpm": bpm or g["bpm"], "key": key or g["key"], "swing": g["swing"],
            "seed": seed, "target_lufs": g["lufs"], "progression": g["progression"], "sidechain": g.get("sidechain", True),
            "drums": {"kit": g["kit"], "patterns": g["patterns"], "crash": True, "riser": True, "variation": True},
            "tracks": g["tracks"], "sections": arrangement(full, g["verse"], g["intro"], length)}
    for k in ("texture", "master"):
        if g.get(k):
            plan[k] = g[k]
    return {"genre": genre, "plan": plan, "tips": g.get("tips", ""),
            "next": "Ecris toi-meme la melodie (`notes` sur 4 mesures, dans la tonalite) pour remplacer `auto`, "
                    "adapte progression/sons a la demande, puis create_production."}
