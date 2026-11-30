"""Separation de sources (Demucs, IA locale) : voix / batterie / basse / instruments.

Sert a : isoler une voix ou une instru pour l'utilisateur, relever un morceau piste par piste (bien plus fiable
que sur le mix), analyser une voix dans un morceau complet. Tout tourne en local, rien n'est envoye en ligne.
"""
import hashlib
import pathlib
import subprocess
import sys

STEMS = ("vocals", "drums", "bass", "other")
NAMES_FR = {"vocals": "voix", "drums": "batterie", "bass": "basse", "other": "instruments"}


def available():
    try:
        import demucs  # noqa: F401
        import torch  # noqa: F401
        return True
    except ImportError:
        return False


def separate(path, out_root: pathlib.Path, model="htdemucs", timeout=1800):
    """-> {stem: chemin wav}. Resultat mis en cache (meme fichier = pas de recalcul)."""
    path = pathlib.Path(path)
    key = hashlib.sha1((str(path.resolve()) + str(path.stat().st_size)).encode()).hexdigest()[:10]
    folder = out_root / ("%s - %s" % (path.stem[:50], key))
    done = {s: folder / ("%s.wav" % NAMES_FR[s]) for s in STEMS}
    if all(p.exists() for p in done.values()):
        return {s: str(p) for s, p in done.items()}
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
    for s in STEMS:
        (src / ("%s.wav" % s)).replace(done[s])
    try:
        src.rmdir()
    except OSError:
        pass
    return {s: str(p) for s, p in done.items()}
