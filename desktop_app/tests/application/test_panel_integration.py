from dataclasses import replace
from types import SimpleNamespace

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLabel

import application.bootstrap as bootstrap
from panel.host.protocol import LedUpdate, PanelState, StreamDecoder, encode_message
from panel.host.transport import EMULATOR_PORT, EmulatedPanelTransport, PanelPort
from panel.host.worker import PanelCoordinator
from test_bootstrap import (
    RecordingAudioBackend, RecordingAudioCoordinator, RecordingAudioService,
    RecordingDeviceRegistry, RecordingRoutingService,
)


def build_running(qtbot, tmp_path, monkeypatch, *, port_provider=None, before_open=None, calibration_replies=None):
    transports = []
    class RecordingTransport(EmulatedPanelTransport):
        def __init__(self):
            super().__init__()
            self.sent = []
        def write(self, data):
            self.sent.append(data)
            if calibration_replies is not None and data.startswith(b"CAL "):
                self._incoming.extend(calibration_replies[data].pop(0))
                return len(data)
            return super().write(data)
    def factory(name):
        if before_open:
            before_open(name)
        transport = RecordingTransport()
        transports.append(transport)
        return transport
    def coordinator(on_events, on_status, **kwargs):
        return PanelCoordinator(on_events, on_status, factory=factory,
                                port_provider=port_provider or (lambda: (PanelPort(EMULATOR_PORT, "Имитатор платы"),)),
                                poll_interval_ms=5, **kwargs)
    monkeypatch.setattr(bootstrap, "WindowsAutostart", lambda *args: SimpleNamespace(is_enabled=lambda: False))
    monkeypatch.setattr(bootstrap, "QtAudioDeviceRegistry", RecordingDeviceRegistry)
    monkeypatch.setattr(bootstrap, "AudioRoutingService", RecordingRoutingService)
    monkeypatch.setattr(bootstrap, "PanelCoordinator", coordinator)
    monkeypatch.setattr(bootstrap, "WindowsAudioBackend", RecordingAudioBackend)
    monkeypatch.setattr(bootstrap, "AudioService", RecordingAudioService)
    monkeypatch.setattr(bootstrap, "AudioCoordinator", RecordingAudioCoordinator)
    running = bootstrap.build_application(tmp_path)
    running.controller.start(background=True, draft_available=False)
    return running, transports


def test_restart_reconnects_to_saved_port_until_manually_disconnected(qtbot, tmp_path, monkeypatch):
    ports = [PanelPort("COM7", "USB")]
    attempted = []

    def open_port(name):
        attempted.append(name)
        if not ports:
            raise OSError("Плата отключена")

    def start():
        return build_running(qtbot, tmp_path, monkeypatch, port_provider=lambda: tuple(ports), before_open=open_port)[0]

    running = start()
    try:
        assert running.panel_coordinator.selected_port is None
        running.settings_dialog.change("connect", "COM7")
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "connected")
    finally:
        running.close()

    ports.clear()
    running = start()
    try:
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "reconnecting")
        ports.append(PanelPort("COM7", "USB"))
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "connected")
        assert len(attempted) >= 3 and set(attempted) == {"COM7"}
        running.settings_dialog.refresh()
        assert running.settings_dialog.state["port"] == "COM7"
        running.settings_dialog.change("disconnect", "")
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "disconnected")
    finally:
        running.close()

    running = start()
    try:
        assert running.panel_coordinator.selected_port is None
    finally:
        running.close()


def test_restart_ignores_saved_emulator_port(qtbot, tmp_path, monkeypatch):
    settings = QSettings(str(tmp_path / "panel.ini"), QSettings.IniFormat)
    settings.setValue("port", EMULATOR_PORT)
    settings.sync()

    running, _ = build_running(
        qtbot, tmp_path, monkeypatch, port_provider=lambda: (PanelPort("COM7", "USB"),),
    )
    try:
        qtbot.waitUntil(lambda: running.panel_coordinator.selected_port is None
                        and bool(running.panel_coordinator.ports))
        running.settings_dialog.refresh()
        assert running.settings_dialog.state["port"] == ""
        assert [option["value"] for option in running.settings_dialog.state["ports"]] == ["", "COM7"]
        assert running.panel_coordinator.status.code == "disconnected"
    finally:
        running.close()


