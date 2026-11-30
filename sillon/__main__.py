"""python -m sillon            -> fenetre Sillon (demarre le moteur en fond s'il ne tourne pas)
   python -m sillon --headless -> moteur seul (serveur + port MIDI), sans fenetre
   python -m sillon --browser  -> interface dans le navigateur

La fenetre et le moteur sont deux processus separes : si le moteur redemarre (mise a jour, erreur), la fenetre
reste ouverte, se reconnecte toute seule et garde la conversation.
"""
import os
import pathlib
import subprocess
import sys
import time
import urllib.request
import webbrowser

from .server import PORT

URL = "http://127.0.0.1:%d/" % PORT


def running():
    try:
        urllib.request.urlopen(URL + "api/state", timeout=1)
        return True
    except OSError:
        return False


def start_engine():
    exe = sys.executable.replace("python.exe", "pythonw.exe")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([exe, "-m", "sillon", "--headless"], creationflags=flags, close_fds=True,
                     cwd=str(pathlib.Path(__file__).parent.parent))
    for _ in range(60):
        if running():
            return True
        time.sleep(0.25)
    return False


def main():
    if "--headless" in sys.argv:
        if running():
            return
        from .server import serve
        app, srv = serve()
        print("Sillon sur", URL, "| port MIDI :", "OK" if app.port else app.port_error, flush=True)
        while True:
            time.sleep(3600)
    if not running():
        start_engine()
    if "--browser" not in sys.argv:
        try:
            import webview
            store = pathlib.Path(os.environ.get("APPDATA", ".")) / "Sillon" / "webview"
            store.mkdir(parents=True, exist_ok=True)
            webview.create_window("Sillon", URL, width=460, height=900, min_size=(380, 520),
                                  on_top="--on-top" in sys.argv, background_color="#0d0f12")
            # private_mode=False : la fenetre se souvient de la conversation ouverte
            webview.start(private_mode=False, storage_path=str(store))
            return
        except Exception as e:
            print("fenetre native indisponible (%s), ouverture dans le navigateur" % e)
    webbrowser.open(URL)


if __name__ == "__main__":
    main()
