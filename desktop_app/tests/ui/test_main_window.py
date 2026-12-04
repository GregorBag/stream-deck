from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QProgressBar,
    QSlider,
    QStatusBar,
    QStyle,
    QStyleOptionSlider,
    QWidget,
)
from pytestqt.qtbot import QtBot
from PySide6.QtWebEngineWidgets import QWebEngineView

from application.audio.models import ChannelAudioUpdate
from panel.host.connection import PanelConnectionStatus
from application.configuration.models import (
    MixerChannelConfig,
    PanelConfiguration,
    PresetConfig,
    SoundButtonConfig,
    StoredConfiguration,
)
from application.desktop.ui.main_window import MainWindow, MainWindowCallbacks
from application.desktop.ui.theme import make_icon


def no_arguments() -> None:
    return None


def one_argument(value: object) -> None:
    return None


def two_arguments(first: object, second: object) -> None:
    return None


def make_callbacks() -> MainWindowCallbacks:
    return MainWindowCallbacks(
        channel_kind_changed=two_arguments,
        application_requested=one_argument,
        volume_changed=two_arguments,
        mute_toggled=one_argument,
        sound_import_requested=two_arguments,
        sound_clear_requested=one_argument,
        save_preset_requested=no_arguments,
        load_preset_requested=one_argument,
        edit_preset_requested=one_argument,
        sound_requested=one_argument,
    )


class CallbackRecorder:
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def callbacks(self) -> MainWindowCallbacks:
        return MainWindowCallbacks(
            channel_kind_changed=lambda index, kind: self.calls.append(
                ("channel_kind", index, kind)
            ),
            application_requested=lambda index: self.calls.append(
                ("application", index)
            ),
            volume_changed=lambda index, volume: self.calls.append(
                ("volume", index, volume)
            ),
            mute_toggled=lambda index: self.calls.append(("mute", index)),
            sound_import_requested=lambda index, kind: self.calls.append(
                ("sound_import", index, kind)
            ),
            sound_clear_requested=lambda index: self.calls.append(
                ("sound_clear", index)
            ),
            sound_requested=lambda index: self.calls.append(("play", index)),
            save_preset_requested=lambda: self.calls.append(("save_preset",)),
            load_preset_requested=lambda index: self.calls.append(
                ("load_preset", index)
            ),
            edit_preset_requested=lambda index: self.calls.append(
                ("edit_preset", index)
            ),
        )


def make_stored_configuration() -> StoredConfiguration:
    panel = PanelConfiguration(
        channels=(
            MixerChannelConfig("unassigned", 0.0, False),
            MixerChannelConfig("master", 0.65, True, display_name="Система"),
            MixerChannelConfig(
                "application",
                0.4,
                False,
                application_path=r"C:\Apps\Player.exe",
                display_name="Player",
            ),
            MixerChannelConfig(
                "microphone",
                0.8,
                False,
                display_name="Микрофон",
            ),
        ),
        sound_buttons=(
            SoundButtonConfig("intro.mp3", "Заставка"),
            *(SoundButtonConfig() for _ in range(7)),
        ),
    )
    return StoredConfiguration(
        active=panel,
        baseline=panel,
        presets=(PresetConfig("Работа", panel), None, None, None),
    )


def test_closing_main_window_hides_it_without_quitting(qtbot: QtBot) -> None:
    main_window = MainWindow(make_callbacks())
    qtbot.addWidget(main_window.widget)
    main_window.show()

    assert main_window.is_visible()
    assert not QApplication.quitOnLastWindowClosed()

    main_window.widget.close()

    assert not main_window.is_visible()


def test_activate_raises_and_activates_visible_window(
    qtbot: QtBot,
    monkeypatch,
) -> None:
    main_window = MainWindow(make_callbacks())
    qtbot.addWidget(main_window.widget)
    calls: list[str] = []
    monkeypatch.setattr(main_window.widget, "raise_", lambda: calls.append("raise"))
    monkeypatch.setattr(
        main_window.widget,
        "activateWindow",
        lambda: calls.append("activate"),
    )

    main_window.activate()

    assert main_window.is_visible()
    assert calls == ["raise", "activate"]


def test_activate_restores_minimized_window(qtbot: QtBot) -> None:
    main_window = MainWindow(make_callbacks())
    qtbot.addWidget(main_window.widget)
    main_window.show()
    main_window.widget.showMinimized()
    assert main_window.widget.isMinimized()

    main_window.activate()

    assert not main_window.widget.isMinimized()



def test_main_window_embeds_configuration_and_renders_silently(qtbot, stage_browser):
    recorder = CallbackRecorder()
    window = MainWindow(recorder.callbacks())
    qtbot.addWidget(window.widget)
    window.render(make_stored_configuration())
    window.show()
    browser = stage_browser(window.widget.findChild(QWebEngineView, "configuration_page"))
    browser.expect('.strip[data-index="1"] input', "el.valueAsNumber", 65)
    browser.expect('.strip[data-index="2"] h3', "el.textContent", "Player")
    assert recorder.calls == []
    browser.click("#save")
    qtbot.waitUntil(lambda: recorder.calls == [("save_preset",)])


