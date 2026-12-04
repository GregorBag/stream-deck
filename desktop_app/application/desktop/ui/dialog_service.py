"""Модальные пользовательские запросы настольного приложения."""

from pathlib import Path
from collections.abc import Callable
from typing import Literal

from PySide6.QtWidgets import QApplication, QFileDialog, QWidget

from application.configuration.models import (
    MAX_PITCH_SEMITONES, MIN_PITCH_SEMITONES, ButtonAssignmentKind, PresetConfig,
    SoundButtonConfig, StoredConfiguration, VoiceEffect,
)
from application.desktop.application_catalog import ApplicationCatalog
from application.desktop.ui.application_picker import ApplicationPicker
from application.desktop.ui.preset_dialog import PresetDialog
from application.desktop.ui.preset_edit_dialog import PresetEditDialog, PresetEditResult
from application.desktop.ui.stage_dialog import StageDialog, prompt


ExitChoice = Literal["save", "discard", "cancel"]


_VOICE_EFFECT_NAMES: dict[VoiceEffect, str] = {
    "pitch": "Без эффекта",
    "robot": "Робот",
    "radio": "Рация",
    "monster": "Монстр",
    "echo": "Эхо",
}


class _VoiceEffectDialog(StageDialog):
    def __init__(self, parent, current: SoundButtonConfig | None):
        super().__init__(
            "voice-effect", "Эффект голоса", (490, 300), parent,
            effects=[dict(id=kind, name=name) for kind, name in _VOICE_EFFECT_NAMES.items()],
            effect=current.voice_effect if current else None,
            pitch=current.pitch_semitones if current else 0,
            min_pitch=MIN_PITCH_SEMITONES, max_pitch=MAX_PITCH_SEMITONES,
        )

    def handle_action(self, action, data):
        if action != "assign":
            super().handle_action(action, data)
            return
        effect = data.get("effect")
        if not isinstance(effect, str) or effect not in _VOICE_EFFECT_NAMES:
            return
        try:
            self.choice = SoundButtonConfig(
                display_name=_VOICE_EFFECT_NAMES[effect],
                voice_effect=effect,
                pitch_semitones=data.get("pitch"),
            )
        except ValueError:
            return
        self.accept()


class DialogService:
    def __init__(self, parent: QWidget | None = None):
        self._window = parent

    @property
    def _parent(self):
        return QApplication.activeModalWidget() or self._window

    def choose_sound_file(self) -> Path | None:
        filename, _ = QFileDialog.getOpenFileName(
            self._parent, "Выберите звук", "", "Звуковые файлы (*.mp3 *.wav)"
        )
        return Path(filename) if filename else None

    def choose_button_assignment(
        self, kind: ButtonAssignmentKind, current: SoundButtonConfig | None = None,
    ) -> Path | SoundButtonConfig | None:
        if kind == "sound":
            return self.choose_sound_file()

        dialog = _VoiceEffectDialog(self._parent, current)
        return dialog.choice if dialog.run() else None

    def choose_application_file(self) -> Path | None:
        return ApplicationPicker(ApplicationCatalog(), self._parent).choose()

    def choose_preset(
        self,
        stored: StoredConfiguration,
    ) -> tuple[int, str] | None:
        return PresetDialog(self._parent).choose(stored)

    def edit_preset(
        self,
        preset: PresetConfig,
        on_save: Callable[[PresetEditResult], bool],
    ) -> None:
        editor = PresetEditDialog(
            self.choose_application_file,
            self.choose_button_assignment,
            self.show_error,
            self._parent,
        )
        editor.edit(preset, on_save)

    def confirm_overwrite(self, name: str) -> bool:
        return prompt(self._parent, "Заменить пресет?", f"Заменить пресет «{name}»?",
                      [("cancel", "Отмена"), ("replace", "Заменить")], focus="cancel") == "replace"

    def ask_restore(self) -> bool:
        return prompt(self._parent, "Восстановить настройку?",
                      "С прошлого сеанса осталась несохранённая настройка.",
                      [("cancel", "Пропустить"), ("restore", "Восстановить")]) == "restore"

    def ask_exit(self) -> ExitChoice:
        return prompt(self._parent, "Сохранить перед выходом?",
                      "Активная настройка ещё не сохранена в пресет.",
                      [("cancel", "Отмена"), ("discard", "Выйти без сохранения"),
                       ("save", "Сохранить в пресет")]) or "cancel"

    def show_error(self, title: str, message: str) -> None:
        prompt(self._parent, title, message, [("ok", "Закрыть")])