def test_restart_recovers_renumbered_ch340_and_saves_port_after_handshake(qtbot, tmp_path, monkeypatch):
    settings = QSettings(str(tmp_path / "panel.ini"), QSettings.IniFormat)
    settings.setValue("port", "COM3")
    settings.sync()
    ch340 = (0x1A86, 0x7523)
    ports = [PanelPort("COM5", "USB-SERIAL CH340", ch340),
             PanelPort("COM6", "USB-SERIAL CH340", ch340),
             PanelPort("COM9", "Other serial device")]
    attempted = []

    def open_port(name):
        attempted.append(name)
        if name == "COM3":
            raise OSError("Порт недоступен")

    running, _ = build_running(
        qtbot, tmp_path, monkeypatch, port_provider=lambda: tuple(ports), before_open=open_port,
    )
    try:
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "reconnecting")
        assert attempted == ["COM3"]
        assert settings.value("port") == "COM3"
        assert running.settings_dialog.state["port"] == "COM3"

        ports.pop(1)
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "connected", timeout=3500)
        assert attempted[-1] == "COM5"
        assert set(attempted) == {"COM3", "COM5"}
        assert running.panel_coordinator.selected_port == "COM5"
        assert running.settings_dialog.state["port"] == "COM5"
        settings.sync()
        assert settings.value("port") == "COM5"
    finally:
        running.close()


def connect_emulator(qtbot, running, stage_browser):
    running.main_window.show_page("settings")
    settings = stage_browser(running.settings_dialog.widget)
    settings.expect("#port", f"Array.from(el.options, o => o.value).includes('{EMULATOR_PORT}')", True)
    settings.change("#port", EMULATOR_PORT)
    settings.click("#connect")
    qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "connected")
    assert running.main_window.widget.findChild(QLabel, "panel_connection_status").text() == "Имитатор подключён"


