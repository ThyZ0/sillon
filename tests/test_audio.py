import numpy as np
from sillon import audio

SR = 48000


def sine(freq, amp, secs=5, sr=SR):
    t = np.arange(int(secs * sr)) / sr
    return amp * np.sin(2 * np.pi * freq * t)


def test_lufs_reference_sine():
    # BS.1770 : sinus 997 Hz a -20 dBFS sur les 2 canaux = -20 LUFS (a ~0.1 pres)
    s = sine(997, 0.1)
    r = audio.analyze(np.stack([s, s], 1), SR)
    assert abs(r["lufs_integrated"] - (-20.0)) < 0.3, r["lufs_integrated"]
    assert abs(r["peak_dbfs"] - (-20.0)) < 0.1
    assert r["stereo"]["correlation"] > 0.99


def test_bands_and_phase():
    s = sine(100, 0.5)
    r = audio.analyze(np.stack([s, -s], 1), SR)
    assert max(r["bands_db_rel"], key=r["bands_db_rel"].get) == "basses"
    assert r["stereo"]["correlation"] < -0.99 and "warning" in r["stereo"]


def test_sibilance_detected():
    rng = np.random.default_rng(0)
    from scipy import signal
    hiss = signal.sosfilt(signal.butter(4, [5500, 8500], "bandpass", fs=SR, output="sos"), rng.normal(0, 0.3, SR * 3))
    r = audio.analyze(hiss, SR)
    assert r["sibilance"]["sibilant_frames_ratio"] > 0.3


def test_silence_flagged():
    r = audio.analyze(np.zeros((SR, 2)), SR)
    assert r["silence"]


def test_clip_count():
    s = np.clip(sine(440, 1.5, 1), -1, 1)
    assert audio.analyze(np.stack([s, s], 1), SR)["clipped_samples"] > 0


def test_vocal_key_range_and_tuning():
    # "voix" synthetique : gamme de la mineur, notes tenues, 20 cents trop haut, avec harmoniques
    notes = [57, 60, 64, 62, 60, 59, 57, 64, 65, 64, 62, 60]
    t = np.arange(int(0.4 * SR)) / SR
    parts = []
    for n in notes:
        f = 440 * 2 ** ((n + 0.2 - 69) / 12)
        parts.append(sum(np.sin(2 * np.pi * f * k * t) / k for k in range(1, 5)) * np.hanning(len(t)) * 0.3)
    v = audio.analyze_vocal(np.concatenate(parts), SR)
    assert v["key"]["name"] in ("Am", "C"), v["key"]
    assert 15 <= v["tuning"]["global_offset_cents"] <= 25, v["tuning"]
    assert v["range"][0].startswith(("A3", "G#3")) and v["range"][1].startswith(("F4", "E4"))
