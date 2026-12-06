"""Приём коротких MIDI-сообщений через Windows Multimedia API."""

import ctypes
from ctypes import wintypes
from collections.abc import Iterator
from queue import Empty, SimpleQueue
import sys


_CALLBACK_FUNCTION = 0x30000
_MIM_DATA = 0x3C3


class _MidiInCaps(ctypes.Structure):
    _fields_ = [
        ("manufacturer", wintypes.WORD),
        ("product", wintypes.WORD),
        ("driver_version", wintypes.UINT),
        ("name", wintypes.WCHAR * 32),
        ("support", wintypes.DWORD),
    ]


class MidiInput:
    def __init__(self, name: str, status: int) -> None:
        if sys.platform != "win32":
            raise OSError("Виртуальный MIDI-вход доступен только в Windows")
        self._api = ctypes.WinDLL("winmm")
        self._api.midiInGetDevCapsW.argtypes = (
            ctypes.c_size_t, ctypes.POINTER(_MidiInCaps), wintypes.UINT,
        )
        self._api.midiInOpen.argtypes = (
            ctypes.POINTER(wintypes.HANDLE), wintypes.UINT,
            ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD,
        )
        self._api.midiInStart.argtypes = (wintypes.HANDLE,)
        self._api.midiInStop.argtypes = (wintypes.HANDLE,)
        self._api.midiInClose.argtypes = (wintypes.HANDLE,)
        self._handle = wintypes.HANDLE()
        self._messages: SimpleQueue[tuple[int, int]] = SimpleQueue()
        callback_type = ctypes.WINFUNCTYPE(
            None, wintypes.HANDLE, wintypes.UINT,
            ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
        )

        def receive(_handle, message, _instance, packed, _timestamp):
            if message == _MIM_DATA and (packed & 0xFF) == status:
                self._messages.put(((packed >> 8) & 127, (packed >> 16) & 127))

        # WinMM owns the callback pointer until midiInClose returns.
        self._callback = callback_type(receive)
        for index in range(self._api.midiInGetNumDevs()):
            caps = _MidiInCaps()
            if self._api.midiInGetDevCapsW(index, ctypes.byref(caps), ctypes.sizeof(caps)) or caps.name != name:
                continue
            result = self._api.midiInOpen(
                ctypes.byref(self._handle), index, self._callback, 0, _CALLBACK_FUNCTION,
            )
            if result:
                raise OSError(f"Не удалось открыть MIDI-вход «{name}» (MIDI {result})")
            result = self._api.midiInStart(self._handle)
            if result:
                self.close()
                raise OSError(f"Не удалось запустить MIDI-вход «{name}» (MIDI {result})")
            return
        raise OSError(f'Вход «{name}» не найден. Проверьте виртуальный порт в loopMIDI')

    def read(self) -> Iterator[tuple[int, int]]:
        while True:
            try:
                yield self._messages.get_nowait()
            except Empty:
                return

    def close(self) -> None:
        if self._handle.value:
            self._api.midiInStop(self._handle)
            result = self._api.midiInClose(self._handle)
            if result:
                raise OSError(f"Не удалось закрыть MIDI-вход (MIDI {result})")
            self._handle = wintypes.HANDLE()
