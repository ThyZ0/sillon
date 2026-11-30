import numpy as np

from sillon import doctor

SR = 44100


def tone(freq, amp=0.3, secs=2):
    t = np.arange(SR * secs) / SR
    return amp * np.sin(2 * np.pi * freq * t)


def test_masking_finds_vocal_conflict_and_prioritizes_voice():
    profiles = {3: doctor.band_levels(tone(1000) + tone(3000, 0.1), SR),
                5: doctor.band_levels(tone(1100) + tone(80, 0.05), SR),
                7: doctor.band_levels(tone(60, 0.5), SR)}
    names = {3: "Voix lead", 5: "Synth", 7: "808"}
    issues = doctor.diagnose(None, {}, profiles, names)
    top = issues[0]
    assert top["priority"] == 1 and "medium" in top["problem"] and "Synth" in top["action"] and "voix prioritaire" in top["action"]
    assert not any("808" in i["problem"] and "medium" in i["problem"] for i in issues)


def test_master_flags():
    master = {"true_peak_dbtp": 0.4, "clipped_samples": 12, "stereo": {"correlation": 0.05},
              "bands_db_rel": {"sub": -1.0, "basses": -3, "presence": -12}, "crest_factor_db": 5, "loudness_range_lu": 1.2}
    probs = [i["problem"] for i in doctor.diagnose(master, {0: {"peak_db": 1.2, "clipping": True}}, {}, {0: "Master"})]
    assert "Le master sature" in probs and any("phase" in p for p in probs) and any("Bas du spectre" in p for p in probs)


def test_match_eq_direction():
    eq = doctor.match_eq({"sub": -10, "air": -30, "medium": -8}, {"sub": -4, "air": -20, "medium": -8})
    by = {e["band"]: e for e in eq}
    assert by["sub"]["gain_db"] > 0 and by["air"]["gain_db"] > 0 and "medium" not in by
    assert all(abs(e["gain_db"]) <= 6 for e in eq)
