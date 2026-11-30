import warnings

from sillon import instruments, timbre

warnings.filterwarnings("ignore")
NOTES = [{"pitch": p, "start": i * 0.5, "length": 0.5, "velocity": 100} for i, p in enumerate([60, 64, 67, 72, 67, 64, 60, 62])]


def test_recognizes_its_own_instrument():
    # on "joue" une partie au piano puis on demande quel son lui ressemble le plus : ce doit etre le piano
    if not instruments.available("piano"):
        return
    original = timbre.render_notes("piano", NOTES, 120, 4)
    best, ranking = timbre.best_sound(["piano", "pad", "brass", "808", "flute"], NOTES, 120, original, 0, 4)
    assert best == "piano", ranking


def test_no_voice_sample_as_hat():
    from sillon import produce
    assert not [p for p in produce.find_samples("hat", None, 0) if "voc" in p.lower()]
