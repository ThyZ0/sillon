import copy
import pathlib
import warnings

import pytest

from sillon import fidelity, genres, produce

warnings.filterwarnings("ignore")


@pytest.mark.skipif(not produce.PACKS.exists(), reason="samples FL absents")
def test_fidelity_ranks_versions(tmp_path, monkeypatch):
    monkeypatch.setattr(produce, "OUT", tmp_path)
    base = genres.template("trap", key="F#m")["plan"]
    base["name"] = "original"
    orig = produce.produce(base)["preview"]
    same = copy.deepcopy(base); same["name"] = "copie"; same["seed"] = 99
    other = genres.template("house", key="C")["plan"]; other["name"] = "autre"
    s_same = fidelity.score(produce.produce(same)["preview"], orig, 140)
    s_other = fidelity.score(produce.produce(other)["preview"], orig, 140)
    assert s_same["global"] > s_other["global"] + 10, (s_same, s_other)
    assert s_same["harmonie"] > 70
