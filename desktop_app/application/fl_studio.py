"""Управление FL Studio через выделенный MIDI-порт."""

from collections.abc import Callable
from hashlib import sha256
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic

from application.midi_input import MidiInput
from application.midi_output import MidiOutput
from application.desktop.ui.panel_layout import SOUND_BUTTON_ORDER
from panel.host.events import MutePressed, PresetPressed, SoundPressed
from panel.host.fader_pickup import FaderPickup, FaderPickupStatus
from panel.host.session import PanelSample


MIDI_PORT = "DJ Poltorashka"
# Те же номера использует device_dj_poltorashka.py внутри FL Studio.
LAUNCH_CC = 28
READ_MIXER_CC = 33
MUTE_FEEDBACK_CC = 32
FEEDBACK_CC_STATUS = 0xB2
PLAYLIST_MIDI_CHANNEL = 1  # MIDI channel 2, encoded as a zero-based value.
VOLUME_MIDI_CHANNEL = 3
MUTE_MIDI_CHANNEL = 4
DEFAULT_LOOP_NUMBERS = tuple(SOUND_BUTTON_ORDER.index(index) + 1 for index in range(len(SOUND_BUTTON_ORDER)))
DEFAULT_TRACK_NUMBERS = tuple(range(1, 5))
MIXER_TRACKS = tuple(range(17))
MAX_PLAYLIST_NUMBER = 128
_PREVIOUS_SCRIPT_HASHES = frozenset((
    "41c61c33df69baf9cf10dc9b697ea2593c7c085bfb0ad10f01dc7e2fa6086ac2",
    "1b4e6ed5a307d25366b1dc838edae92995e8dcc20b3a3c1c0e9e4f21d3e4ebdf",
    "b95ed096e2ba4e0c77602287ece733436928cd1f94179bd6ef60e2d7dc20f0a1",
))
_LOGGER = logging.getLogger(__name__)


def fl_studio_script_path(user_data: Path) -> Path:
    return user_data / "Settings" / "Hardware" / MIDI_PORT / "device_dj_poltorashka.py"


def install_fl_studio_script(user_data: Path, *, replace_existing: bool = True) -> Path:
    settings = user_data / "Settings"
    if not settings.is_dir():
        raise OSError(f"Каталог данных FL Studio не найден: {user_data}")
    destination = fl_studio_script_path(user_data)
    source = Path(__file__).with_name("fl_studio_scripts") / destination.name
    contents = source.read_bytes()
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as script:
            script.write(contents)
    except FileExistsError:
        if not replace_existing:
            return destination
        installed = destination.read_bytes()
        if installed == contents:
            return destination
        if sha256(installed.replace(b"\r\n", b"\n")).hexdigest() not in _PREVIOUS_SCRIPT_HASHES:
            raise OSError(f"Скрипт уже существует и отличается от встроенного: {destination}") from None
        temporary_path = None
        try:
            with NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                temporary.write(contents)
            temporary_path.replace(destination)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
    return destination


