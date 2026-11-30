"""Correction de justesse (autotune) d'une voix en fichier, via le vocodeur WORLD (pyworld, environnement 3.11).

On analyse la hauteur trame par trame, on la ramene vers la note de la gamme la plus proche avec une force et
une vitesse reglables (lente = naturel, rapide = effet "hard tune"), puis on resynthetise la voix.
"""
import json
import subprocess

from . import notes as nt

SCRIPT = r'''
import json, sys
import numpy as np, soundfile as sf, pyworld as pw
job = json.loads(sys.argv[1])
x, fs = sf.read(job["src"], always_2d=True, dtype="float64")
x = x.mean(1)
f0, t = pw.dio(x, fs, frame_period=5.0)
f0 = pw.stonemask(x, f0, t, fs)
sp = pw.cheaptrick(x, f0, t, fs)
ap = pw.d4c(x, f0, t, fs)
allowed = set(job["pcs"])
voiced = f0 > 0
midi = np.zeros_like(f0)
midi[voiced] = 69 + 12 * np.log2(f0[voiced] / 440.0)
# hauteur brute lissee (15 ms) pour ne pas suivre le bruit de mesure, puis note visee AVEC HYSTERESIS :
# on garde la note tant que la voix ne s'en eloigne pas de plus de 0.65 demi-ton (sinon la cible saute
# sans arret entre deux notes quand la voix oscille, comme le ferait un mauvais autotune)
from scipy.ndimage import median_filter
mid_s = midi.copy()
mid_s[voiced] = median_filter(midi[voiced], size=3)
target = midi.copy()
cur = None
for i in range(len(midi)):
    if not voiced[i]:
        cur = None
        continue
    if cur is None or abs(mid_s[i] - cur) > 0.65:
        base = int(np.floor(mid_s[i]))
        cands = [c for c in range(base - 2, base + 3) if c % 12 in allowed]
        cur = min(cands, key=lambda c: abs(c - mid_s[i])) if cands else round(mid_s[i])
    target[i] = cur
# comme un vrai autotune : on lisse la NOTE VISEE (vitesse de retune), puis on tire la voix dessus.
# (lisser la correction la faisait courir derriere les micro-variations de la voix)
a = np.exp(-5.0 / max(job["speed_ms"], 1.0))
tsm = np.zeros_like(target)
g = None
for i in range(len(target)):
    if not voiced[i]:
        g = None
        continue
    g = midi[i] if g is None else target[i] + (g - target[i]) * a
    tsm[i] = g
sm = np.zeros_like(midi)
sm[voiced] = (tsm[voiced] - midi[voiced]) * job["strength"]
new_f0 = f0.copy()
new_f0[voiced] = 440.0 * 2 ** ((midi[voiced] + sm[voiced] - 69) / 12)
y = pw.synthesize(new_f0, sp, ap, fs, frame_period=5.0)
y = y[: len(x)] / (np.abs(y).max() + 1e-9) * np.abs(x).max()
sf.write(job["dst"], y, fs, subtype="PCM_24")
before = np.abs(target[voiced] - midi[voiced]) * 100
after_midi = midi[voiced] + sm[voiced]
after = np.abs(target[voiced] - after_midi) * 100
print("JSON" + json.dumps({"ecart_moyen_avant_cents": float(np.mean(before)) if len(before) else 0.0,
                           "ecart_moyen_apres_cents": float(np.mean(after)) if len(after) else 0.0,
                           "part_voisee": float(voiced.mean())}))
'''


def available():
    if not nt.available():
        return False
    r = subprocess.run([str(nt.PY), "-c", "import pyworld"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode == 0


def tune(src, dst, pcs, strength=0.8, speed_ms=60.0, timeout=900):
    """pcs = classes de hauteur autorisees (gamme). strength 0..1, speed_ms : 10 = hard tune, 120 = naturel."""
    job = {"src": str(src), "dst": str(dst), "pcs": sorted(pcs), "strength": float(strength), "speed_ms": float(speed_ms)}
    r = subprocess.run([str(nt.PY), "-c", SCRIPT, json.dumps(job)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    line = next((l for l in r.stdout.splitlines() if l.startswith("JSON")), None)
    if r.returncode != 0 or not line:
        raise RuntimeError("autotune echoue : " + (r.stderr or r.stdout)[-400:])
    return json.loads(line[4:])
