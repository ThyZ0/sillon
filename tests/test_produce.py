import copy
import pathlib

import mido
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


@pytest.fixture(autouse=True)
def tmp_out(tmp_path, monkeypatch):
    monkeypatch.setattr(produce, "OUT", tmp_path)


def test_theory():
    assert produce.chord_notes("F#m", 0, False) == (6, [0, 3, 7])
    assert produce.chord_notes("VI", 6, True)[0] == 2          # VI de F#m = D
    assert produce.chord_notes("Bbmaj7", 0, False) == (10, [0, 4, 7, 11])
    assert produce.chord_notes("bVII", 0, False)[0] == 10
    with pytest.raises(ValueError):
        produce.chord_notes("H7", 0, False)


needs_packs = pytest.mark.skipif(not produce.PACKS.exists(), reason="samples FL absents")


@needs_packs
def test_produce_then_reanalyze():
    res = produce.produce(PLAN)
    assert pathlib.Path(res["midi"]).exists() and pathlib.Path(res["preview"]).exists()
    assert res["sections"] == ["Intro", "Hook"] and res["bars"] == 20
    st = reference.analyze_style(res["preview"])
    assert min(abs(st["bpm"] - 140), abs(st["bpm"] * 2 - 140), abs(st["bpm"] / 2 - 140)) < 2, st["bpm"]
    assert st["key"]["tonic"] in ("F#", "A"), st["key"]  # F#m ou son relatif
    assert -11.5 < st["sound"]["lufs_integrated"] < -8.5


@needs_packs
def test_midi_structure_and_bad_notes_clamped():
    plan = copy.deepcopy(PLAN)
    plan["tracks"][2] = {"name": "Lead", "sound": "bell", "role": "melody",
                         "notes": [{"pitch": 140, "start": 0, "length": 1, "velocity": 300}]}
    res = produce.produce(plan)
    mf = mido.MidiFile(res["midi"])
    meta = mf.tracks[0]
    assert any(m.type == "set_tempo" for m in meta)
    assert [m.text for m in meta if m.type == "marker"] == ["Intro", "Hook"]
    names = {}
    for tr in mf.tracks[1:]:
        name = next(m.name for m in tr if m.type == "track_name")
        notes = [m for m in tr if m.type == "note_on"]
        assert notes, name
        names[name] = notes
    assert {"Kick", "Snare", "Hat", "Pad", "808", "Lead"} <= set(names)
    assert all(m.channel == 9 for m in names["Kick"]) and all(m.channel == 0 for m in names["Pad"])
    assert all(0 <= m.note <= 127 and m.velocity <= 127 for m in names["Lead"])
