"""python -m sillon  -> lance l'application (fenetre native, ou navigateur avec --browser)."""
import sys
import time
import webbrowser

from .server import serve, PORT


def main():
    app, srv = serve()
    url = "http://127.0.0.1:%d/" % PORT
    print("Sillon sur", url, "| port MIDI :", "OK" if app.port else app.port_error)
    if "--headless" in sys.argv:
        while True:
            time.sleep(3600)
    if "--browser" not in sys.argv:
        try:
            import webview
            webview.create_window("Sillon", url, width=460, height=900, min_size=(380, 520),
                                  on_top="--on-top" in sys.argv, background_color="#0d0f12")
            webview.start()
            return
        except Exception as e:
            print("fenetre native indisponible (%s), ouverture dans le navigateur" % e)
    webbrowser.open(url)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
