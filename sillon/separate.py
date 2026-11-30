"""Separation de sources (Demucs, IA locale) : voix / batterie / basse / instruments.

Sert a : isoler une voix ou une instru pour l'utilisateur, relever un morceau piste par piste (bien plus fiable
que sur le mix), analyser une voix dans un morceau complet. Tout tourne en local, rien n'est envoye en ligne.
"""
import hashlib
import pathlib
import subprocess
import sys

STEMS = ("vocals", "drums", "bass", "other")
STEMS_6 = ("vocals", "drums", "bass", "piano", "guitar", "other")  # modele htdemucs_6s : piano et guitare isoles
NAMES_FR = {"vocals": "voix", "drums": "batterie", "bass": "basse", "other": "instruments", "piano": "piano",
            "guitar": "guitare"}


def available():
    try:
        import demucs  # noqa: F401
        import torch  # noqa: F401
        return True
    except ImportError:
        return False


def separate(path, out_root: pathlib.Path, model="htdemucs", timeout=2400):
    """-> {stem: chemin wav}. Resultat mis en cache (meme fichier = pas de recalcul).
    model="htdemucs_6s" isole en plus le piano et la guitare (releve plus propre, un peu plus lent)."""
    path = pathlib.Path(path)
    stems = STEMS_6 if model.endswith("6s") else STEMS
    key = hashlib.sha1((str(path.resolve()) + str(path.stat().st_size) + model).encode()).hexdigest()[:10]
    if model == "htdemucs":  # compatibilite avec les separations deja faites
        key = hashlib.sha1((str(path.resolve()) + str(path.stat().st_size)).encode()).hexdigest()[:10]
    folder = out_root / ("%s - %s" % (path.stem[:50], key))
    done = {s: folder / ("%s.wav" % NAMES_FR[s]) for s in stems}
    instru = folder / "instru (sans voix).wav"
    if all(p.exists() for p in done.values()):
        _instru(done, instru)
        return dict({s: str(p) for s, p in done.items()}, instrumental=str(instru))
    if not available():
        raise RuntimeError("separation indisponible : installe demucs (pip install demucs) et torch")
    work = out_root / "_demucs"
    cmd = [sys.executable, "-m", "demucs", "-n", model, "-o", str(work), "--float32", str(path)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    src = work / model / path.stem
    if r.returncode != 0 or not src.exists():
        raise RuntimeError("echec de la separation : " + (r.stderr or r.stdout)[-500:])
    folder.mkdir(parents=True, exist_ok=True)
    for s in stems:
        (src / ("%s.wav" % s)).replace(done[s])
    try:
        src.rmdir()
    except OSError:
        pass
    _instru(done, instru)
    return dict({s: str(p) for s, p in done.items()}, instrumental=str(instru))


def _instru(done, out):
    """Instru sans voix = batterie + basse + instruments (pour une cover, ou pour comparer un remake)."""
    if out.exists():
        return
    import soundfile as sf
    parts = [sf.read(str(p), always_2d=True, dtype="float32") for s, p in done.items() if s != "vocals"]
    n = min(len(x) for x, _ in parts)
    mix = sum(x[:n] for x, _ in parts)
    sf.write(str(out), mix, parts[0][1], subtype="PCM_24")
