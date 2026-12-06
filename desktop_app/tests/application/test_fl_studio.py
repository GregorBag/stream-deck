from hashlib import sha256
from pathlib import Path
from queue import SimpleQueue
import runpy
import sys
from types import SimpleNamespace

import pytest

from application import fl_studio
from application.desktop.ui.panel_layout import SOUND_BUTTON_ORDER
from application.fl_studio import FlStudioMode, install_fl_studio_script, MIDI_PORT
from panel.host.events import MutePressed, PresetPressed, SoundPressed
from panel.host.protocol import PanelState
from panel.host.session import PanelSample, PanelSession


def test_panel_protocol_launches_all_32_cells_and_controls_mixer(tmp_path, monkeypatch):
    (tmp_path / "Settings").mkdir()
    script = install_fl_studio_script(tmp_path)
    launches = []
    volumes = []
    mutes = []
    levels = [0.0] * 17
    muted_tracks = set()
    feedback = SimpleQueue()

    def publish_feedback(packed):
        feedback.put(packed)
        echo = SimpleNamespace(status=packed & 255, handled=False)
        on_input(echo)
        assert echo.handled

    monkeypatch.setitem(sys.modules, "device", SimpleNamespace(
        isAssigned=lambda: True, midiOutMsg=publish_feedback,
    ))
    monkeypatch.setitem(sys.modules, "midi", SimpleNamespace(
        TLC_TrackSnap=0, TLC_MuteOthers=1, TLC_Fill=2,
    ))
    def set_track_volume(track, value):
        levels[track] = value
        volumes.append((track, value))

    def toggle_mute(track):
        muted_tracks.symmetric_difference_update((track,))
        mutes.append(track)

    monkeypatch.setitem(sys.modules, "mixer", SimpleNamespace(
        getTrackVolume=lambda track: levels[track],
        setTrackVolume=set_track_volume,
        muteTrack=toggle_mute,
        isTrackMuted=muted_tracks.__contains__,
    ))
    playlist = SimpleNamespace(
        getPerformanceModeState=lambda: True,
        getLiveBlockStatus=lambda _track, _loop: 5,
        triggerLiveClip=lambda track, loop, flags: launches.append((track, loop, flags)),
    )
    monkeypatch.setitem(sys.modules, "playlist", playlist)
    callbacks = runpy.run_path(str(script))
    on_input = callbacks["OnMidiIn"]
    on_message = callbacks["OnMidiMsg"]

    class ScriptOutput:
        def send_control_change(self, controller, value, *, channel=0):
            event = SimpleNamespace(
                status=0xB0 | channel, midiId=0xB0, midiChan=channel,
                data1=controller, data2=value, handled=False,
            )
            on_input(event)
            if not event.handled:
                on_message(event)
            assert event.handled

    def open_output(name):
        assert name == MIDI_PORT
        return ScriptOutput()

    def read_feedback():
        while not feedback.empty():
            packed = feedback.get_nowait()
            assert packed & 255 == 0xB2
            yield (packed >> 8) & 127, (packed >> 16) & 127

    mode = FlStudioMode(lambda: None, open_output, lambda *_: SimpleNamespace(
        read=read_feedback, close=lambda: None,
    ))
    session = PanelSession(len)
    session.start(0)
    session.receive(b"HELLO DJ_POLTORASHKA 1\n", 1)

    def send_state(buttons=0, sliders=(0, 0, 0, 0)):
        values = " ".join(str(value) for value in sliders)
        for sample in session.receive(f"STATE {values} {buttons:04X}\n".encode(), 2).samples:
            mode.handle_sample(sample)

    send_state()
    mode.set_enabled(True)
    send_state(1 << 12)
    send_state()
    assert launches == []
    for loop in SOUND_BUTTON_ORDER:
        send_state(1 << loop)
        send_state()
        for track in range(4):
            send_state(1 << (12 + track))
            send_state()
    assert launches == [(track, loop, 3) for loop in range(8) for track in range(1, 5)]

    playlist.getLiveBlockStatus = lambda _track, _loop: 0
    send_state(1 << 12)
    send_state()
    assert len(launches) == 32

    for track in range(4):
        send_state(1 << (8 + track))
        send_state()
    assert mutes == [1, 2, 3, 4]
    send_state(sliders=(1023, 512, 256, 128))
    send_state(sliders=(1023, 512, 256, 128))
    assert volumes == [(1, 1.0), (2, 64 / 127), (3, 32 / 127), (4, 16 / 127)]

    mode.set_control("volume", 1, 25)
    assert volumes[-1] == (2, 32 / 127)
    assert mode.volumes == (100, 25, 25, 13)

    playlist.getLiveBlockStatus = lambda _track, _loop: 5
    mode.set_control("loop", 7, 128)
    mode.set_control("track", 0, 37)
    mode.set_control("track", 0, 129)
    send_state(1 << 12, sliders=(1023, 512, 256, 128))
    send_state(sliders=(1023, 512, 256, 128))
    send_state(1 << 13, sliders=(1023, 512, 256, 128))
    assert launches[-2:] == [(37, 127, 3), (2, 127, 3)]

    levels[1] = 45 / 127
    mode.poll_feedback()
    mode.receive_feedback()
    assert mode.volumes[0] == 35
    assert mode.pickups[0].direction == "down"
    volumes.clear()
    send_state(sliders=(700, 512, 256, 128))
    assert volumes == []
    send_state(sliders=(300, 512, 256, 128))
    assert volumes == [(1, 37 / 127)]
    assert mode.pickups[0] is None

    levels[0] = 1.0
    levels[16] = 0.5
    mode.set_control("mixer_track", 0, 0)
    mode.set_control("mixer_track", 1, 16)
    mode.poll_feedback()
    assert mode.mixer_tracks == (0, 16, 3, 4)
    assert mode.volumes[:2] == (100, 50)
    assert mode.pickups[0].direction == "up"
    mode.set_control("mute", 0, 0)
    send_state(1 << 9, sliders=(300, 512, 256, 128))
    assert mutes[-2:] == [0, 16]
    mode.set_control("volume", 1, 100)
    assert volumes[-1] == (16, 1.0)
    mode.poll_feedback()
    mode.poll_feedback()
    assert mode.muted[:2] == (True, True)


