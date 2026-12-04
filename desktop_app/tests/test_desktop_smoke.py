import json
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QFileDialog, QComboBox, QDialog, QFrame, QSlider, QStackedWidget, QSystemTrayIcon, QTabBar
from pytestqt.qtbot import QtBot

import application.bootstrap as bootstrap
from application.audio.models import AudioTargetAccess, AudioTargetSnapshot
from application.audio.routing_models import AudioDeviceDescriptor
from application.configuration.models import VoiceEffectSettings


class FakeAudioBackend:
    def open_target(self, target) -> AudioTargetAccess:
        return AudioTargetAccess(AudioTargetSnapshot(()), lambda volume, muted: None)


class FakeSoundPlayerFactory:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def update_mix_gains(self) -> None:
        pass

    def update_output_devices(self) -> None:
        pass


class FakeDeviceRegistry:
    def inputs(self) -> tuple[object, ...]:
        return ()

    def outputs(self) -> tuple[object, ...]:
        return ()

    def close(self) -> None:
        pass


class FakeRoutingService:
    instances: list["FakeRoutingService"] = []

    def __init__(self, registry, settings, on_status) -> None:
        self.start_count = 0
        self.close_count = 0
        self.effect_changes = []
        self.instances.append(self)

    def start(self) -> None:
        self.start_count += 1

    def apply(self, settings) -> None:
        pass

    def monitor_device(self):
        return None

    def cable_device(self):
        return None

    def set_voice_effect(self, effect):
        self.effect_changes.append(effect)

    def report_pipeline_error(self, message: str) -> None:
        pass

    def report_pipeline_active(self) -> None:
        pass

    def close(self) -> None:
        self.close_count += 1


def test_tabs_and_tray_navigate_within_main_window(
    stage_browser,
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bootstrap, "WindowsAudioBackend", FakeAudioBackend)
    monkeypatch.setattr(bootstrap, "QtSoundPlayerFactory", FakeSoundPlayerFactory)
    monkeypatch.setattr(bootstrap, "QtAudioDeviceRegistry", FakeDeviceRegistry)
    monkeypatch.setattr(bootstrap, "AudioRoutingService", FakeRoutingService)
    monkeypatch.setattr(bootstrap.WindowsAutostart, "is_enabled", lambda self: False)
    running = bootstrap.build_application(tmp_path)
    qtbot.addWidget(running.main_window.widget)
    try:
        running.controller.start(background=False, draft_available=False)
        tabs = running.main_window.widget.findChild(QTabBar, "main_navigation")
        pages = running.main_window.widget.findChild(QStackedWidget, "main_pages")
        assert tabs is not None
        assert pages is not None
        header = running.main_window.widget.findChild(QFrame, "brand_header")
        assert header.findChild(QTabBar) is tabs
        for width in (880, 1280):
            running.main_window.widget.resize(width, 820)
            qtbot.waitUntil(lambda: tabs.tabRect(1).right() == tabs.width() - 1)
            assert abs(tabs.tabRect(0).width() - tabs.tabRect(1).width()) <= 1
        assert [tabs.tabText(index) for index in range(tabs.count())] == [
            "Конфигурация", "Настройки",
        ]
        assert tabs.currentIndex() == 0
        assert not running.settings_dialog.widget.isWindow()

        configuration = stage_browser(running.main_window.configuration_view_.widget)
        assert configuration.evaluate("!document.querySelector('#pause')")
        configuration.change(".strip input", 42, "input")
        qtbot.waitUntil(lambda: running.configuration_service.stored_configuration.active.channels[0].volume == .42)

        qtbot.mouseClick(
            tabs, Qt.LeftButton, pos=tabs.tabRect(1).center(),
        )
        assert running.settings_dialog.widget.isVisible()
        settings = stage_browser(running.settings_dialog.widget)
        settings.expect("#input_device", "el.options[0].text", "Системное устройство")

        def select_tray_command(command):
            qtbot.waitUntil(lambda: not running.main_window.widget.isActiveWindow())
            # Windows delivers foreground changes asynchronously after hiding the window.
            # Let those events finish before simulating the user's next tray click.
            qtbot.wait(200)
            running.tray.icon.activated.emit(QSystemTrayIcon.ActivationReason.Context)
            stage_browser(running.tray.menu.widget).click("#" + command)
            qtbot.waitUntil(running.main_window.is_visible)

        for expected_index, command in enumerate(("open", "settings")):
            running.main_window.widget.showMinimized()
            running.main_window.hide()
            select_tray_command(command)
            assert running.main_window.is_visible()
            assert not running.main_window.widget.isMinimized()
            assert tabs.currentIndex() == expected_index
            assert pages.currentIndex() == expected_index

        running.main_window.hide()
        monkeypatch.setattr(
            FakeDeviceRegistry, "inputs",
            lambda self: (AudioDeviceDescriptor("new-mic", "Новый микрофон"),),
        )
        select_tray_command("settings")
        assert running.settings_dialog.widget.isVisible()
        settings.expect("#input_device", "Array.from(el.options, o => o.value).includes('new-mic')", True)

        running.controller.show_main_window()
        active = running.configuration_service.stored_configuration.active
        assert active.channels[0].volume == 0.42
        assert not running.settings_dialog.widget.isVisible()
        assert tabs.currentIndex() == 0
    finally:
        running.close()