def test_card_clicks_activate_once_and_keep_nested_actions_separate(qtbot, stage_browser):
    recorder = CallbackRecorder()
    window = MainWindow(recorder.callbacks())
    qtbot.addWidget(window.widget)
    stored = make_stored_configuration()
    window.render(replace(
        stored, active_preset_slot=2,
        presets=(stored.presets[0], PresetConfig("Другой", stored.active), None, None),
    ))
    window.show()
    browser = stage_browser(window.configuration_view_.widget)
    pad = '.pad[data-index="0"]'
    preset = '.preset[data-index="0"]'
    assert browser.element(f"{pad} .sound-name", "getComputedStyle(el, '::before').content") == "none"

    for selector, expected in (
        (f"{pad} small", ("play", 0)),
        (f"{pad} .sound-name", ("play", 0)),
        (f"{pad} [data-action=clear]", ("sound_clear", 0)),
        (f"{preset} h3", ("load_preset", 0)),
        (f"{preset} .summary", ("load_preset", 0)),
        (f"{preset} [data-action=edit]", ("edit_preset", 0)),
        (f"{preset} [data-action=load]", ("load_preset", 0)),
    ):
        calls = [*recorder.calls, expected]
        browser.click(selector)
        qtbot.waitUntil(lambda: recorder.calls == calls)

    calls = [*recorder.calls, ("sound_import", 0, "effect"), ("save_preset",)]
    browser.element(f"{pad} .sound-assignment", "el.click()")
    browser.change(f"{pad} .sound-assignment", "effect")
    browser.click('.pad[data-index="1"] .pad-head')
    browser.click('.preset[data-index="1"] .preset-head small')
    browser.click('.preset[data-index="2"] .preset-head small')
    browser.click("#save")
    qtbot.waitUntil(lambda: recorder.calls == calls)


def test_configuration_hides_redundant_status(qtbot, stage_browser):
    window = MainWindow(make_callbacks())
    qtbot.addWidget(window.widget)
    window.show()
    browser = stage_browser(window.widget.findChild(QWebEngineView))
    assert browser.evaluate("!document.querySelector('#microphone, #active-preset')")
    assert window.widget.findChild(QStatusBar) is None


def test_header_does_not_claim_a_physical_panel_is_connected(qtbot):
    window = MainWindow(make_callbacks())
    qtbot.addWidget(window.widget)
    badge = window.widget.findChild(QLabel, "panel_connection_status")
    assert "не подключена" in badge.text().lower()
    light = window.widget.findChild(QLabel, "panel_connection_light")
    for code in ("connecting", "connected", "reconnecting", "disconnected"):
        window.set_panel_connection_status(PanelConnectionStatus(code))
        assert light.property("connected") == (code == "connected")


@pytest.mark.parametrize("channel_index", (1, 3))
def test_configuration_mute_icon_follows_rendered_state(qtbot, channel_index, stage_browser):
    window = MainWindow(make_callbacks())
    qtbot.addWidget(window.widget)
    stored = make_stored_configuration()
    window.show()
    page = stage_browser(window.configuration_view_.widget)
    channels = list(stored.active.channels)
    selector = f".strip:nth-child({channel_index + 1}) .mute"
    for muted in (True, False, True):
        channels[channel_index] = replace(channels[channel_index], muted=muted)
        window.render(replace(stored, active=replace(stored.active, channels=tuple(channels))))
        page.expect(selector, "el.getAttribute('aria-pressed')", str(muted).lower())
        page.expect(selector, "el.lastElementChild.textContent", "Включить звук" if muted else "Заглушить")


@pytest.mark.parametrize("value", (0, 100))
def test_configuration_fader_reaches_visible_track_ends(qtbot, value, stage_browser):
    window = MainWindow(make_callbacks())
    qtbot.addWidget(window.widget)
    stored = make_stored_configuration()
    channels = list(stored.active.channels)
    channels[1] = replace(channels[1], volume=value / 100)
    window.render(replace(stored, active=replace(stored.active, channels=tuple(channels))))
    window.show()
    page = stage_browser(window.configuration_view_.widget)
    page.expect(".strip:nth-child(2) input", "el.valueAsNumber", value)
    assert page.element(".strip:nth-child(2) .fader", """{
        const track = el.querySelector('.track').getBoundingClientRect();
        const cap = el.querySelector('.cap').getBoundingClientRect();
        const end = el.querySelector('input').valueAsNumber ? track.top : track.bottom;
        return Math.abs(cap.y + cap.height / 2 - end) < 1;
    }""")
