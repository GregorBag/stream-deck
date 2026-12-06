"""Локальный HTML-микшер и его связь с контроллером приложения."""

import sys
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Property, QTimer, Qt, Signal, Slot
from PySide6.QtWebEngineWidgets import QWebEngineView

from application.desktop.web_page import load_page
from application.audio.models import AudioTarget
from application.configuration.defaults import create_default_stored_configuration
from application.desktop.ui.configuration_state import configuration_state
from application.desktop.ui.panel_layout import SOUND_BUTTON_ORDER
from application.fl_studio import DEFAULT_LOOP_NUMBERS, DEFAULT_TRACK_NUMBERS, MAX_PLAYLIST_NUMBER, MIXER_TRACKS
from panel.host.lighting import LightingPalette, RgbColor

if TYPE_CHECKING:
    from application.desktop.ui.main_window import MainWindowCallbacks
    from application.fl_studio import FlStudioMode


class MixerBridge(QObject):
    state_changed = Signal()
    volume_confirmed = Signal(int, int)

    def __init__(self, callbacks: "MainWindowCallbacks", parent):
        super().__init__(parent)
        self._callbacks = callbacks
        self._state = configuration_state(create_default_stored_configuration(), ())
        self._state.update(
            sound_order=list(SOUND_BUTTON_ORDER), playing=[], active_voice_effect=-1,
            pickup_color=LightingPalette().fader_pickup.to_hex(),
            has_fl_studio=callbacks.fl_studio_toggle_requested is not None,
            fl_studio_enabled=False, fl_studio_loop=-1,
            fl_studio_channels=[
                dict(track=track, volume=None, pickup=None, muted=None) for track in DEFAULT_TRACK_NUMBERS
            ],
            fl_studio_mixer_tracks=list(MIXER_TRACKS),
            fl_studio_sync_error="",
            fl_studio_loop_numbers=list(DEFAULT_LOOP_NUMBERS),
            fl_studio_track_numbers=list(DEFAULT_TRACK_NUMBERS),
            fl_studio_max_number=MAX_PLAYLIST_NUMBER,
            fl_studio_midi_ready=False,
        )

    @Property("QVariantMap", notify=state_changed)
    def state(self):
        return self._state

    def update(self, **changes):
        if any(self._state[key] != value for key, value in changes.items()):
            self._state.update(changes)
            self.state_changed.emit()

    @Slot(int, int)
    def set_volume(self, index, percent):
        if not 0 <= index < len(self._state["channels"]):
            return

        def apply_volume():
            if self._state["channels"][index]["assigned"] and 0 <= percent <= 100:
                self._callbacks.volume_changed(index, percent / 100)
            self.volume_confirmed.emit(index, self._state["channels"][index]["volume"])

        # A failed write can open a native modal dialog, just like a preset action.
        QTimer.singleShot(0, self, apply_volume)

    @Slot(int, str)
    def set_kind(self, index, kind):
        if 0 <= index < 4 and kind in ("unassigned", "master", "application", "microphone"):
            QTimer.singleShot(0, self, lambda: self._callbacks.channel_kind_changed(index, kind))

    @Slot(int, str)
    def import_sound(self, index, kind):
        if 0 <= index < len(self._state["sounds"]) and kind in ("sound", "effect"):
            QTimer.singleShot(0, self, lambda: self._callbacks.sound_import_requested(index, kind))

    @Slot(str, int, int)
    def set_fl_studio_control(self, control, index, value):
        callback = self._callbacks.fl_studio_control_changed
        if self._state["fl_studio_enabled"] and callback is not None:
            callback(control, index, value)

    @Slot(str, int)
    def activate(self, action, index):
        # Native dialogs may run a nested event loop. Release the WebChannel call first.
        callbacks = self._callbacks
        if action == "fl_studio" and callbacks.fl_studio_toggle_requested is not None:
            QTimer.singleShot(0, self, callbacks.fl_studio_toggle_requested)
            return
        if action == "save":
            QTimer.singleShot(0, self, callbacks.save_preset_requested)
            return
        if action in ("play", "clear") and 0 <= index < 8:
            if not self._state["sounds"][index]["assigned"]:
                return
            callback = callbacks.sound_requested if action == "play" else callbacks.sound_clear_requested
        elif action in ("load", "edit") and 0 <= index < 4 and self._state["presets"][index]["assigned"]:
            callback = callbacks.load_preset_requested if action == "load" else callbacks.edit_preset_requested
        elif action in ("mute", "application") and 0 <= index < 4:
            channel = self._state["channels"][index]
            if not channel["assigned"] or (action == "application" and not channel["application_enabled"]):
                return
            callback = callbacks.mute_toggled if action == "mute" else callbacks.application_requested
        else:
            return
        QTimer.singleShot(0, self, lambda: callback(index))


class StageView:
    def __init__(self, callbacks: "MainWindowCallbacks", parent=None):
        self._target_names: dict[AudioTarget, str] = {}
        self.widget = QWebEngineView(parent)
        self.widget.setObjectName("configuration_page")
        if sys.platform == "win32":
            # The shared backing store can drop a scanline at fractional DPI.
            self.widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self._bridge = MixerBridge(callbacks, self.widget)
        self._channel = load_page(self.widget, "index.html", "mixer", self._bridge)

    def render(self, stored, audio_states=(), pending_pickups=None):
        state = configuration_state(stored, audio_states, pending_pickups)
        reported = {update.channel_index: update for update in audio_states}
        for index, channel in enumerate(stored.active.channels):
            target = AudioTarget.for_channel(channel)
            if target is None:
                continue
            update = reported.get(index)
            if update is not None:
                if update.availability == "active" and update.display_name:
                    self._target_names[target] = update.display_name
                else:
                    self._target_names.pop(target, None)
            elif target in self._target_names:
                state["channels"][index]["name"] = self._target_names[target]
            elif stored.active_preset_slot and not channel.display_name and not channel.application_path:
                # Имя системного устройства станет известно при первом ответе аудиослужбы.
                state["channels"][index]["name"] = ""
        self._bridge.update(**state)

    def set_playing_sounds(self, indices):
        self._bridge.update(playing=sorted(indices))

    def set_active_voice_effect(self, index):
        self._bridge.update(active_voice_effect=index if index is not None else -1)

    def set_pickup_color(self, color: RgbColor) -> None:
        self._bridge.update(pickup_color=color.to_hex())

    def set_fl_studio_mode(self, mode: "FlStudioMode") -> None:
        self._bridge.update(
            fl_studio_enabled=mode.enabled,
            fl_studio_loop=mode.selected_loop if mode.selected_loop is not None else -1,
            fl_studio_channels=[
                dict(track=track, volume=volume, muted=muted,
                     pickup={"direction": pickup.direction, "position": round(pickup.position * 100)} if pickup else None)
                for track, volume, muted, pickup in zip(mode.mixer_tracks, mode.volumes, mode.muted, mode.pickups)
            ],
            fl_studio_sync_error=mode.error or mode.sync_error,
            fl_studio_loop_numbers=list(mode.loop_numbers),
            fl_studio_track_numbers=list(mode.track_numbers),
            fl_studio_midi_ready=mode.midi_ready,
        )
