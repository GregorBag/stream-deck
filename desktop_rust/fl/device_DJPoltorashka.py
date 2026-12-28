#name=DJ Poltorashka
"""FL Studio MIDI controller. Commands use channel 15, feedback channel 16."""
import device
import general
import midi
import mixer
import playlist
import transport

PING = 119
VERSION = 83
REVISION = 6
STRONGER = 3
PROJECTS = {"DJ Poltorashka": 1, "DJ Poltorashka - Phonoteka": 2, "DJ Poltorashka - Stronger Stems": STRONGER}
# In these sections the unused pads contain optional remix loops.
SECTION_ROWS = {0: (2,), 1: (0, 2, 3), 7: (0, 1, 2)}
UNITY = 0.8
sent = {}
stopping = set()
active = False


def OnInit():
    global active
    active = False
    sent.clear()
    stopping.clear()


def send(cc, value):
    if sent.get(cc) != value:
        device.midiOutMsg(0xB0, 15, cc, value)
        sent[cc] = value


def block(index):
    return 1 + index // 8, index % 8


def status(index):
    track, column = block(index)
    return playlist.getLiveBlockStatus(track, column, midi.LB_Status_Default)


def clock():
    # Project time in ticks includes tempo changes and jumps. The live set is 4/4.
    ticks = general.getRecPPQ() * 4
    bar, phase = divmod(mixer.getSongTickPos(), ticks)
    send(51, int(phase * 128 / ticks))
    if sent.get(52) == STRONGER:
        send(54, int(bar) % 128)


def OnIdle():
    if not active or not device.isAssigned():
        return
    live = bool(playlist.getPerformanceModeState())
    playing = bool(transport.isPlaying())
    if not live and sent.get(48, 0) & 1:
        # The panel drops the entire snapshot outside Performance Mode.
        sent.clear()
    send(48, int(live) | (int(playing) << 1) | (int(bool(transport.isRecording())) << 2))
    if not live:
        stopping.clear()
        return
    if 52 not in sent:
        send(53, REVISION)
        send(52, PROJECTS.get(general.getProjectTitle(), 0))
    # Request BPM explicitly. Some hosts return thousandths of a BPM.
    bpm = mixer.getCurrentTempo(0)
    if bpm >= 1000:
        bpm /= 1000
    tempo = round(bpm * 10)
    send(49, tempo >> 7)
    send(50, tempo & 127)
    if playing:
        clock()
    else:
        stopping.clear()
    for i in range(4):
        send(40 + i, int(bool(mixer.isTrackMuted(i + 1))))
        level = round(mixer.getTrackVolume(i + 1) * 127 / UNITY)
        send(44 + i, max(0, min(level, 127)))
    for i in range(32):
        state = status(i) & 7
        if state & 4:
            # FL marks a looping clip as both playing and scheduled (7).
            # Only a different clip awaiting its first beat should blink.
            state &= ~2
        else:
            stopping.discard(i)
        send(i, state | (8 if i in stopping else 0))


def OnUpdateBeatIndicator(value):
    if value == 1 and active and device.isAssigned() and playlist.getPerformanceModeState():
        clock()


def OnProjectLoad(status):
    stopping.clear()
    sent.clear()


def start():
    if not transport.getLoopMode():
        transport.setLoopMode()
    if not transport.isPlaying():
        transport.start()


def launch(index):
    track, column = block(index)
    state = status(index)
    if not state:
        return
    stop = transport.isPlaying() and state & 4 and index not in stopping
    stopping.difference_update(range((track - 1) * 8, track * 8))
    # TrackSnap is zero. Fill applies the new selection to the live transport.
    flags = midi.TLC_TrackSnap | midi.TLC_Fill
    if stop:
        playlist.triggerLiveClip(track, -1, flags)
        stopping.add(index)
    else:
        playlist.triggerLiveClip(track, column, flags)
        if not transport.isPlaying():
            start()


def launch_section(column):
    rows = SECTION_ROWS.get(column, range(4))
    if not all(status(row * 8 + column) for row in rows):
        return
    stopping.clear()
    flags = midi.TLC_TrackSnap | midi.TLC_Fill
    for row in range(4):
        playlist.triggerLiveClip(row + 1, column if row in rows else -1, flags)
    if not transport.isPlaying():
        start()


def OnMidiMsg(event):
    global active
    if event.midiId != 0xB0 or event.midiChan != 14:
        return
    event.handled = True
    cc, value = event.data1, event.data2
    if cc == PING:
        active = value == VERSION and device.isAssigned()
        if active:
            sent.clear()
            send(PING, VERSION)
            OnIdle()
        return
    if not active or not playlist.getPerformanceModeState():
        return
    if 52 not in sent:
        OnIdle()
    if 16 <= cc < 48 and value:
        launch(cc - 16)
    elif 48 <= cc < 52 and value:
        mixer.muteTrack(cc - 47)
    elif 52 <= cc < 56:
        mixer.setTrackVolume(cc - 51, value * UNITY / 127)
    elif cc == 56 and value:
        start()
    elif cc == 57 and value:
        transport.stop()
    elif cc == 58 and value:
        transport.record()
    elif cc == 59 and 1 <= value <= 8 and sent.get(52) == STRONGER:
        launch_section(value - 1)
