# name=DJ Poltorashka

import device
import midi
import mixer
import playlist


# Индексы Playlist начинаются с 1, номер ячейки Performance Mode с 0.
# В Mixer индекс 0 соответствует Master.
VOLUME_CC = 20
MUTE_CC = 24
LAUNCH_CC = 28
TRACK_COUNT = 4
PLAYLIST_CC_STATUS = 0xB1
FEEDBACK_CC_STATUS = 0xB2
READ_VOLUMES_CC = 32
READ_MIXER_CC = 33
MUTE_FEEDBACK_CC = 32
VOLUME_CC_STATUS = 0xB3
MUTE_CC_STATUS = 0xB4
MAX_MIXER_TRACK = 16
# Бит заполненной ячейки в getLiveBlockStatus. FL Studio не всегда
# экспортирует это значение как midi.LB_Status_Filled.
LIVE_BLOCK_FILLED = 1


def OnMidiIn(event):
    if event.status == FEEDBACK_CC_STATUS:
        event.handled = True


def OnMidiMsg(event):
    status = event.midiId | event.midiChan
    if status == PLAYLIST_CC_STATUS:
        event.handled = True
        launch_clip(event.data1 + 1, event.data2)
        return
    if status in (VOLUME_CC_STATUS, MUTE_CC_STATUS):
        event.handled = True
        track = event.data1
        if track > MAX_MIXER_TRACK:
            return
        if status == VOLUME_CC_STATUS:
            mixer.setTrackVolume(track, event.data2 / 127)
        elif event.data2 == 127:
            mixer.muteTrack(track)
        return
    if status != 0xB0:
        return

    controller = event.data1
    value = event.data2
    if controller == READ_MIXER_CC:
        event.handled = True
        if value <= MAX_MIXER_TRACK and device.isAssigned():
            send_feedback(value, get_volume(value))
            send_feedback(MUTE_FEEDBACK_CC + value, 127 if mixer.isTrackMuted(value) else 0)
    elif controller == READ_VOLUMES_CC:
        event.handled = True
        if device.isAssigned():
            for index in range(TRACK_COUNT):
                send_feedback(VOLUME_CC + index, get_volume(index + 1))
    elif VOLUME_CC <= controller < VOLUME_CC + TRACK_COUNT:
        event.handled = True
        mixer.setTrackVolume(controller - VOLUME_CC + 1, value / 127)
    elif MUTE_CC <= controller < MUTE_CC + TRACK_COUNT:
        event.handled = True
        if value == 127:
            mixer.muteTrack(controller - MUTE_CC + 1)
    elif LAUNCH_CC <= controller < LAUNCH_CC + TRACK_COUNT:
        event.handled = True
        launch_clip(controller - LAUNCH_CC + 1, value)


def get_volume(track):
    return round(max(0.0, min(1.0, mixer.getTrackVolume(track))) * 127)


def send_feedback(controller, value):
    device.midiOutMsg(FEEDBACK_CC_STATUS | (controller << 8) | (value << 16))


def launch_clip(track, block):
    if playlist.getPerformanceModeState() and playlist.getLiveBlockStatus(track, block) & LIVE_BLOCK_FILLED:
        flags = midi.TLC_MuteOthers | midi.TLC_Fill | midi.TLC_TrackSnap
        playlist.triggerLiveClip(track, block, flags)