def test_midi_failure_does_not_send_more_events_until_reenabled():
    opened = []

    class Output:
        def __init__(self):
            self.closed = False
            self.messages = []

        def close(self):
            self.closed = True

        def send_control_change(self, controller, value, *, channel=0):
            if channel == 0 and controller == fl_studio.READ_MIXER_CC:
                return
            if len(opened) == 1:
                raise OSError("Disconnected")
            self.messages.append((controller, value))

    def open_output(_name):
        output = Output()
        opened.append(output)
        return output

    mode = FlStudioMode(lambda: None, open_output, lambda *_: SimpleNamespace(
        read=lambda: (), close=lambda: None,
    ))
    state = PanelState((0, 0, 0, 0), 0)
    mode.set_enabled(True)
    mode.handle_sample(PanelSample(state, is_initial=True))
    mode.handle_sample(PanelSample(PanelState((1023, 0, 0, 0), 0)))
    mode.set_control("volume", 0, 42)
    assert mode.volumes == (None,) * 4
    assert not mode.error
    mode.handle_sample(PanelSample(state, (MutePressed(0),)))
    assert opened[0].closed
    assert mode.enabled and mode.error == "Disconnected"
    mode.handle_sample(PanelSample(state, (MutePressed(1),)))
    mode.set_enabled(False)
    mode.set_enabled(True)
    mode.handle_sample(PanelSample(state, (SoundPressed(3),)))
    mode.handle_sample(PanelSample(state, is_initial=True))
    mode.handle_sample(PanelSample(state, (PresetPressed(0), MutePressed(3))))
    assert opened[1].messages == [(4, 127)]
    assert not mode.error and mode.selected_loop is None


def test_script_install_preserves_existing_changes(tmp_path: Path):
    (tmp_path / "Settings").mkdir()
    path = install_fl_studio_script(tmp_path)
    assert install_fl_studio_script(tmp_path) == path
    path.write_text("custom script", encoding="utf-8")
    with pytest.raises(OSError, match="отличается"):
        install_fl_studio_script(tmp_path)
    assert path.read_text(encoding="utf-8") == "custom script"


def test_script_install_updates_an_unmodified_previous_release(tmp_path, monkeypatch):
    (tmp_path / "Settings").mkdir()
    path = install_fl_studio_script(tmp_path)
    current = path.read_bytes()
    previous = b"# name=DJ Poltorashka\n# Previous version\n"
    monkeypatch.setattr(fl_studio, "_PREVIOUS_SCRIPT_HASHES", {sha256(previous).hexdigest()})
    path.write_bytes(previous.replace(b"\n", b"\r\n"))
    assert install_fl_studio_script(tmp_path) == path
    assert path.read_bytes() == current
