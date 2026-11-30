"""Ecriture de notes : genere un script Piano Roll FL contenant les notes, et un .mid en secours.

FL n'expose aucune API pour lancer un script de piano roll depuis l'exterieur : l'utilisateur l'execute
une fois via le menu Scripts du piano roll, puis Ctrl+Alt+Y ("relancer le dernier script") pour les suivants.
"""
import json
import pathlib

import mido

SCRIPT_NAME = "Sillon - Appliquer"

TEMPLATE = '''import flpianoroll as flp

# Genere par Sillon : %(label)s
NOTES = %(notes)s
REPLACE = %(replace)s


def createDialog():
    return flp.ScriptDialog("Sillon", "Ecrit %(count)d notes : %(label)s")


def apply(form):
    if REPLACE:
        flp.score.clearNotes(False)
    ppq = flp.score.PPQ
    for n in NOTES:
        note = flp.Note()
        note.number = n["pitch"]
        note.time = int(round(n["start"] * ppq))
        note.length = max(1, int(round(n["length"] * ppq)))
        note.velocity = n.get("velocity", 100) / 127.0
        flp.score.addNote(note)
'''


def validate(notes):
    out = []
    for n in notes:
        p, s, l = int(n["pitch"]), float(n["start"]), float(n["length"])
        v = int(n.get("velocity", 100))
        if not (0 <= p <= 127 and s >= 0 and l > 0 and 1 <= v <= 127):
            raise ValueError("note invalide : %s (pitch 0-127, start>=0 en temps, length>0, velocity 1-127)" % n)
        out.append({"pitch": p, "start": s, "length": l, "velocity": v})
    return out


def write(notes, label, scripts_dir: pathlib.Path, mid_dir: pathlib.Path, replace=False, tempo=None):
    notes = validate(notes)
    scripts_dir.mkdir(parents=True, exist_ok=True)
    path = scripts_dir / (SCRIPT_NAME + ".pyscript")
    path.write_text(TEMPLATE % {"notes": json.dumps(notes), "replace": bool(replace), "count": len(notes),
                                "label": label.replace('"', "'").replace("\n", " ")}, "utf-8")
    mid = to_midi(notes, mid_dir / (safe(label) + ".mid"), tempo)
    return {"pyscript": str(path), "midi_file": str(mid), "notes": len(notes)}


def to_midi(notes, path: pathlib.Path, tempo=None, ppq=96):
    path.parent.mkdir(parents=True, exist_ok=True)
    f = mido.MidiFile(ticks_per_beat=ppq)
    tr = mido.MidiTrack()
    f.tracks.append(tr)
    if tempo:
        tr.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(float(tempo))))
    ev = []
    for n in notes:
        ev.append((round(n["start"] * ppq), 1, mido.Message("note_on", note=n["pitch"], velocity=n["velocity"])))
        ev.append((round((n["start"] + n["length"]) * ppq), 0, mido.Message("note_off", note=n["pitch"], velocity=0)))
    now = 0
    for t, _, msg in sorted(ev, key=lambda e: (e[0], e[1])):
        tr.append(msg.copy(time=t - now))
        now = t
    f.save(str(path))
    return path


def safe(s):
    return "".join(c if c.isalnum() or c in " -_" else "_" for c in s)[:60] or "notes"