def test_desktop_configuration_round_trip(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage_browser,
) -> None:
    monkeypatch.setattr(bootstrap, "WindowsAudioBackend", FakeAudioBackend)
    monkeypatch.setattr(
        bootstrap,
        "QtSoundPlayerFactory",
        FakeSoundPlayerFactory,
    )
    FakeRoutingService.instances.clear()
    monkeypatch.setattr(bootstrap, "QtAudioDeviceRegistry", FakeDeviceRegistry)
    monkeypatch.setattr(bootstrap, "AudioRoutingService", FakeRoutingService)
    running = bootstrap.build_application(tmp_path)
    qtbot.addWidget(running.main_window.widget)
    try:
        monkeypatch.setattr(
            running.dialogs,
            "choose_preset",
            lambda stored: (0, "Стрим"),
        )
        running.controller.start(background=False, draft_available=False)

        browser = stage_browser(running.main_window.configuration_view_.widget)
        browser.change(".strip input", 42, "input")
        qtbot.waitUntil(lambda: running.configuration_service.stored_configuration.active.channels[0].volume == .42)
        browser.expect(".strip input", "el.valueAsNumber", 42)
        browser.click("#save")
        browser.expect(".preset.chosen h3", "el.textContent", "Стрим")

        running.main_window.hide()
        assert not running.main_window.is_visible()
        running.controller.handle_instance_command("show")
        assert running.main_window.is_visible()

        saved = json.loads(
            running.paths.configuration_file.read_text(encoding="utf-8")
        )
        assert saved["active"]["channels"][0]["volume"] == 0.42
        assert saved["presets"][0]["name"] == "Стрим"
        assert saved["presets"][0]["panel"] == saved["active"]
    finally:
        running.close()

    routing = FakeRoutingService.instances[-1]
    assert routing.start_count == 1
    assert routing.close_count == 1


