"""Fait tourner le VRAI script FL (fl_script/device_Sillon.py) contre de faux modules FL, pour tester le protocole."""
import importlib.util
import pathlib
import sys
import types

import pytest

from sillon.bridge import Bridge, FLError
from sillon.fl import FL, first_number
from sillon.journal import Journal

ROOT = pathlib.Path(__file__).parent.parent


class FakeFL:
    def __init__(self):
        self.vol = {i: 0.8 for i in range(127)}
        self.params = {(1, 0, p): 0.5 for p in range(3)}


def load_script(fake, bridge):
    mods = {}
    for name in ("device", "general", "mixer", "channels", "plugins", "patterns", "transport", "ui", "playlist",
                 "arrangement", "midi"):
        mods[name] = sys.modules[name] = types.ModuleType(name)
    mods["general"].getVersion = lambda: 31
    mods["general"].saveUndo = lambda *a: None
    mods["ui"].getVersion = lambda m=4: "21.2.3"
    mods["ui"].getProgTitle = lambda: "Mon son - FL Studio 21"
    # comme le vrai FL : -inf dB quand le fader est a zero (repr -> 'inf', piege pour literal_eval)
    mods["mixer"].getTrackVolume = lambda i, mode=0: fake.vol[i] if mode == 0 else (
        float("-inf") if fake.vol[i] == 0 else 20 * __import__("math").log10(fake.vol[i] / 0.8))
    mods["mixer"].setTrackVolume = lambda i, v, pick=0: fake.vol.__setitem__(i, v)
    mods["mixer"].getTrackName = lambda i: "Voix" if i == 1 else "Insert %d" % i
    mods["plugins"].getParamValue = lambda p, i, s=-1, g=False: fake.params[(i, s, p)]
    mods["plugins"].setParamValue = lambda v, p, i, s=-1, pick=0, g=False: fake.params.__setitem__((i, s, p), v)
    mods["plugins"].getParamName = lambda p, i, s=-1, g=False: "Gain"
    mods["plugins"].getPluginName = lambda i, s=-1, u=False, g=False: "Fruity Parametric EQ 2"
    # affichage : 0..1 -> -18..+18 dB
    mods["plugins"].getParamValueString = lambda p, i, s=-1, pick=0, g=False: "%.1fdB" % (fake.params[(i, s, p)] * 36 - 18)
    mods["device"].midiOutSysex = lambda msg: bridge.feed(bytes(msg))
    spec = importlib.util.spec_from_file_location("device_Sillon", ROOT / "fl_script" / "device_Sillon.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


@pytest.fixture
def env():
    fake = FakeFL()
    bridge = Bridge()
    script = load_script(fake, bridge)
    bridge.send = lambda msg: script.OnSysEx(types.SimpleNamespace(sysex=msg, handled=False))
    return fake, bridge, FL(bridge, Journal())


def test_ping_and_big_payload(env):
    fake, bridge, fl = env
    assert bridge.ping()["title"].startswith("Mon son")
    names = bridge.values([("mixer", "getTrackName", [i]) for i in range(127)])  # reponse multi-chunks
    assert names[1] == "Voix" and names[50] == "Insert 50"


def test_errors_are_per_call(env):
    _, bridge, _ = env
    res = bridge.batch([("mixer", "nope", []), ("mixer", "getTrackName", [1])])
    assert res[0][0] == "err" and res[1] == ("ok", "Voix")
    with pytest.raises(FLError):
        bridge.call("mixer", "nope")


def test_set_param_by_target_then_undo(env):
    fake, bridge, fl = env
    fl.j.begin("test")
    r = fl.set_param(target=-6, param=0, track=1, slot=0)
    assert r["verified"] and abs(first_number(r["after"]) + 6) < 0.2
    fl.j.end()
    fl.undo_group(fl.j.groups[-1])
    assert fake.params[(1, 0, 0)] == 0.5


def test_track_volume_db(env):
    fake, bridge, fl = env
    r = fl.set_track(1, volume_db=-3)
    assert abs(bridge.call("mixer", "getTrackVolume", 1, 1) + 3) < 0.05, r
    fl.undo_group(fl.j.last_active())
    assert fake.vol[1] == 0.8


def test_unicode_name_survives(env):
    _, bridge, _ = env
    # les accents passent en ascii() echappe, aller-retour sans perte
    assert bridge.call("sillon", "ping")
    assert bridge.batch([("mixer", "getTrackName", ["é"])])[0][0] == "err"


def test_keeper_framing():
    from sillon.portkeeper import frame, read_frames

    class Sock:
        def __init__(self, data):
            self.chunks = [data[i:i + 5] for i in range(0, len(data), 5)] + [b""]

        def recv(self, n):
            return self.chunks.pop(0)

    msgs = [b"\xf0\x7d\x53\x4c\x02" + bytes(range(40)) + b"\xf7", b"\xf0\xf7"]
    assert list(read_frames(Sock(b"".join(frame(m) for m in msgs)))) == msgs


def test_manual_actions_are_separate_undo_groups(env, tmp_path):
    from sillon.engine import Engine
    fake, bridge, _ = env
    e = Engine(bridge, tmp_path)
    e.mode = "autonome"
    e.call("set_track", {"track": 1, "volume_db": -6})
    e.call("set_track", {"track": 1, "volume_db": -3})
    e.call("undo", {})
    assert abs(bridge.call("mixer", "getTrackVolume", 1, 1) + 6) < 0.1  # seule la derniere action est annulee
