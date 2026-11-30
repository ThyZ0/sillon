"""Preparation d'une sortie sur les plateformes (Spotify, Apple Music, Deezer, YouTube Music, TikTok...).

Les plateformes n'acceptent pas d'envoi direct par un particulier : tout passe par un distributeur
(DistroKid, TuneCore, Amuse, CD Baby, RouteNote...) avec un compte, des declarations de droits et parfois un
paiement. Sillon prepare donc un package conforme aux exigences communes des distributeurs ; l'envoi final reste
fait par l'artiste sur le site du distributeur.
"""
import json
import pathlib
import re
import subprocess
import time

import numpy as np

from . import audio

DISTRIBUTORS = {
    "DistroKid": "https://distrokid.com/new/",
    "TuneCore": "https://www.tunecore.com/",
    "Amuse": "https://www.amuse.io/",
    "CD Baby": "https://cdbaby.com/",
    "RouteNote": "https://routenote.com/",
    "SoundCloud (for Artists)": "https://soundcloud.com/upload",
}
SR = 44100


def master_for_release(x, sr, target_lufs=None, ceiling_dbtp=-1.0):
    """Resample 44.1 kHz, sonie optionnelle, puis limite le true peak sous `ceiling_dbtp` (exigence streaming)."""
    from scipy import signal
    if sr != SR:
        x = signal.resample_poly(x, SR, sr, axis=0)
    if x.ndim == 1:
        x = np.stack([x, x], 1)
    if target_lufs is not None:
        lufs, _, _ = audio.loudness(x, SR)
        if lufs is not None:
            x = x * 10 ** ((target_lufs - lufs) / 20)
    ceil = 10 ** (ceiling_dbtp / 20)
    for _ in range(4):  # limiteur doux iteratif jusqu'a respecter le plafond en true peak
        tp = np.abs(signal.resample_poly(x, 4, 1, axis=0)).max()
        if tp <= ceil:
            break
        x = np.tanh(x / ceil * 0.98) * ceil * 0.98
    tp = np.abs(signal.resample_poly(x, 4, 1, axis=0)).max()
    if tp > ceil:  # pics inter-echantillons restants : simple gain, garanti
        x = x * (ceil / tp) * 0.995
    return x


def make_cover(path, title, artist, seed=0):
    """Pochette 3000x3000 RGB sans texte promotionnel (degrade + grain + titre)."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    rng = np.random.default_rng(seed)
    n = 3000
    yy, xx = np.mgrid[0:n, 0:n] / n
    hue = rng.random(3)
    img = np.zeros((n, n, 3))
    for c in range(3):
        img[..., c] = 20 + 120 * hue[c] * (0.6 * yy + 0.4 * (1 - xx)) + 30 * np.sin(6 * xx * hue[(c + 1) % 3] + 3 * yy)
    img += rng.normal(0, 6, img.shape)
    im = Image.fromarray(np.clip(img, 0, 255).astype("uint8")).filter(ImageFilter.GaussianBlur(2))
    d = ImageDraw.Draw(im)
    try:
        big, small = ImageFont.truetype("segoeuib.ttf", 210), ImageFont.truetype("segoeui.ttf", 110)
    except OSError:
        big = small = ImageFont.load_default()
    d.text((200, 2300), title, font=big, fill=(240, 236, 228))
    d.text((205, 2560), artist, font=small, fill=(200, 196, 190))
    im.save(path, "JPEG", quality=95)
    return path


def check_cover(path):
    from PIL import Image
    im = Image.open(path)
    problems = []
    if im.size[0] != im.size[1]:
        problems.append("pochette non carree %s" % (im.size,))
    if min(im.size) < 3000:
        problems.append("pochette %dx%d : la plupart des distributeurs exigent 3000x3000 minimum" % im.size)
    if im.mode not in ("RGB",):
        problems.append("mode couleur %s : exporter en RGB" % im.mode)
    return problems


def prepare(source, title, artist, out_root: pathlib.Path, genre=None, cover=None, explicit=False,
            target_lufs=None, composer=None, release_date=None, ffmpeg=None):
    x, sr = audio.load(source)
    m = master_for_release(x, sr, target_lufs)
    safe = re.sub(r"[^\w\- ]", "_", "%s - %s" % (artist, title))[:80]
    folder = out_root / ("Release - " + safe)
    folder.mkdir(parents=True, exist_ok=True)
    import soundfile as sf
    wav = folder / (safe + ".wav")
    sf.write(str(wav), m, SR, subtype="PCM_24")
    mp3 = None
    if ffmpeg:
        mp3 = folder / (safe + ".mp3")
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(wav), "-b:a", "320k", str(mp3)], check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=300)
    ana = audio.analyze(m, SR, wav.name)
    cover_path = folder / "cover.jpg"
    if cover:
        from PIL import Image
        Image.open(cover).convert("RGB").save(cover_path, "JPEG", quality=95)
    else:
        make_cover(cover_path, title, artist, seed=abs(hash(title)) % 1000)
    issues = check_cover(cover_path)
    if ana.get("true_peak_dbtp", 0) > -1.0:
        issues.append("true peak %.2f dBTP > -1 dBTP" % ana["true_peak_dbtp"])
    if ana["duration_s"] < 30:
        issues.append("duree < 30 s : pas de stream comptabilise sur Spotify")
    lufs = ana.get("lufs_integrated")
    meta = {
        "title": title, "artist": artist, "genre": genre, "composer": composer or artist, "explicit": bool(explicit),
        "release_date": release_date, "duration_s": ana["duration_s"], "audio": {"wav": str(wav), "format": "WAV 44.1 kHz 24 bits",
        "mp3_preview": str(mp3) if mp3 else None, "lufs_integrated": lufs, "true_peak_dbtp": ana.get("true_peak_dbtp")},
        "cover": str(cover_path), "isrc": "attribue gratuitement par le distributeur", "upc": "attribue par le distributeur",
        "prepared": time.strftime("%Y-%m-%d %H:%M"),
    }
    (folder / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), "utf-8")
    checklist = [
        "Ecouter le master entier sur casque ET enceintes (et telephone).",
        "Droits : samples d'origine FL Studio = libres de droits pour la musique ; aucune melodie/sample d'une autre "
        "oeuvre ; si un interprete chante/rappe, son accord et ses credits.",
        "Sonie : %s LUFS. Les plateformes normalisent vers ~-14 LUFS (Spotify) : un master plus fort sera baisse, "
        "pas plus fort a l'ecoute." % lufs,
        "Choisir un distributeur (compte requis) : " + ", ".join(DISTRIBUTORS) + ".",
        "Y envoyer %s + cover.jpg, renseigner les metadonnees de metadata.json, date de sortie (prevoir 2-4 semaines "
        "pour le pitch playlists Spotify)." % wav.name,
        "Le distributeur attribue ISRC/UPC et diffuse sur Spotify, Apple Music, Deezer, YouTube Music, TikTok, etc.",
    ]
    (folder / "CHECKLIST.txt").write_text("\n".join("[ ] " + c for c in checklist), "utf-8")
    return {"folder": str(folder), "wav": str(wav), "mp3": str(mp3) if mp3 else None, "cover": str(cover_path),
            "lufs_integrated": lufs, "true_peak_dbtp": ana.get("true_peak_dbtp"), "issues": issues,
            "checklist": checklist, "distributors": DISTRIBUTORS}