def test_fader_calibration_in_settings_retries_and_resets_pickup(qtbot, tmp_path, monkeypatch, stage_browser):
    final_state = encode_message(PanelState((1023,) * 4, 0))
    replies = {
        b"CAL START\n": [b"CAL READY\n"] * 3,
        b"CAL LOW\n": [b"CAL UNSTABLE\n", b"CAL LOW_OK\n", b"CAL LOW_OK\n"],
        b"CAL HIGH\n": [b"CAL RANGE_ERROR\n", b"CAL SAVED\n" + final_state],
        b"CAL CANCEL\n": [b"CAL CANCELLED\n" + final_state] * 2,
    }
    running, transports = build_running(
        qtbot, tmp_path, monkeypatch, port_provider=lambda: (PanelPort("COM7", "USB"),),
        calibration_replies=replies,
    )
    try:
        running.main_window.show_page("settings")
        settings = stage_browser(running.settings_dialog.widget)
        action = "#calibration-action"
        settings.expect(action, "el.disabled", True)
        settings.expect("#calibration-instructions", "el.hidden", True)
        assert settings.element("#calibration", "el.previousElementSibling.id") == "lighting"
        running.settings_dialog.change("connect", "COM7")
        settings.expect(action, "el.disabled", False)
        running.panel_coordinator.move_emulated_slider(0, 1023)
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state is not None
                        and running.panel_coordinator.latest_state.sliders[0] == 1023)
        running.panel_coordinator.move_emulated_slider(0, 400)
        def volume():
            return running.configuration_service.stored_configuration.active.channels[0].volume
        qtbot.waitUntil(lambda: volume() == 400 / 1023)

        settings.click(action)
        settings.expect(action, "el.textContent", "Запомнить минимум")
        settings.expect("#calibration-instructions", "el.hidden", False)
        settings.expect("#calibration-instructions", "el.textContent", "Опустите все четыре ползунка вниз до упора.")
        settings.click(action)
        settings.expect("#calibration-status", "el.textContent.includes('повторите замер')", True)
        settings.click(action)
        settings.expect(action, "el.textContent", "Запомнить максимум")
        settings.expect("#calibration-instructions", "el.textContent", "Поднимите все четыре ползунка вверх до упора.")
        settings.click(action)
        settings.expect(action, "el.textContent", "Запомнить минимум")
        settings.click(action)
        settings.expect(action, "el.textContent", "Запомнить максимум")
        settings.click(action)
        settings.expect("#calibration-status", "el.textContent", "Калибровка сохранена на панели.")
        settings.expect("#calibration-instructions", "el.hidden", True)
        assert running.panel_coordinator.latest_state.sliders == (1023,) * 4
        assert volume() == 400 / 1023

        running.main_window.show_page("configuration")
        running.main_window.show_page("settings")
        settings.expect("#calibration-status", "el.hidden", True)

        settings.click(action)
        settings.expect("#calibration-cancel", "el.hidden", False)
        settings.click("#calibration-cancel")
        settings.expect("#calibration-status", "el.textContent", "Калибровка отменена.")
        running.main_window.show_page("configuration")
        running.main_window.show_page("settings")
        settings.expect("#calibration-status", "el.hidden", True)

        settings.click(action)
        settings.expect("#calibration-cancel", "el.hidden", False)
        running.main_window.show_page("configuration")
        qtbot.waitUntil(lambda: transports[0].sent.count(b"CAL CANCEL\n") == 2)
        qtbot.waitUntil(lambda: running.settings_dialog.state["calibration_step"] == "START")
        running.main_window.show_page("settings")
        settings.expect("#calibration-status", "el.hidden", True)
    finally:
        running.close()


def test_fader_calibration_times_out_with_older_firmware(qtbot, tmp_path, monkeypatch, stage_browser):
    running, transports = build_running(
        qtbot, tmp_path, monkeypatch, port_provider=lambda: (PanelPort("COM7", "USB"),),
        calibration_replies={b"CAL START\n": [b""], b"CAL CANCEL\n": [b""]},
    )
    try:
        running.main_window.show_page("settings")
        settings = stage_browser(running.settings_dialog.widget)
        running.settings_dialog.change("connect", "COM7")
        settings.expect("#calibration-action", "el.disabled", False)
        settings.click("#calibration-action")
        settings.expect("#calibration-action", "el.disabled", True)
        settings.expect("#calibration-status", "el.textContent.includes('нужна прошивка')", True)
        settings.expect("#calibration-action", "el.disabled", False)
        qtbot.waitUntil(lambda: b"CAL CANCEL\n" in transports[0].sent)
        assert running.panel_coordinator.status.code == "connected"
    finally:
        running.close()


