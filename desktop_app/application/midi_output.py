"""Отправка коротких MIDI-сообщений через Windows Multimedia API."""

import ctypes
from ctypes import wintypes
import sys


class _MidiOutCaps(ctypes.Structure):
    _fields_ = [
        ("manufacturer", wintypes.WORD),
        ("product", wintypes.WORD),
        ("driver_version", wintypes.UINT),
        ("name", wintypes.WCHAR * 32),
        ("technology", wintypes.WORD),
        ("voices", wintypes.WORD),
        ("notes", wintypes.WORD),
        ("channel_mask", wintypes.WORD),
        ("support", wintypes.DWORD),
    ]


class MidiOutput:
    def __init__(self, name: str) -> None:
        if sys.platform != "win32":
            raise OSError("Виртуальный MIDI-выход доступен только в Windows")
        self._api = ctypes.WinDLL("winmm")
        self._api.midiOutGetDevCapsW.argtypes = (
            ctypes.c_size_t, ctypes.POINTER(_MidiOutCaps), wintypes.UINT,
        )
        self._api.midiOutOpen.argtypes = (
            ctypes.POINTER(wintypes.HANDLE), wintypes.UINT,
            ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD,
        )
        self._api.midiOutShortMsg.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        self._api.midiOutClose.argtypes = (wintypes.HANDLE,)
        self._api.midiOutGetErrorTextW.argtypes = (wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)

        self._handle = wintypes.HANDLE()
        for index in range(self._api.midiOutGetNumDevs()):
            caps = _MidiOutCaps()
            result = self._api.midiOutGetDevCapsW(index, ctypes.byref(caps), ctypes.sizeof(caps))
            if result == 0 and caps.name == name:
                self._check(self._api.midiOutOpen(ctypes.byref(self._handle), index, 0, 0, 0))
                return
        raise OSError(f'Создайте и запустите виртуальный MIDI-порт «{name}» в loopMIDI')

    def send_control_change(self, controller: int, value: int, *, channel: int = 0) -> None:
        if not (0 <= controller <= 127 and 0 <= value <= 127):
            raise ValueError("Номер и значение MIDI CC должны быть от 0 до 127")
        if not 0 <= channel <= 15:
            raise ValueError("Индекс MIDI-канала должен быть от 0 до 15")
        if not self._handle.value:
            raise OSError("MIDI-порт закрыт")
        message = (0xB0 | channel) | (controller << 8) | (value << 16)
        self._check(self._api.midiOutShortMsg(self._handle, message))

    def close(self) -> None:
        if self._handle.value:
            self._check(self._api.midiOutClose(self._handle))
            self._handle = wintypes.HANDLE()

    def _check(self, result: int) -> None:
        if result:
            buffer = ctypes.create_unicode_buffer(256)
            self._api.midiOutGetErrorTextW(result, buffer, len(buffer))
            raise OSError(f"MIDI ({result}): {buffer.value}" if buffer.value else f"Ошибка MIDI ({result})")
