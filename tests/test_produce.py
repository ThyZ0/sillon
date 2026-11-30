import pathlib

import pytest

from sillon import produce, reference

PLAN = {
    "name": "test_sillon_roundtrip", "bpm": 140, "key": "F#m", "swing": 0, "seed": 3,
    "progression": ["i", "VI", "III", "VII"],
    "drums": {"patterns": {"main": {"kick": "x.........x.....", "snare": "....x.......x...", "hat": "x.x.x.x.x.x.x.x."}}},
    "tracks": [{"name": "Pad", "sound": "pad", "role": "chords"},
               {"name": "808", "sound": "808", "role": "bass"},
               {"name": "Lead", "sound": "bell", "role": "melody", "auto": True}],
    "sections": [{"name": "Intro", "bars": 4, "play": ["Pad"]},
                 {"name": "Hook", "bars": 16, "drums": "main", "play": ["Pad", "808", "Lead"]}],
}


def test_theory():
    assert produce.chord_notes("F#m", 0, False) == (6, [0, 3, 7])
    assert produce.chord_notes("VI", 6, True)[0] == 2          # VI de F#m = D
    assert produce.chord_notes("Bbmaj7", 0, False) == (10, [0, 4, 7, 11])
    assert produce.chord_notes("bVII", 0, False)[0] == 10
    with pytest.raises(ValueError):
        produce.chord_notes("H7", 0, False)


@pytest.mark.skipif(not produce.PACKS.exists(), reason="samples FL absents")
def test_produce_then_reanalyze():
    res = produce.produce(PLAN)
    assert pathlib.Path(res["midi"]).exists() and pathlib.Path(res["preview"]).exists()
    assert res["sections"] == ["Intro", "Hook"] and res["bars"] == 20
    st = reference.analyze_style(res["preview"])
    assert min(abs(st["bpm"] - 140), abs(st["bpm"] * 2 - 140), abs(st["bpm"] / 2 - 140)) < 2, st["bpm"]
    assert st["key"]["tonic"] in ("F#", "A"), st["key"]  # F#m ou son relatif
    assert -11.5 < st["sound"]["lufs_integrated"] < -8.5