def test_stage_tracks_audio_and_emulated_pickup(qtbot, tmp_path, monkeypatch, stage_browser):
    from PySide6.QtCore import Qt
    from application.audio.models import ChannelAudioUpdate

    running, _ = build_running(qtbot, tmp_path, monkeypatch)
    try:
        errors = []
        monkeypatch.setattr(running.dialogs, "show_error", lambda title, message: errors.append((title, message)))
        running.main_window.widget.resize(880, 570)
        running.main_window.show()
        view = running.main_window.configuration_view_.widget
        browser = stage_browser(view)
        browser.click(".strip .mute")
        browser.expect(".strip .mute", "el.getAttribute('aria-pressed')", "true")
        browser.element(".strip input", "el.focus()")
        qtbot.keyClick(view.focusProxy(), Qt.Key_Home)
        qtbot.keyClick(view.focusProxy(), Qt.Key_Up)
        qtbot.waitUntil(lambda: running.configuration_service.stored_configuration.active.channels[0].volume == 0.01)
        assert running.audio_coordinator.applied[-1].channels[0].muted
        running.controller.handle_audio_updates((ChannelAudioUpdate(
            0, 0.7, True, "active", "Динамики", True, revision=running.audio_coordinator.revision,
        ),))
        browser.expect(".strip output", "el.textContent", "70")
        browser.expect(".strip .pickup-hint", "el.hidden", True)
        connect_emulator(qtbot, running, stage_browser)
        running.main_window.show_page("configuration")
        browser.expect(".strip .pickup-hint", "el.innerText.replace(/\\s+/g, ' ')", "На панели 0%")
        browser.expect(".strip output", "el.textContent", "70")
        browser.expect(".strip:nth-child(2) .pickup-hint", "el.hidden", True)
        input_bounds = browser.element(".strip input", "el.getBoundingClientRect().toJSON()")
        running.panel_coordinator.move_emulated_slider(0, round(0.4 * 1023))
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state.sliders[0] == round(0.4 * 1023))
        browser.expect(".strip .pickup-hint", "el.innerText.replace(/\\s+/g, ' ')", "На панели 40%")
        browser.expect(".strip input", "el.valueAsNumber", 70)
        running.panel_coordinator.move_emulated_slider(0, round(0.71 * 1023))
        browser.expect(".strip output", "el.textContent", "71")
        browser.expect(".strip .pickup-hint", "el.hidden", True)
        assert browser.element(".strip input", "el.getBoundingClientRect().toJSON()") == input_bounds
        browser.expect(".strip .mute", "el.getAttribute('aria-pressed')", "true")
        running.controller.set_volume(0, 0.4)
        browser.expect(".strip .pickup-hint", "el.innerText.replace(/\\s+/g, ' ')", "На панели 71%")
        browser.expect(".strip output", "el.textContent", "40")
        running.panel_coordinator.move_emulated_slider(0, 1023)
        browser.expect(".strip .pickup-hint", "el.innerText.replace(/\\s+/g, ' ')", "На панели 100%")
        bounds = browser.evaluate("""Object.fromEntries(
            Object.entries({hint: '.pickup-hint', strip: '.strip', mark: '.scale span', reading: '.reading'})
                .map(([name, selector]) => [name, document.querySelector(selector).getBoundingClientRect().toJSON()])
        )""")
        hint, strip, mark, reading = (bounds[name] for name in ("hint", "strip", "mark", "reading"))
        assert strip["left"] <= hint["left"] <= hint["right"] <= strip["right"]
        assert reading["bottom"] <= hint["top"] <= hint["bottom"] <= mark["top"]
        running.panel_coordinator.select_port(None)
        browser.expect(".strip .pickup-hint", "el.hidden", True)
        assert not errors
    finally:
        running.close()


def test_emulated_buttons_route_once_and_lighting_follows_mute(qtbot, tmp_path, monkeypatch, stage_browser):
    running, transports = build_running(qtbot, tmp_path, monkeypatch)
    try:
        connect_emulator(qtbot, running, stage_browser)
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state is not None)
        assert running.panel_coordinator.latest_state.sliders == (0, 0, 0, 0)
        assert running.configuration_service.stored_configuration.active.channels[0].volume == 1.0
        running.main_window.show_page("configuration")
        browser = stage_browser(running.main_window.configuration_view_.widget)
        assert not running.configuration_service.stored_configuration.active.channels[0].muted
        running.panel_coordinator.press_emulated_button(8)
        qtbot.waitUntil(lambda: running.configuration_service.stored_configuration.active.channels[0].muted)
        qtbot.waitUntil(lambda: any(data.startswith(b"LEDS ") for data in transports[0].sent))
        def latest_led():
            values = [message for data in transports[0].sent for message in StreamDecoder().feed(data).messages if isinstance(message, LedUpdate)]
            return values[-1] if values else None
        qtbot.waitUntil(lambda: latest_led() is not None and latest_led().colors[16] == (128, 108, 0))
        running.panel_coordinator.move_emulated_slider(0, 1023)
        qtbot.waitUntil(lambda: latest_led() is not None and latest_led().colors[16] == (128, 0, 0))
        browser.expect(".mute", "el.getAttribute('aria-pressed')", "true")
        running.main_window.show_page("settings")
        stage_browser(running.settings_dialog.widget).click("#disconnect")
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "disconnected")
    finally:
        running.close()
    assert not running.panel_coordinator.is_running


