"""Gardien du port MIDI "Sillon" : processus independant qui garde le port ouvert pendant que l'application
redemarre (mise a jour, plantage). L'application s'y connecte en TCP local (127.0.0.1:7378).

Trames : 4 octets (longueur, big-endian) + message MIDI brut, dans les deux sens.
"""
import socket
import struct
import sys
import threading

ADDR = ("127.0.0.1", 7378)


def frame(msg: bytes):
    return struct.pack(">I", len(msg)) + msg


def read_frames(sock):
    buf = b""
    while True:
        data = sock.recv(65536)
        if not data:
            return
        buf += data
        while len(buf) >= 4:
            n = struct.unpack(">I", buf[:4])[0]
            if len(buf) < 4 + n:
                break
            yield buf[4:4 + n]
            buf = buf[4 + n:]


def main():
    from .midiport import VirtualPort
    client = {"sock": None}
    lock = threading.Lock()

    def to_app(msg):
        with lock:
            s = client["sock"]
            if s:
                try:
                    s.sendall(frame(msg))
                except OSError:
                    client["sock"] = None

    srv = socket.socket()
    try:
        srv.bind(ADDR)  # si le port TCP est pris, un gardien tourne deja
    except OSError:
        return 0
    try:
        port = VirtualPort("Sillon", to_app)
    except OSError as e:
        print(e, file=sys.stderr)
        srv.close()
        return 1
    srv.listen(2)
    print("gardien du port Sillon pret", flush=True)
    while True:
        conn, _ = srv.accept()
        with lock:
            if client["sock"]:
                client["sock"].close()  # la nouvelle instance de l'app remplace l'ancienne
            client["sock"] = conn
        threading.Thread(target=pump, args=(conn, port), daemon=True).start()


def pump(conn, port):
    try:
        for msg in read_frames(conn):
            port.send(msg)
    except OSError:
        pass


class KeeperClient:
    """Cote application : envoie au gardien, recoit ses messages, se reconnecte tout seul."""

    def __init__(self, on_message):
        self.on_message = on_message
        self.sock = None
        self.lock = threading.Lock()
        self._connect(spawn=True)
        threading.Thread(target=self._loop, daemon=True).start()

    def _connect(self, spawn=False):
        import subprocess
        import time
        for attempt in range(30):
            try:
                self.sock = socket.create_connection(ADDR, timeout=2)
                self.sock.settimeout(None)
                return True
            except OSError:
                if spawn and attempt == 0:
                    exe = sys.executable.replace("python.exe", "pythonw.exe")
                    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    import pathlib
                    subprocess.Popen([exe, "-m", "sillon.portkeeper"], creationflags=flags, close_fds=True,
                                     cwd=str(pathlib.Path(__file__).parent.parent))
                time.sleep(0.2)
        raise OSError("gardien du port Sillon injoignable (teVirtualMIDI/loopMIDI installe ?)")

    def _loop(self):
        import time
        while True:
            try:
                for msg in read_frames(self.sock):
                    self.on_message(msg)
            except OSError:
                pass
            time.sleep(1)
            try:
                self._connect(spawn=True)
            except OSError:
                pass

    def send(self, msg: bytes):
        with self.lock:
            self.sock.sendall(frame(msg))


if __name__ == "__main__":
    sys.exit(main())
