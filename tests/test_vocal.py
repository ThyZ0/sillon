import pathlib
import numpy as np
from scipy import signal

from sillon import audio, vocal

SR = 44100


def fake_voice(boxy=True, sibilant=True, secs=6):
    """Voix synthetique : fondamentale variable + harmoniques, avec boue a 300 Hz et S sifflants."""
    rng = np.random.default_rng(1)
    t = np.arange(SR * secs) / SR
    f0 = 180 + 30 * np.sin(2 * np.pi * 0.7 * t)
    ph = 2 * np.pi * np.cumsum(f0) / SR
    v = sum(np.sin(k * ph) / k for k in range(1, 25)) * (0.5 + 0.5 * (np.sin(2 * np.pi * 2 * t) > 0))
    if boxy:
        v += 3 * signal.sosfilt(signal.butter(2, [250, 380], "bandpass", fs=SR, output="sos"), v)
    if sibilant:
        hiss = signal.sosfilt(signal.butter(4, [5500, 9000], "bandpass", fs=SR, output="sos"), rng.normal(0, 1, len(t)))
        v += hiss * ((t % 1.0) > 0.85) * 1.5
    v = v / np.abs(v).max() * 0.5
    return np.stack([v, v], 1)


def test_style_detection():
    assert vocal.pick_style("une voix aérienne et mélancolique") == "aerien"
    assert vocal.pick_style("rap moderne bien devant") == "rap moderne"
    assert vocal.pick_style("effet téléphone") == "lofi"
    assert vocal.pick_style("") == "rap moderne"


def test_plan_targets_measured_problems():
    meas = audio.analyze(fake_voice(), SR)
    chain = {0: "Auto-Tune Pro", 1: "Fruity parametric EQ 2", 2: "Fruity Compressor", 7: "Fruity Reeverb 2"}
    p = vocal.plan(meas, "rap moderne", chain)
    whats = {s["what"]: s for s in p["steps"]}
    assert "EQ bande 1 frequence" in whats                                       # passe-haut toujours
    assert whats.get("EQ bande 2 niveau", {}).get("target", 0) < 0               # boue mesuree -> coupee
    assert whats.get("EQ bande 6 niveau", {}).get("target", 0) < 0               # sibilances -> adoucies
    assert all(s["slot"] in (1, 2, 7) for s in p["steps"]) and not p["missing_plugins"]
    assert all(s["why"] for s in p["steps"])                                     # chaque reglage a une cause


def test_clean_voice_gets_few_moves():
    meas = audio.analyze(fake_voice(boxy=False, sibilant=False), SR)
    p = vocal.plan(meas, "intime", {1: "Fruity parametric EQ 2"})
    assert not any(s["what"] == "EQ bande 6 niveau" for s in p["steps"])         # pas de de-essing inutile
    assert "Fruity Compressor" in p["missing_plugins"]


def test_param_resolution_fr_en():
    fr = [{"index": 0, "name": "Seuil", "display": "-12.0dB"}, {"index": 1, "name": "Ratio", "display": "4.0:1"},
          {"index": 3, "name": "Attaque", "display": "10ms"}, {"index": 4, "name": "Relâchement", "display": "80ms"}]
    en = [{"index": 5, "name": "Threshold", "display": "-12dB"}, {"index": 6, "name": "Release", "display": "100 ms"}]
    assert vocal.find_param(fr, "comp_threshold", "db") == 0
    assert vocal.find_param(fr, "comp_release", "ms") == 4
    assert vocal.find_param(en, "comp_threshold") == 5 and vocal.find_param(en, "comp_release") == 6
    assert vocal.find_param(fr, "rev_decay") is None


def test_verdict_detects_improvement():
    st = "rap moderne"
    before = audio.analyze(fake_voice(), SR)
    after = audio.analyze(fake_voice(boxy=False, sibilant=False), SR)
    v = vocal.verdict(before, after, st)
    assert v["sibilance"][1] <= v["sibilance"][0]


def test_param_resolution_real_fl21_french_names():
    # noms exacts lus sur FL 21.2.3 en francais (accents combines inclus)
    comp = [{"index": i, "name": n, "display": d} for i, (n, d) in enumerate(
        [("Seuil", "-3.0 dB"), ("Ratio", "8.1 : 1"), ("Gain", "0.0 dB"), ("Attaque", "9.2 ms"), ("Relâchement", "200 ms"), ("Type", "Vintage")])]
    rev = [{"index": i, "name": n, "display": d} for i, (n, d) in enumerate(
        [("Coupure des basses fréquences", "75Hz"), ("Coupe haut", "2.8kHz"), ("Pré-délai", "78ms"),
         ("Taille de la pièce", "89"), ("Diffusion", "100"), ("Temps de descente", "3.4sec"), ("Etouffement d'aigus", "3.5kHz"),
         ("Multiplicateur de basses", "118%"), ("Croisement", "255Hz"), ("Séparation stéréo", "Original"),
         ("Niveau de dry", "100%"), ("Niveau des premières réflexions", "102%"), ("Niveau de wet", "69%")])]
    assert [vocal.find_param(comp, k, u) for k, u in (("comp_threshold", "db"), ("comp_ratio", None), ("comp_attack", "ms"), ("comp_release", "ms"))] == [0, 1, 3, 4]
    assert [vocal.find_param(rev, k, u) for k, u in (("rev_lowcut", "hz"), ("rev_predelay", "ms"), ("rev_decay", "s"), ("rev_wet", None), ("rev_highcut", "hz"))] == [0, 2, 5, 12, 1]