def test_fl_studio_shortcut_switches_both_screens_and_uses_its_own_colors(
    qtbot, tmp_path, monkeypatch, stage_browser,
):
    from application.desktop.ui.color_dialog import ColorDialog
    from application.fl_studio import FlStudioMode
    from panel.host.lighting import LightingSettingsRepository, RgbColor

    color = RgbColor(32, 64, 96)
    mixer_feedback = []
    monkeypatch.setattr(bootstrap, "FlStudioMode", lambda change: FlStudioMode(
        change, lambda _: SimpleNamespace(send_control_change=lambda *_: None, close=lambda: None),
        lambda *_: SimpleNamespace(
            read=lambda: tuple(mixer_feedback),
            close=lambda: None,
        ),
    ))

    def choose(dialog):
        dialog.color = color
        return True

    monkeypatch.setattr(ColorDialog, "run", choose)
    running, transports = build_running(qtbot, tmp_path, monkeypatch)
    try:
        running.panel_coordinator.select_port(EMULATOR_PORT)
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "connected")

        def led_frames():
            return [
                message for data in transports[0].sent for message in StreamDecoder().feed(data).messages
                if isinstance(message, LedUpdate)
            ]

        qtbot.waitUntil(lambda: bool(led_frames()) and led_frames()[-1].colors[16] != (0, 0, 0))
        running.main_window.widget.resize(880, 570)
        running.main_window.show_page("settings")
        settings = stage_browser(running.settings_dialog.widget)
        settings.change("#lighting_slot", "2")
        settings.expect("#lighting_slot", "el.value", "2")
        assert settings.element("#lighting_slot", "Array.from(el.options, o => o.text).includes('FL Studio')") is False

        running.main_window.show_page("configuration")
        page = stage_browser(running.main_window.configuration_view_.widget)
        button = "#fl-studio-mode"
        page.expect(button, "el.textContent", "Перейти в режим FL Studio")
        page.expect(button, "getComputedStyle(el).backgroundColor", "rgb(169, 233, 90)")
        position = page.element(button, "[el.offsetLeft, el.offsetTop]")
        previous_frame = led_frames()[-1]
        page.click(button)
        page.expect(button, "el.textContent", "Вернуться в обычный режим")
        page.expect(button, "getComputedStyle(el).backgroundColor", "rgb(169, 233, 90)")
        page.expect(button, "[el.offsetLeft, el.offsetTop]", position)
        page.expect("#mixer-configuration", "el.hidden", True)
        page.expect("#fl-configuration", "el.hidden", False)
        qtbot.waitUntil(lambda: led_frames()[-1].colors[20] != previous_frame.colors[20])
        assert led_frames()[-1].colors[16:20] == previous_frame.colors[16:20]
        mixer_feedback.extend(((1, 0), (2, 0), (3, 127), (33, 0), (34, 127), (35, 0)))
        page.expect("#fl-mixer output", "el.textContent", "0")
        running.panel_coordinator.press_emulated_button(1)
        page.expect("#fl-loops li:nth-child(2)", "el.getAttribute('aria-current')", "true")
        page.expect("#fl-loops li:nth-child(2)", "getComputedStyle(el).borderTopColor", "rgb(169, 233, 90)")

        running.main_window.show_page("settings")
        settings.expect("#routing", "el.hidden", True)
        settings.expect("#lighting-palette-row", "el.hidden", True)
        settings.expect("#fl-palette", "el.hidden", False)
        settings.expect("#fl_track_active", "el.textContent", "Активна")
        settings.expect(
            "#fl_channel_active", "Array.from(el.parentElement.children, button => button.textContent)",
            ["Активен", "Заглушён", "Ползунок не совпадает"],
        )
        assert settings.evaluate("""Array.from(document.querySelectorAll('#fl-palette .colors'), row => {
            const right = el => el.getBoundingClientRect().right;
            return Math.abs(right(row.lastElementChild) - right(row)) < 1;
        }).every(Boolean)""")
        settings.click("#fl_loop_selected")
        settings.expect("#fl_loop_selected", "el.value", "#204060")
        settings.click("#fl_fader_pickup")
        settings.expect("#fl_fader_pickup", "el.value", "#204060")
        saved = LightingSettingsRepository(running.paths.root / "lighting.json").load()
        assert saved.fl_studio.fl_loop_selected == color
        assert saved.sound_playing != color
        qtbot.waitUntil(lambda: any(
            isinstance(message, LedUpdate) and message.colors[9] == (16, 32, 48)
            and message.colors[16:20] == ((0, 128, 0), (128, 0, 0), (16, 32, 48), (0, 0, 0))
            for data in transports[0].sent for message in StreamDecoder().feed(data).messages
        ))

        running.main_window.show_page("configuration")
        page.click(button)
        page.expect("#mixer-configuration", "el.hidden", False)
        page.expect(button, "el.textContent", "Перейти в режим FL Studio")
        assert not running.fl_studio.enabled
        running.main_window.show_page("settings")
        settings.expect("#lighting-palette-row", "el.hidden", False)
        settings.expect("#lighting_slot", "el.value", "2")
    finally:
        running.close()


