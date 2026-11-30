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


def bind_drop(window):
    """Glisser-deposer : le vrai chemin des fichiers deposes (voix, instru, MIDI) est envoye a l'interface."""
    import json
    from webview.dom import DOMEventHandler

    def on_drop(e):
        files = (e.get("dataTransfer") or {}).get("files", [])
        paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if paths:
            window.evaluate_js("window.sillonDropped && window.sillonDropped(%s)" % json.dumps(paths))
    try:
        loaded = getattr(window.events, "loaded", None)
        if loaded is not None and hasattr(loaded, "wait"):
            loaded.wait(20)  # la page doit etre chargee pour acceder au document
        window.dom.document.events.dragover += DOMEventHandler(lambda e: None, True, True)
        window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
    except Exception as err:  # fenetre sans DOM (ancienne version) : pas de glisser-deposer, le reste marche
        print("glisser-deposer indisponible :", err)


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
            win = webview.create_window("Sillon", URL, width=460, height=900, min_size=(380, 520),
                                        on_top="--on-top" in sys.argv, background_color="#0d0f12")
            # private_mode=False : la fenetre se souvient de la conversation ouverte
            webview.start(bind_drop, win, private_mode=False, storage_path=str(store))
            return
        except Exception as e:
            print("fenetre native indisponible (%s), ouverture dans le navigateur" % e)
    webbrowser.open(URL)


if __name__ == "__main__":
    main()
