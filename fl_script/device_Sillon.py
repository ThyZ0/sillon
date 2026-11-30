# name=Sillon Bridge
# Pont Sillon <-> FL Studio. Recoit des lots d'appels d'API en SysEx, renvoie les resultats en SysEx.
# Volontairement "bete" : toute l'intelligence est cote application.

import device
import general
import mixer
import channels
import plugins
import patterns
import transport
import ui
import playlist
import arrangement
import midi

MODULES = {
    "general": general, "mixer": mixer, "channels": channels, "plugins": plugins,
    "patterns": patterns, "transport": transport, "ui": ui, "playlist": playlist,
    "arrangement": arrangement,
}

HEAD = [0xF0, 0x7D, 0x53, 0x4C]  # 0x7D = id "non commercial", puis "SL"
REQ, RESP = 1, 2
CHUNK = 256
pending = {}


def OnInit():
    print("Sillon Bridge pret (API " + str(general.getVersion()) + ")")


def OnSysEx(event):
    data = bytes(event.sysex)
    if len(data) < 12 or list(data[:4]) != HEAD or data[4] != REQ:
        return
    event.handled = True
    msg_id = data[5] * 128 + data[6]
    try:
        idx = data[7] * 128 + data[8]
        total = data[9] * 128 + data[10]
        parts = pending.setdefault(msg_id, {})
        parts[idx] = data[11:-1].decode("ascii")
        if len(parts) < total:
            return
        text = "".join(parts[i] for i in range(total))
        del pending[msg_id]
        reply = run(text)
    except Exception as e:
        pending.pop(msg_id, None)
        print("Sillon Bridge erreur : " + type(e).__name__ + ": " + str(e))
        reply = {"error": "script FL : " + type(e).__name__ + ": " + str(e)}
    send(msg_id, ascii(reply))


def run(text):
    try:
        req = eval(text, {"__builtins__": {}})
    except Exception as e:
        return {"error": "requete illisible: " + str(e)}
    out = []
    for call in req.get("calls", []):
        mod, fn, args = call[0], call[1], call[2] if len(call) > 2 else []
        try:
            if mod == "sillon":
                out.append(["ok", builtin(fn, args)])
            else:
                out.append(["ok", clean(getattr(MODULES[mod], fn)(*args))])
        except Exception as e:
            out.append(["err", type(e).__name__ + ": " + str(e)])
    return {"results": out}


def builtin(fn, args):
    if fn == "ping":
        out = {"api": general.getVersion(), "fl": None, "title": ""}
        try:
            out["fl"] = ui.getVersion(4)
            out["title"] = ui.getProgTitle()
        except Exception:
            pass
        return out
    if fn == "undo_point":
        general.saveUndo(args[0], 0)
        return True
    raise ValueError("inconnu: " + fn)


def clean(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    return str(v)


def send(msg_id, text):
    raw = text.encode("ascii")
    chunks = [raw[i:i + CHUNK] for i in range(0, len(raw), CHUNK)] or [b""]
    total = len(chunks)
    for i, c in enumerate(chunks):
        msg = bytes(HEAD + [RESP, msg_id // 128, msg_id % 128, i // 128, i % 128, total // 128, total % 128]) + c + bytes([0xF7])
        device.midiOutSysex(msg)