def test_stage_actions_work_again_after_modal_cancellation(qtbot, tmp_path, monkeypatch, stage_browser):
    monkeypatch.setattr(bootstrap, "WindowsAudioBackend", FakeAudioBackend)
    monkeypatch.setattr(bootstrap, "QtSoundPlayerFactory", FakeSoundPlayerFactory)
    monkeypatch.setattr(bootstrap, "QtAudioDeviceRegistry", FakeDeviceRegistry)
    monkeypatch.setattr(bootstrap, "AudioRoutingService", FakeRoutingService)
    monkeypatch.setattr(bootstrap.WindowsAutostart, "is_enabled", lambda self: False)
    running = bootstrap.build_application(tmp_path)
    qtbot.addWidget(running.main_window.widget)
    calls = []

    def cancel_modal(*args):
        dialog = QDialog(running.main_window.widget)
        QTimer.singleShot(0, dialog.reject)
        dialog.exec()
        calls.append("cancel")

    try:
        running.controller.start(background=False, draft_available=False)
        monkeypatch.setattr(running.dialogs, "choose_application_file", lambda: Path("C:/Apps/Player.exe"))
        running.controller.set_channel(0, "application")
        monkeypatch.setattr(running.dialogs, "choose_preset", lambda stored: (0, "Тест"))
        assert running.controller.save_active_to_preset()
        monkeypatch.setattr(running.dialogs, "choose_application_file", cancel_modal)
        monkeypatch.setattr(running.dialogs, "choose_button_assignment", cancel_modal)
        monkeypatch.setattr(running.dialogs, "edit_preset", cancel_modal)
        original = running.configuration_service.stored_configuration
        browser = stage_browser(running.main_window.configuration_view_.widget)
        for action in ("application", "import", "edit"):
            for _ in range(2):
                count = len(calls)
                if action == "import":
                    browser.change('.pad[data-index="0"] .sound-assignment', "sound")
                else:
                    browser.click(f'[data-index="0"] [data-action="{action}"]')
                qtbot.waitUntil(lambda: len(calls) == count + 1)
            assert running.configuration_service.stored_configuration == original
        assert calls == ["cancel"] * 6
    finally:
        running.close()


def test_programmable_button_assigns_effect_and_toggles_it(qtbot, tmp_path, monkeypatch, stage_browser, in_next_dialog):
    monkeypatch.setattr(bootstrap, "WindowsAudioBackend", FakeAudioBackend)
    monkeypatch.setattr(bootstrap, "QtSoundPlayerFactory", FakeSoundPlayerFactory)
    monkeypatch.setattr(bootstrap, "QtAudioDeviceRegistry", FakeDeviceRegistry)
    monkeypatch.setattr(bootstrap, "AudioRoutingService", FakeRoutingService)

    def assign(page):
        page.expect("#effect-kind", "el.selectedOptions[0].text", "Без эффекта")
        page.change("#effect-pitch", 3, "input")
        page.click("#assign")

    running = bootstrap.build_application(tmp_path)
    qtbot.addWidget(running.main_window.widget)
    choose_assignment = running.dialogs.choose_button_assignment

    def choose_with_pitch(*args):
        in_next_dialog(assign)
        return choose_assignment(*args)

    monkeypatch.setattr(running.dialogs, "choose_button_assignment", choose_with_pitch)
    try:
        running.controller.start(background=False, draft_available=False)
        browser = stage_browser(running.main_window.configuration_view_.widget)
        pad = '.pad[data-index="0"]'
        assignment = f"{pad} .sound-assignment"
        browser.expect(assignment, "Array.from(el.querySelectorAll('option:not([hidden])'), option => option.text)", [
            "Звук из файла", "Эффект голоса",
        ])
        browser.change(assignment, "effect")
        play = f'{pad} [data-action="play"]'
        browser.expect(play, "el.textContent", "Смена тона")
        browser.expect(assignment, "el.selectedOptions[0].text", "Заменить")
        browser.expect(f"{pad} small", "el.textContent", "Голосовой эффект")
        border = browser.element(pad, "getComputedStyle(el).borderColor")
        browser.click(play)
        browser.expect(play, "el.getAttribute('aria-pressed')", "true")
        browser.expect(f"{pad} .playing-label", "el.hidden", False)
        browser.expect(f"{pad} .status-dot", "el.getClientRects().length > 0 && getComputedStyle(el).backgroundColor", "rgb(169, 233, 90)")
        browser.expect(pad, "getComputedStyle(el).borderColor", border)
        browser.click(play)
        browser.expect(play, "el.getAttribute('aria-pressed')", "false")
        browser.expect(f"{pad} .playing-label", "el.hidden", True)
        browser.expect(f"{pad} .status-dot", "el.getClientRects().length", 0)
        assert running.audio_routing_service.effect_changes == [VoiceEffectSettings("pitch", 3), None]
    finally:
        running.close()
