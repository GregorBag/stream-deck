"""Модальные пользовательские запросы настольного приложения."""

import json
from pathlib import Path
from collections.abc import Callable
from typing import Literal, cast

from PySide6.QtWidgets import QApplication, QFileDialog, QWidget

from application.configuration.models import PresetConfig, SoundButtonConfig, StoredConfiguration, VoiceEffect
from application.desktop.application_catalog import ApplicationCatalog
from application.desktop.ui.application_picker import ApplicationPicker
from application.desktop.ui.preset_dialog import PresetDialog
from application.desktop.ui.preset_edit_dialog import PresetEditDialog, PresetEditResult
from application.desktop.ui.stage_dialog import prompt
from application.desktop.ui.theme import asset_path


ExitChoice = Literal["save", "discard", "cancel"]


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

    def choose_button_assignment(self) -> Path | SoundButtonConfig | None:
        choice = prompt(
            self._parent,
            "Назначение кнопки",
            "Что будет делать кнопка?",
            [("cancel", "Отмена"), ("sound", "Звук из файла"), ("effect", "Эффект голоса")],
            focus="sound",
        )
        if choice == "sound":
            return self.choose_sound_file()
        if choice != "effect":
            return None

        filename, _ = QFileDialog.getOpenFileName(
            self._parent, "Выберите эффект голоса",
            str(asset_path("Телефон.json").parent),
            "Эффекты голоса (*.json)",
        )
        if not filename:
            return None
        try:
            path = Path(filename)
            if path.suffix.lower() != ".json":
                raise ValueError("Выберите файл эффекта с расширением .json")
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or not isinstance(data.get("effect"), str):
                raise ValueError("В файле эффекта требуется строковое поле effect")
            return SoundButtonConfig(
                display_name=data.get("name", path.stem),
                voice_effect=cast(VoiceEffect, data["effect"]),
            )
        except (OSError, ValueError, RecursionError) as error:
            self.show_error("Эффект голоса", str(error))
            return None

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
