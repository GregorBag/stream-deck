import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from application.configuration.defaults import (
    create_default_stored_configuration,
)
from application.configuration.models import PresetConfig, StoredConfiguration
from application.desktop.ui.dialog_service import DialogService
from application.desktop.ui.settings_dialog import SettingsDialog


def stored_with_first_preset() -> StoredConfiguration:
    stored = create_default_stored_configuration()
    return StoredConfiguration(
        active=stored.active,
        baseline=stored.baseline,
        presets=(PresetConfig("Работа", stored.active), None, None, None),
    )


def test_sound_file_browser_filters_and_opens(qtbot, tmp_path, in_next_dialog):
    folder = tmp_path / "audio"
    folder.mkdir()
    sound = folder / "track.WAV"
    sound.touch()
    (folder / "other.txt").touch()

    def choose(page):
        page.change("#path", str(folder))
        page.click("#open")
        page.expect("#entries", "el.options.length", 1)
        page.expect("#entries", "el.options[0].value", sound.name)
        page.change("#entries", sound.name)
        page.click("#open")

    in_next_dialog(choose)
    assert DialogService().choose_sound_file() == sound


def test_cancelled_file_dialog_returns_none(in_next_dialog):
    in_next_dialog(lambda page: page.click("#cancel"))
    assert DialogService().choose_sound_file() is None


def test_preset_dialog_returns_zero_based_slot_and_trimmed_name(in_next_dialog):
    def save(page):
        page.expect("#name", "el.value", "Работа")
        page.change("#slot", 3)
        page.expect("#name", "el.value", "")
        page.change("#name", "  Игры  ", "input")
        page.click("#save")
    in_next_dialog(save)
    assert DialogService().choose_preset(stored_with_first_preset()) == (3, "Игры")


def test_cancelled_preset_returns_none(in_next_dialog):
    in_next_dialog(lambda page: page.click("#cancel"))
    assert DialogService().choose_preset(stored_with_first_preset()) is None


@pytest.mark.parametrize(("button", "expected"), [("replace", True), ("cancel", False)])
def test_confirm_overwrite(in_next_dialog, button, expected):
    in_next_dialog(lambda page: page.click("#" + button))
    assert DialogService().confirm_overwrite("Работа") is expected


@pytest.mark.parametrize(("action", "button", "expected"), [
    ("ask_restore", "restore", True),
    ("ask_restore", "cancel", False),
    ("ask_exit", "save", "save"),
    ("ask_exit", "discard", "discard"),
    ("ask_exit", "cancel", "cancel"),
    ("ask_exit", None, "cancel"),
])
def test_session_dialog_actions(qtbot, in_next_dialog, action, button, expected):
    def respond(page):
        if button is None:
            qtbot.keyClick(page.view.focusProxy(), Qt.Key_Escape)
        else:
            page.click("#" + button)
    in_next_dialog(respond)
    assert getattr(DialogService(), action)() == expected


class FakeSettingsController:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self.requested: list[bool] = []
        self.error: OSError | None = None

    def autostart_enabled(self) -> bool:
        return self.enabled

    def set_autostart_enabled(self, enabled: bool) -> bool:
        self.requested.append(enabled)
        if self.error is not None:
            raise self.error
        self.enabled = enabled
        return self.enabled


def test_settings_dialog_reads_and_changes_autostart(qtbot: QtBot, stage_browser) -> None:
    controller = FakeSettingsController(enabled=False)
    errors: list[tuple[str, str]] = []
    dialog = SettingsDialog(controller, lambda title, message: errors.append((title, message)))
    qtbot.addWidget(dialog.widget)

    dialog.open()
    page = stage_browser(dialog.widget)
    page.click("#autostart")
    qtbot.waitUntil(lambda: bool(controller.requested))

    assert controller.requested == [True]
    page.expect("#autostart", "el.checked", True)
    assert errors == []


def test_settings_error_restores_actual_checkbox_state(qtbot: QtBot, stage_browser) -> None:
    controller = FakeSettingsController(enabled=False)
    controller.error = PermissionError("registry denied")
    errors: list[tuple[str, str]] = []
    dialog = SettingsDialog(controller, lambda title, message: errors.append((title, message)))
    qtbot.addWidget(dialog.widget)
    dialog.open()
    page = stage_browser(dialog.widget)

    page.click("#autostart")
    qtbot.waitUntil(lambda: bool(controller.requested))

    page.expect("#autostart", "el.checked", False)
    assert errors == [("Автозапуск", "registry denied")]
