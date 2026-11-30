"""Port MIDI virtuel "Sillon" cree a la volee via le pilote teVirtualMIDI (installe avec loopMIDI).

FL Studio voit ce port en entree ET en sortie : on y ecrit les requetes, FL y repond.
"""
import ctypes
from ctypes import c_void_p, c_uint32, c_wchar_p, c_bool, POINTER, c_ubyte

PARSE_RX, INSTANTIATE_BOTH = 1, 12
_CB = ctypes.WINFUNCTYPE(None, c_void_p, POINTER(c_ubyte), c_uint32, c_void_p)


class VirtualPort:
    def __init__(self, name, on_message):
        self.dll = ctypes.WinDLL("teVirtualMIDI64.dll")
        self.dll.virtualMIDICreatePortEx2.argtypes = [c_wchar_p, _CB, c_void_p, c_uint32, c_uint32]
        self.dll.virtualMIDICreatePortEx2.restype = c_void_p
        self.dll.virtualMIDISendData.argtypes = [c_void_p, POINTER(c_ubyte), c_uint32]
        self.dll.virtualMIDISendData.restype = c_bool
        self.dll.virtualMIDIClosePort.argtypes = [c_void_p]
        self.on_message = on_message
        self._cb = _CB(self._receive)  # garder une reference, sinon le GC libere le callback
        self.handle = self.dll.virtualMIDICreatePortEx2(name, self._cb, None, 65535, PARSE_RX | INSTANTIATE_BOTH)
        if not self.handle:
            raise OSError("creation du port '%s' impossible (code %d) - un port du meme nom existe deja ?"
                          % (name, ctypes.get_last_error() or ctypes.GetLastError()))

    def _receive(self, _port, data, length, _inst):
        if data and length:
            self.on_message(bytes(data[:length]))

    def send(self, msg: bytes):
        buf = (c_ubyte * len(msg)).from_buffer_copy(msg)
        if not self.dll.virtualMIDISendData(self.handle, buf, len(msg)):
            raise OSError("envoi MIDI refuse par le pilote")

    def close(self):
        if self.handle:
            self.dll.virtualMIDIClosePort(self.handle)
            self.handle = None