def test_pickup_color_changes_the_hint_and_panel_light(qtbot, tmp_path, monkeypatch, stage_browser):
    from application.desktop.ui.color_dialog import ColorDialog
    from panel.host.lighting import LightingSettingsRepository, RgbColor

    color = RgbColor(32, 64, 96)

    def choose(dialog):
        dialog.color = color
        return True

    monkeypatch.setattr(ColorDialog, "run", choose)
    running, transports = build_running(qtbot, tmp_path, monkeypatch)
    try:
        running.panel_coordinator.select_port(EMULATOR_PORT)
        qtbot.waitUntil(lambda: 0 in running.controller.pending_fader_pickups)
        running.main_window.show_page("settings")
        settings = stage_browser(running.settings_dialog.widget)
        settings.click("#fader_pickup")
        settings.expect("#fader_pickup", "el.value", "#204060")
        repository = LightingSettingsRepository(running.paths.root / "lighting.json")
        assert repository.load().fader_pickup == color

        def received_pickup_color():
            return any(
                isinstance(message, LedUpdate) and message.colors[16] == (16, 32, 48)
                for data in transports[0].sent for message in StreamDecoder().feed(data).messages
            )

        qtbot.waitUntil(received_pickup_color)
        running.main_window.show_page("configuration")
        page = stage_browser(running.main_window.configuration_view_.widget)
        page.expect(".pickup-hint", "el.hidden", False)
        page.expect(".pickup-hint", "getComputedStyle(el).color", "rgb(32, 64, 96)")
    finally:
        running.close()


