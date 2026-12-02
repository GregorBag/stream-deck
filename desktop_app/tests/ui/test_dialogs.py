import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog
from pytestqt.qtbot import QtBot

from application.configuration.defaults import (
    create_default_stored_configuration,
)
from application.configuration.models import PresetConfig, SoundButtonConfig, StoredConfiguration
from application.desktop.ui.dialog_service import DialogService
from application.desktop.ui.settings_dialog import SettingsDialog


def stored_with_first_preset() -> StoredConfiguration:
    stored = create_default_stored_configuration()
    return StoredConfiguration(
        active=stored.active,
        baseline=stored.baseline,
        presets=(PresetConfig("Работа", stored.active), None, None, None),
    )


def test_sound_assignment_opens_native_audio_picker(monkeypatch, tmp_path, in_next_dialog):
    sound = tmp_path / "track.WAV"
    calls = []

    def pick(*args):
        calls.append(args)
        return str(sound), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", pick)
    in_next_dialog(lambda page: page.click("#sound"))
    assert DialogService().choose_button_assignment() == sound
    assert calls == [(None, "Выберите звук", "", "Звуковые файлы (*.mp3 *.wav)")]


@pytest.mark.parametrize(("name", "effect"), [
    ("Робот", "robot"),
    ("Рация", "radio"),
    ("Монстр", "monster"),
    ("Эхо", "echo"),
])
def test_effect_assignment_opens_native_picker_with_bundled_effect(monkeypatch, in_next_dialog, name, effect):
    from pathlib import Path

    def pick(parent, caption, directory, file_filter):
        assert "*.json" in file_filter
        return str(Path(directory) / f"{name}.json"), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", pick)
    in_next_dialog(lambda page: page.click("#effect"))
    assert DialogService().choose_button_assignment() == SoundButtonConfig(
        display_name=name, voice_effect=effect
    )


@pytest.mark.parametrize("choice", ["cancel", "sound", "effect"])
def test_cancelled_assignment_returns_none(monkeypatch, in_next_dialog, choice):
    calls = []

    def cancel(*args):
        calls.append(args)
        return "", ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", cancel)
    in_next_dialog(lambda page: page.click(f"#{choice}"))
    assert DialogService().choose_button_assignment() is None
    assert len(calls) == (0 if choice == "cancel" else 1)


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