def test_group_plan_levels_and_pans():
    out = dict((t, (d, p)) for t, d, p in vocal.group_plan(
        {"lead": -14, "dbl": -12, "ad1": -11, "ad2": -16}, {"lead": "lead", "dbl": "double", "ad1": "adlib", "ad2": "adlib"}))
    assert out["lead"] == (0.0, 0.0)
    assert out["dbl"][0] == -9.0 and abs(out["dbl"][1]) > 0           # double : 7 dB sous la lead, ecarte
    assert out["ad1"][1] == -out["ad2"][1]                              # adlibs alternes gauche/droite


def test_reverb_estimate_detects_tail():
    sr = 44100
    t = np.arange(sr * 8) / sr
    dry = np.sin(2 * np.pi * 220 * t) * ((t % 1.0) < 0.6)              # phrases coupees net
    wet = signal.lfilter([1], [1, -0.9995], dry) * 0.02                # traine de reverb
    tail_dry, _ = vocal.reverb_estimate(dry, sr)
    tail_wet, _ = vocal.reverb_estimate(dry + wet, sr)
    assert tail_dry is None or tail_wet > tail_dry + 10


def test_file_mix_evens_out_level_and_tames_s(tmp_path):
    import soundfile as sf
    from sillon import vocal_render
    v = fake_voice(secs=12)
    v[: len(v) // 2] *= 0.3                                   # moitie de la prise beaucoup plus faible
    src = tmp_path / "voix.wav"
    sf.write(str(src), v, 44100)
    r = vocal_render.mix_file(src, tmp_path / "out", "rap moderne")
    before, after = r["info"]["level_variation_db"]
    assert after < before                                     # niveau plus regulier
    assert r["info"]["deesser_max_db"] > 0                    # les S sifflants ont ete traites
    assert pathlib.Path(r["vocal_mixed"]).exists()


def test_autotune_corrects_pitch(tmp_path):
    import soundfile as sf
    from sillon import tune, vocal_render
    if not tune.available():
        return
    sr = 44100
    t = np.arange(int(0.5 * sr)) / sr
    parts = [sum(np.sin(2 * np.pi * 440 * 2 ** ((n + 0.35 - 69) / 12) * k * t) / k for k in range(1, 10)) * np.hanning(len(t)) * 0.3
             for n in [57, 60, 64, 62, 60, 57]]
    sf.write(str(tmp_path / "fausse.wav"), np.concatenate(parts), sr)
    r = vocal_render.mix_file(tmp_path / "fausse.wav", tmp_path / "out", "intime",
                              autotune={"key": "Am", "strength": 1.0, "speed_ms": 15})
    at = r["info"]["autotune"]
    assert at["ecart_moyen_avant_cents"] > 25 and at["ecart_moyen_apres_cents"] < 8


def test_denoise_only_when_it_can_learn_the_noise():
    from sillon import vocal_render
    rng = np.random.default_rng(0)
    sr = 44100
    v = fake_voice(boxy=False, sibilant=False, secs=10)
    t = np.arange(len(v)) / sr
    v = v * (((t % 2.5) < 1.8)[:, None])                    # vraie prise : phrases + silences
    x = v + rng.normal(0, 0.006, v.shape)
    y, nb, na, done = vocal_render.denoise(x)
    assert done and na < nb - 4                              # bruit de fond nettement plus bas
    assert np.mean((y - v) ** 2) < np.mean((x - v) ** 2)     # la voix est plus propre, pas abimee
    x2 = fake_voice(boxy=False, sibilant=False, secs=6) + rng.normal(0, 0.01, (6 * sr, 2))
    assert vocal_render.denoise(x2)[3] is False              # sans silence : on ne touche a rien


def test_breaths_are_found_between_phrases():
    from sillon import vocal_render
    rng = np.random.default_rng(1)
    sr = 44100
    t = np.arange(sr * 6) / sr
    ph = np.sin(2 * np.pi * 220 * t) * 0.5 * ((t % 2) < 1.3)
    br = rng.normal(0, 1, len(t)) * 0.02 * (((t % 2) > 1.5) & ((t % 2) < 1.8))
    _, n = vocal_render.tame_breaths(np.stack([ph + br] * 2, 1))
    assert n >= 2
