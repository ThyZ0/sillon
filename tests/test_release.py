import numpy as np
import soundfile as sf

from sillon import audio, release


def test_release_package(tmp_path):
    t = np.arange(44100 * 35) / 44100
    x = np.clip(1.6 * np.sin(2 * np.pi * 110 * t), -1.2, 1.2)  # volontairement trop fort
    src = tmp_path / "in.wav"
    sf.write(str(src), np.stack([x, x], 1) * 0.7, 48000)
    res = release.prepare(src, "Titre", "Artiste", tmp_path)
    m, sr = audio.load(res["wav"])
    assert sr == 44100 and sf.info(res["wav"]).subtype == "PCM_24"
    assert audio.analyze(m, sr)["true_peak_dbtp"] <= -0.9
    assert res["issues"] == [] and (tmp_path / "Release - Artiste - Titre" / "metadata.json").exists()
