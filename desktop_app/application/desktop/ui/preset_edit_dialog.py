"""Редактор сохранённого пресета без изменения активной настройки."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtWidgets import QWidget

from application.configuration.editor import PanelConfigurationEditor
from application.configuration.models import (
    ButtonAssignmentKind, ChannelKind, MixerChannelConfig, PanelConfiguration, PresetConfig,
    SoundButtonConfig,
)
from application.desktop.ui.stage_dialog import StageDialog


@dataclass(frozen=True)
class PresetEditResult:
    name: str
    panel: PanelConfiguration
    sound_sources: tuple[Path | None, ...]


class PresetEditDialog(StageDialog):
    def __init__(
        self,
        choose_application: Callable[[], Path | None],
        choose_assignment: Callable[[ButtonAssignmentKind, SoundButtonConfig], Path | SoundButtonConfig | None],
        show_error: Callable[[str, str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("editor", "Изменить пресет", (940, 640), parent)
        self._choose_application = choose_application
        self._choose_assignment = choose_assignment
        self._show_error = show_error
        self._panel: PanelConfiguration | None = None
        self._sound_sources: list[Path | None] = [None] * 8
        self._on_save: Callable[[PresetEditResult], bool] | None = None

    def prepare(
        self,
        preset: PresetConfig,
        on_save: Callable[[PresetEditResult], bool],
    ) -> None:
        self._panel = preset.panel
        self._sound_sources = [None] * 8
        self._on_save = on_save
        self.page.update(name=preset.name)
        self._render()

    def edit(
        self,
        preset: PresetConfig,
        on_save: Callable[[PresetEditResult], bool],
    ) -> None:
        self.prepare(preset, on_save)
        self.run()

    def _render(self) -> None:
        if self._panel is None:
            return
        self.page.update(channels=[asdict(channel) for channel in self._panel.channels],
                         sounds=[source.stem if source else sound.display_name
                                 for source, sound in zip(self._sound_sources, self._panel.sound_buttons)])
        # Revert a rejected channel selection even when the model did not change.
        self.page.state_changed.emit()

    def handle_action(self, action, data):
        if action == "save":
            self._save(data["name"].strip())
        elif action == "kind":
            self._set_channel_kind(data["index"], data["value"])
        elif action == "application":
            self._choose_channel_application(data["index"])
        elif action == "volume":
            self._set_volume(data["index"], data["value"] / 100)
        elif action == "mute":
            self._toggle_mute(data["index"])
        elif action == "import":
            index, kind = data["index"], data["kind"]
            if 0 <= index < len(self._sound_sources) and kind in ("sound", "effect"):
                self._import_sound(index, kind)
        elif action == "clear":
            self._clear_sound(data["index"])
        else:
            super().handle_action(action, data)

    def _set_channel(self, index: int, channel: MixerChannelConfig) -> None:
        assert self._panel is not None
        try:
            self._panel = PanelConfigurationEditor.set_channel(self._panel, index, channel)
        except ValueError as error:
            self._show_error("Пресет", str(error))
        self._render()

    def _set_channel_kind(self, index: int, kind: ChannelKind) -> None:
        assert self._panel is not None
        current = self._panel.channels[index]
        path: str | None = None
        name: str | None = None
        if kind == "application":
            selected = self._choose_application()
            if selected is None:
                self._render()
                return
            path = str(selected)
            name = selected.stem
        self._set_channel(
            index,
            MixerChannelConfig(kind, current.volume, current.muted, path, name),
        )

    def _choose_channel_application(self, index: int) -> None:
        assert self._panel is not None
        selected = self._choose_application()
        if selected is None:
            return
        current = self._panel.channels[index]
        self._set_channel(
            index,
            MixerChannelConfig(
                "application", current.volume, current.muted,
                str(selected), selected.stem,
            ),
        )

    def _set_volume(self, index: int, volume: float) -> None:
        assert self._panel is not None
        self._panel = PanelConfigurationEditor.set_volume(self._panel, index, volume)
        self._render()

    def _toggle_mute(self, index: int) -> None:
        assert self._panel is not None
        self._panel = PanelConfigurationEditor.toggle_mute(self._panel, index)
        self._render()

    def _import_sound(self, index: int, kind: ButtonAssignmentKind) -> None:
        assert self._panel is not None
        selection = self._choose_assignment(kind, self._panel.sound_buttons[index])
        if selection is None:
            return
        if isinstance(selection, SoundButtonConfig):
            self._panel = PanelConfigurationEditor.set_sound(self._panel, index, selection)
            self._sound_sources[index] = None
        else:
            self._sound_sources[index] = selection
        self._render()

    def _clear_sound(self, index: int) -> None:
        assert self._panel is not None
        self._sound_sources[index] = None
        self._panel = PanelConfigurationEditor.clear_sound(self._panel, index)
        self._render()

    def _save(self, name: str) -> None:
        if self._panel is None or self._on_save is None:
            return
        if not name:
            self._show_error("Пресет", "Название пресета не должно быть пустым")
            return
        result = PresetEditResult(name, self._panel, tuple(self._sound_sources))
        if self._on_save(result):
            self.accept()