class FlStudioMode:
    def __init__(
        self,
        on_change: Callable[[], None],
        open_output: Callable[[str], MidiOutput] = MidiOutput,
        open_input: Callable[[str, int], MidiInput] = MidiInput,
    ) -> None:
        self._on_change = on_change
        self._open_output = open_output
        self._open_input = open_input
        self._output: MidiOutput | None = None
        self._input: MidiInput | None = None
        self.enabled = False
        self.error = ""
        self.sync_error = ""
        self.selected_loop: int | None = None
        self._mixer_tracks = list(DEFAULT_TRACK_NUMBERS)
        self._levels: dict[int, int] = {}
        self._muted: dict[int, bool] = {}
        self._faders = tuple(FaderPickup() for _ in DEFAULT_TRACK_NUMBERS)
        self._last_feedback = 0.0
        self._writes_since_request: set[int] = set()
        self._loop_numbers = list(DEFAULT_LOOP_NUMBERS)
        self._track_numbers = list(DEFAULT_TRACK_NUMBERS)

    @property
    def volumes(self) -> tuple[int | None, ...]:
        return tuple(round(self._levels[track] * 100 / 127) if track in self._levels else None
                     for track in self._mixer_tracks)

    @property
    def muted(self) -> tuple[bool | None, ...]:
        return tuple(self._muted.get(track) for track in self._mixer_tracks)

    @property
    def mixer_tracks(self) -> tuple[int, ...]:
        return tuple(self._mixer_tracks)

    @property
    def pickups(self) -> tuple[FaderPickupStatus | None, ...]:
        return tuple(
            fader.pending(self._levels[track] / 127) if track in self._levels else None
            for fader, track in zip(self._faders, self._mixer_tracks)
        )

    @property
    def midi_ready(self) -> bool:
        return self._output is not None

    @property
    def loop_numbers(self) -> tuple[int, ...]:
        return tuple(self._loop_numbers)

    @property
    def track_numbers(self) -> tuple[int, ...]:
        return tuple(self._track_numbers)

    def set_enabled(self, enabled: bool, *, allow_disconnected: bool = False) -> None:
        connection_error = ""
        if enabled and self._output is None:
            try:
                self._output = self._open_output(MIDI_PORT)
                self._input = self._open_input(MIDI_PORT, FEEDBACK_CC_STATUS)
                self._request_mixer()
            except OSError as error:
                self.close()
                if not allow_disconnected:
                    raise
                connection_error = str(error)
        elif not enabled:
            self.close()
        self.enabled = enabled
        self.error = connection_error
        self.sync_error = ""
        self.selected_loop = None
        self._levels.clear()
        self._muted.clear()
        self._last_feedback = monotonic()
        for fader in self._faders:
            fader.arm()
        self._read_feedback()
        self._on_change()

    def close(self) -> None:
        for port in (self._output, self._input):
            if port is None:
                continue
            try:
                port.close()
            except OSError:
                _LOGGER.exception("Не удалось закрыть MIDI-порт FL Studio")
        self._output = None
        self._input = None

    def reset_panel(self) -> None:
        was_selected = self.selected_loop is not None
        had_pickups = any(self.pickups)
        for fader in self._faders:
            fader.reset()
        self.selected_loop = None
        if was_selected or had_pickups:
            self._on_change()

    def poll_feedback(self) -> None:
        if self._output is None:
            return
        changed = self._read_feedback()
        if not self.sync_error and monotonic() - self._last_feedback > 1.5:
            self.sync_error = (
                "Нет ответа от микшера FL Studio. Обновите скрипт и проверьте, что у входа и выхода "
                "DJ Poltorashka в F10 → MIDI один номер Port и включён Enable MIDI output."
            )
            self._levels.clear()
            self._muted.clear()
            for fader in self._faders:
                fader.arm()
            changed = True
        try:
            self._request_mixer()
        except OSError as error:
            self._handle_midi_error(error)
            return
        if changed:
            self._on_change()

    def receive_feedback(self) -> None:
        if self._read_feedback():
            self._on_change()

    def _request_mixer(self) -> None:
        self._writes_since_request.clear()
        for track in dict.fromkeys(self._mixer_tracks):
            self._output.send_control_change(READ_MIXER_CC, track)

    def _read_feedback(self) -> bool:
        if self._input is None:
            return False
        changed = False
        for controller, value in self._input.read():
            is_mute = controller >= MUTE_FEEDBACK_CC
            track = controller - MUTE_FEEDBACK_CC if is_mute else controller
            if track not in self._mixer_tracks:
                continue
            self._last_feedback = monotonic()
            if is_mute:
                muted = bool(value)
                if self._muted.get(track) != muted:
                    self._muted[track] = muted
                    changed = True
            elif track not in self._writes_since_request and self._levels.get(track) != value:
                self._levels[track] = value
                self._arm_track(track)
                changed = True
            if self.sync_error:
                self.sync_error = ""
                changed = True
        return changed

    def set_control(self, control: str, index: int, value: int) -> None:
        if not self.enabled:
            return
        if control in ("volume", "mute", "mixer_track"):
            self._set_mixer_control(control, index, value)
            return
        if control == "loop":
            numbers = self._loop_numbers
        elif control == "track":
            numbers = self._track_numbers
        else:
            return
        if 0 <= index < len(numbers) and 1 <= value <= MAX_PLAYLIST_NUMBER and value != numbers[index]:
            numbers[index] = value
            self._on_change()

    def _set_mixer_control(self, control: str, index: int, value: int) -> None:
        if not 0 <= index < len(self._mixer_tracks):
            return
        track = self._mixer_tracks[index]
        try:
            if control == "mixer_track" and value in MIXER_TRACKS and value != track:
                self._mixer_tracks[index] = value
                if track not in self._mixer_tracks:
                    self._levels.pop(track, None)
                    self._muted.pop(track, None)
                self._faders[index].arm()
                if self._output is not None:
                    self._output.send_control_change(READ_MIXER_CC, value)
            elif control == "volume" and self._output is not None and track in self._levels and 0 <= value <= 100:
                self._send_volume(track, round(value * 127 / 100))
                self._arm_track(track)
            elif control == "mute" and self._output is not None:
                self._send_mute(track)
            else:
                return
        except OSError as error:
            self._handle_midi_error(error)
            return
        self._on_change()

    def _arm_track(self, track: int, except_index: int | None = None) -> None:
        for index, (fader, assigned) in enumerate(zip(self._faders, self._mixer_tracks)):
            if assigned == track and index != except_index:
                fader.arm()

    def _send_volume(self, track: int, value: int) -> None:
        self._output.send_control_change(track, value, channel=VOLUME_MIDI_CHANNEL)
        self._levels[track] = value
        self._writes_since_request.add(track)

    def _send_mute(self, track: int) -> None:
        self._output.send_control_change(track, 127, channel=MUTE_MIDI_CHANNEL)

    def _handle_midi_error(self, error: OSError) -> None:
        _LOGGER.warning("Ошибка MIDI для FL Studio: %s", error)
        self.close()
        self.selected_loop = None
        self.error = str(error)
        self._on_change()

    def handle_sample(self, sample: PanelSample) -> None:
        if sample.is_initial:
            self.reset_panel()
        changed = self._read_feedback()
        previous_pickups = self.pickups
        try:
            for index, (fader, raw, track) in enumerate(zip(self._faders, sample.state.sliders, self._mixer_tracks)):
                position = raw / 1023
                target = self._levels.get(track)
                if self._output is None or sample.is_initial or target is None:
                    fader.observe(position)
                elif fader.update(position, target / 127) is not None:
                    value = round(position * 127)
                    if value != target:
                        self._send_volume(track, value)
                        self._arm_track(track, except_index=index)
                        changed = True
            if self._output is None or sample.is_initial:
                if changed or previous_pickups != self.pickups:
                    self._on_change()
                return
            for event in sample.events:
                if isinstance(event, SoundPressed):
                    if self.selected_loop != event.button_index:
                        self.selected_loop = event.button_index
                        changed = True
                elif isinstance(event, MutePressed):
                    self._send_mute(self._mixer_tracks[event.channel_index])
                elif isinstance(event, PresetPressed) and self.selected_loop is not None:
                    track = self._track_numbers[event.preset_index]
                    block = self._loop_numbers[self.selected_loop] - 1
                    if track in DEFAULT_TRACK_NUMBERS:
                        self._output.send_control_change(LAUNCH_CC + track - 1, block)
                    else:
                        self._output.send_control_change(track - 1, block, channel=PLAYLIST_MIDI_CHANNEL)
        except OSError as error:
            self._handle_midi_error(error)
            return
        if changed or previous_pickups != self.pickups:
            self._on_change()
