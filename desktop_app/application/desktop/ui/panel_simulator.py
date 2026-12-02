"""Симулятор физических органов управления."""

from PySide6.QtCore import Slot, QTimer

from application.desktop.web_page import WebPanel
from application.desktop.ui.configuration_state import channel_name
from application.desktop.ui.panel_layout import SOUND_BUTTON_NUMBERS, SOUND_BUTTON_ORDER
from panel.host.events import MutePressed, PanelPauseChanged, PresetPressed, SliderChanged, SoundPressed


class PanelSimulator(WebPanel):
    def __init__(self, on_event):
        super().__init__("simulator.html", "panel_simulator", dict(
            channels=[], sounds=[], positions=[0] * 4, pickup=[False] * 4,
            order=list(SOUND_BUTTON_ORDER), paused=False, physical=False,
            status="", active_slot=None, active_voice_effect=-1,
        ))
        self._on_event = on_event

    def render(self, panel):
        channels = [dict(name=channel_name(c), volume=round(c.volume * 100),
                         kind=c.channel_kind, muted=c.muted) for c in panel.channels]
        sounds = [dict(name=s.display_name or "", number=SOUND_BUTTON_NUMBERS[i],
                       assigned=s.assigned, voice_effect=s.voice_effect is not None)
                  for i, s in enumerate(panel.sound_buttons)]
        self.update(channels=channels, sounds=sounds)

    def set_active_slot(self, slot):
        self.update(active_slot=slot)

    def set_active_voice_effect(self, index: int | None) -> None:
        self.update(active_voice_effect=index if index is not None else -1)

    def set_physical_mode(self, enabled):
        self.update(physical=enabled)

    def set_physical_state(self, state):
        self.update(positions=[round(raw * 100 / 1023) for raw in state.sliders])

    def set_fader_pickup(self, statuses):
        self.update(pickup=list(statuses))

    def set_status(self, message):
        self.update(status=message)

    @Slot(str, int, int)
    def control(self, action, index, value):
        # Обработчик пресета может открыть модальный диалог.
        QTimer.singleShot(0, self, lambda: self._dispatch(action, index, value))

    def _dispatch(self, action, index, value):
        state = self.state
        if action == "pause":
            self.update(paused=bool(value))
            self._on_event(PanelPauseChanged(bool(value)))
        elif state["paused"]:
            return
        elif action == "preset" and 0 <= index < 4:
            self._on_event(PresetPressed(index))
        elif action == "sound" and 0 <= index < len(state["sounds"]) and state["sounds"][index]["assigned"]:
            self.set_status(f"Кнопка {SOUND_BUTTON_NUMBERS[index]} нажата")
            self._on_event(SoundPressed(index))
        elif 0 <= index < len(state["channels"]) and state["channels"][index]["kind"] != "unassigned":
            if action == "mute":
                self._on_event(MutePressed(index))
            elif action == "slider" and 0 <= value <= 100:
                self._on_event(SliderChanged(index, value / 100))

    def show(self):
        self.widget.show()

    def hide(self):
        self.widget.hide()

    def is_visible(self):
        return self.widget.isVisible()
