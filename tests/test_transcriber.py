import numpy as np

from sillon import transcriber as tx


def test_chord_symbols():
    v = np.zeros(12); v[[3, 6, 10]] = 1                      # D# F# A#
    assert tx.chord_symbol(v) == "D#m"
    v = np.zeros(12); v[[11, 3, 6, 10]] = 1                  # B D# F# A#
    assert tx.chord_symbol(v, bass_pc=11) == "Bmaj7"
    assert tx.chord_symbol(np.zeros(12)) == "N"


def test_snap_follows_local_grid():
    grid = np.array([0.0, 0.1, 0.2, 0.3, 0.42, 0.52])          # le tempo ralentit : la grille suit
    assert tx.snap(0.11, grid) == 1 and tx.snap(0.47, grid) == 4


def test_drum_bleed_removed():
    grid = np.arange(0, 4, 0.1)
    ev = [(1.0, 1.08, 70, 0.3),    # courte, faible, pile sur un coup de batterie -> fuite
          (2.0, 2.6, 66, 0.8),     # vraie note tenue
          (3.0, 3.05, 40, 0.3)]    # basse courte : gardee (la basse a des notes courtes)
    kept = tx.clean_notes(ev, grid, [1.0, 3.0], "piano")
    assert [k[2] for k in kept] == [66]
    assert [k[2] for k in tx.clean_notes(ev[2:], grid, [3.0], "bass")] == [40]