def test_color_save_updates_transport_and_fourth_preset_button_uses_protocol(qtbot, tmp_path, monkeypatch, stage_browser):
    running, transports = build_running(qtbot, tmp_path, monkeypatch)
    try:
        panel = running.configuration_service.stored_configuration.active
        running.configuration_service.replace_active(replace(panel, channels=(replace(panel.channels[0], volume=0.2), *panel.channels[1:])))
        running.configuration_service.save_active_to_preset(4, "Четвёртый")
        running.configuration_service.replace_active(panel)
        running.configuration_service.save_active_to_preset(1, "Первый")
        connect_emulator(qtbot, running, stage_browser)
        dialog = running.settings_dialog
        settings = stage_browser(dialog.widget)
        from application.desktop.ui.color_dialog import ColorDialog
        from panel.host.lighting import RgbColor
        def choose(picker):
            picker.color = RgbColor.parse("#204060")
            return True
        monkeypatch.setattr(ColorDialog, "run", choose)
        settings.click("#perimeter")
        def has_color(brightness, rgb):
            return any(isinstance(message, LedUpdate) and message.brightness_percent == brightness
                       and message.colors[0] == rgb for data in transports[0].sent
                       for message in StreamDecoder().feed(data).messages)
        qtbot.waitUntil(lambda: has_color(50, (16, 32, 48)))
        settings.click("#brightness-lock")
        settings.expect("#brightness", "el.max", "100")
        settings.change("#brightness", 100)
        qtbot.waitUntil(lambda: has_color(100, (32, 64, 96)))
        running.panel_coordinator.press_emulated_button(15)
        qtbot.waitUntil(lambda: running.configuration_service.stored_configuration.active_preset_slot == 4)
        assert running.configuration_service.stored_configuration.active.channels[0].volume == 0.2
        assert running.configuration_service.stored_configuration.presets[0].panel == panel
    finally:
        running.close()



def test_playback_callbacks_update_programmable_button_lighting(qtbot, tmp_path, monkeypatch, stage_browser):
    from pathlib import Path
    from application.configuration.models import SoundButtonConfig
    from test_bootstrap import RecordingSoundPlayback, RecordingSoundPlayerFactory
    monkeypatch.setattr(bootstrap, "SoundPlaybackService", RecordingSoundPlayback)
    monkeypatch.setattr(bootstrap, "QtSoundPlayerFactory", RecordingSoundPlayerFactory)
    running, transports = build_running(qtbot, tmp_path, monkeypatch)
    try:
        panel = running.configuration_service.stored_configuration.active
        running.configuration_service.replace_active(replace(panel, sound_buttons=(SoundButtonConfig("intro.wav", "Заставка"), *panel.sound_buttons[1:])))
        connect_emulator(qtbot, running, stage_browser)
        def last_button_color():
            values = [message for data in transports[0].sent for message in StreamDecoder().feed(data).messages if isinstance(message, LedUpdate)]
            return values[-1].colors[8] if values else None
        running.sound_playback.on_started(0, Path("intro.wav"))
        qtbot.waitUntil(lambda: last_button_color() == (28, 108, 122))
        running.sound_playback.on_finished(0)
        qtbot.waitUntil(lambda: last_button_color() == (11, 42, 48))
        running.sound_playback.on_started(0, Path("intro.wav"))
        qtbot.waitUntil(lambda: last_button_color() == (28, 108, 122))
        running.sound_playback.on_error(0, "failed")
        qtbot.waitUntil(lambda: last_button_color() == (11, 42, 48))
    finally:
        running.close()


def test_voice_effect_card_updates_button_lights_and_configuration(qtbot, tmp_path, monkeypatch, stage_browser):
    from application.configuration.models import SoundButtonConfig, VoiceEffectSettings
    from panel.host.lighting import LightingSettings

    running, transports = build_running(qtbot, tmp_path, monkeypatch)
    try:
        panel = running.configuration_service.stored_configuration.active
        assignments = (
            SoundButtonConfig(display_name="Эхо", voice_effect="echo", pitch_semitones=-5),
            SoundButtonConfig(display_name="Робот", voice_effect="robot"),
            *panel.sound_buttons[2:],
        )
        running.configuration_service.replace_active(replace(panel, sound_buttons=assignments))
        running.settings_dialog.change("connect", EMULATOR_PORT)
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "connected")
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state is not None)
        running.main_window.show_page("configuration")
        browser = stage_browser(running.main_window.configuration_view_.widget)

        def latest_button_colors():
            frames = [
                message for data in transports[0].sent
                for message in StreamDecoder().feed(data).messages
                if isinstance(message, LedUpdate)
            ]
            return frames[-1].colors[8:10] if frames else ()

        settings = LightingSettings()
        ready = settings.voice_effect_ready.to_rgb(settings.brightness)
        active = settings.voice_effect_active.to_rgb(settings.brightness)
        qtbot.waitUntil(lambda: latest_button_colors() == (ready, ready))

        first, second = '.pad[data-index="0"]', '.pad[data-index="1"]'
        browser.expect(f"{first} .playing-label", "el.hidden", True)
        browser.expect(f"{first} .sound-name", "el.getAttribute('aria-pressed')", "false")
        browser.click(f"{first} small")
        qtbot.waitUntil(lambda: latest_button_colors() == (active, ready))
        browser.expect(f"{first} .playing-label", "el.hidden", False)
        browser.expect(f"{first} .sound-name", "el.getAttribute('aria-pressed')", "true")
        assert running.audio_routing_service.voice_effect == VoiceEffectSettings("echo", -5)

        browser.click(f"{second} small")
        qtbot.waitUntil(lambda: latest_button_colors() == (ready, active))
        browser.expect(f"{first} .playing-label", "el.hidden", True)
        browser.expect(f"{second} .playing-label", "el.hidden", False)

        browser.click(f"{second} small")
        qtbot.waitUntil(lambda: latest_button_colors() == (ready, ready))
        browser.expect(f"{second} .playing-label", "el.hidden", True)
        assert running.audio_routing_service.voice_effect is None
    finally:
        running.close()



