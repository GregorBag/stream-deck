"""Модальные пользовательские запросы настольного приложения."""

from pathlib import Path
from collections.abc import Callable
from typing import Literal

from PySide6.QtWidgets import QApplication, QWidget

from application.configuration.models import PresetConfig, StoredConfiguration
from application.desktop.application_catalog import ApplicationCatalog
from application.desktop.ui.application_picker import ApplicationPicker
from application.desktop.ui.preset_dialog import PresetDialog
from application.desktop.ui.preset_edit_dialog import PresetEditDialog, PresetEditResult
from application.desktop.ui.stage_dialog import prompt
from application.desktop.ui.file_dialog import FileDialog


ExitChoice = Literal["save", "discard", "cancel"]


class DialogService:
    def __init__(self, parent: QWidget | None = None):
        self._window = parent

    @property
    def _parent(self):
        return QApplication.activeModalWidget() or self._window

    def choose_sound_file(self) -> Path | None:
        return FileDialog("Выберите звук", [".mp3", ".wav"], self._parent).choose()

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
            self.choose_sound_file,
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