def test_emulated_fader_waits_for_pickup_and_keeps_physical_position_on_preset_change(qtbot, tmp_path, monkeypatch, stage_browser):
    running, transports = build_running(qtbot, tmp_path, monkeypatch)

    def mute_colors():
        return [
            message.colors[16:20]
            for data in transports[0].sent
            for message in StreamDecoder().feed(data).messages
            if isinstance(message, LedUpdate)
        ]

    yellow = ((128, 108, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0))
    green = ((0, 128, 0), *yellow[1:])
    try:
        running.controller.set_volume(0, 0.7)
        running.configuration_service.save_active_to_preset(1, "Первый")
        running.controller.set_volume(0, 0.2)
        running.configuration_service.save_active_to_preset(4, "Четвёртый")
        running.controller.load_preset(0)
        connect_emulator(qtbot, running, stage_browser)
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state is not None)
        assert running.panel_coordinator.latest_state.sliders[0] == 0
        qtbot.waitUntil(lambda: yellow in mute_colors())
        first_yellow = mute_colors().index(yellow)
        qtbot.wait(400)
        assert all(colors == yellow for colors in mute_colors()[first_yellow:])
        running.panel_coordinator.move_emulated_slider(0, round(0.4 * 1023))
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state.sliders[0] == round(0.4 * 1023))
        assert running.configuration_service.stored_configuration.active.channels[0].volume == 0.7
        running.panel_coordinator.move_emulated_slider(0, round(0.69 * 1023))
        qtbot.waitUntil(lambda: abs(running.configuration_service.stored_configuration.active.channels[0].volume - 0.69) < 0.001)
        qtbot.waitUntil(lambda: mute_colors()[-1] == green)
        before_switch = len(mute_colors())
        running.panel_coordinator.press_emulated_button(15)
        qtbot.waitUntil(lambda: running.configuration_service.stored_configuration.active_preset_slot == 4)
        qtbot.waitUntil(lambda: yellow in mute_colors()[before_switch:])
        assert running.configuration_service.stored_configuration.active.channels[0].volume == 0.2
        assert running.panel_coordinator.latest_state.sliders[0] == round(0.69 * 1023)
        running.panel_coordinator.move_emulated_slider(0, round(0.4 * 1023))
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state.sliders[0] == round(0.4 * 1023))
        assert running.configuration_service.stored_configuration.active.channels[0].volume == 0.2
        running.panel_coordinator.move_emulated_slider(0, round(0.21 * 1023))
        qtbot.waitUntil(lambda: abs(running.configuration_service.stored_configuration.active.channels[0].volume - 0.21) < 0.001)
        qtbot.waitUntil(lambda: mute_colors()[-1] == green)
    finally:
        running.close()
