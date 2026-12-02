from dataclasses import replace
from types import SimpleNamespace

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLabel

import application.bootstrap as bootstrap
from panel.host.protocol import StreamDecoder, LedUpdate
from panel.host.transport import EMULATOR_PORT, EmulatedPanelTransport, PanelPort
from panel.host.worker import PanelCoordinator
from test_bootstrap import (
    RecordingAudioBackend, RecordingAudioCoordinator, RecordingAudioService,
    RecordingDeviceRegistry, RecordingRoutingService,
)


def build_running(qtbot, tmp_path, monkeypatch, *, port_provider=None, before_open=None):
    transports = []
    class RecordingTransport(EmulatedPanelTransport):
        def __init__(self):
            super().__init__()
            self.sent = []
        def write(self, data):
            self.sent.append(data)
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


def test_stage_tracks_audio_and_emulated_pickup(qtbot, tmp_path, monkeypatch, stage_browser):
    from PySide6.QtCore import Qt
    from application.audio.models import ChannelAudioUpdate

    running, _ = build_running(qtbot, tmp_path, monkeypatch)
    try:
        errors = []
        monkeypatch.setattr(running.dialogs, "show_error", lambda title, message: errors.append((title, message)))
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
        connect_emulator(qtbot, running, stage_browser)
        assert "Подхват" not in browser.evaluate("document.body.innerText")
        running.main_window.show_page("simulator")
        sim = stage_browser(running.simulator.widget)
        sim.change(".strip input", 40, "input")
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state.sliders[0] == round(0.4 * 1023))
        browser.expect(".strip input", "el.valueAsNumber", 70)
        sim.change(".strip input", 71, "input")
        browser.expect(".strip output", "el.textContent", "71")
        browser.expect(".strip .mute", "el.getAttribute('aria-pressed')", "true")
        assert not errors
    finally:
        running.close()


def test_gui_emulator_buttons_route_once_and_lighting_follows_mute(qtbot, tmp_path, monkeypatch, stage_browser):
    running, transports = build_running(qtbot, tmp_path, monkeypatch)
    try:
        connect_emulator(qtbot, running, stage_browser)
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state is not None)
        assert running.panel_coordinator.latest_state.sliders == (0, 0, 0, 0)
        assert running.configuration_service.stored_configuration.active.channels[0].volume == 1.0
        running.main_window.show_page("simulator")
        sim = stage_browser(running.simulator.widget)
        assert not running.configuration_service.stored_configuration.active.channels[0].muted
        sim.click(".mute")
        qtbot.waitUntil(lambda: running.configuration_service.stored_configuration.active.channels[0].muted)
        qtbot.waitUntil(lambda: any(data.startswith(b"LEDS ") for data in transports[0].sent))
        def latest_led():
            values = [message for data in transports[0].sent for message in StreamDecoder().feed(data).messages if isinstance(message, LedUpdate)]
            return values[-1] if values else None
        qtbot.waitUntil(lambda: latest_led() is not None and latest_led().colors[16] == (128, 0, 0))
        sim.expect(".mute", "el.getAttribute('aria-pressed')", "true")
        running.main_window.show_page("settings")
        stage_browser(running.settings_dialog.widget).click("#disconnect")
        qtbot.waitUntil(lambda: running.panel_coordinator.status.code == "disconnected")
    finally:
        running.close()
    assert not running.panel_coordinator.is_running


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
        running.main_window.show_page("simulator")
        stage_browser(running.simulator.widget).click(".preset:last-child")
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


def test_voice_effect_switch_updates_button_lights_and_simulator(qtbot, tmp_path, monkeypatch, stage_browser):
    from application.configuration.models import SoundButtonConfig
    from panel.host.lighting import LightingSettings

    running, transports = build_running(qtbot, tmp_path, monkeypatch)
    try:
        panel = running.configuration_service.stored_configuration.active
        assignments = (
            SoundButtonConfig(display_name="Эхо", voice_effect="echo"),
            SoundButtonConfig(display_name="Робот", voice_effect="robot"),
            *panel.sound_buttons[2:],
        )
        running.configuration_service.replace_active(replace(panel, sound_buttons=assignments))
        connect_emulator(qtbot, running, stage_browser)
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state is not None)
        running.main_window.show_page("simulator")
        simulator = stage_browser(running.simulator.widget)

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
        simulator.expect(first, "el.classList.contains('effect-ready') && el.getAttribute('aria-pressed')", "false")
        simulator.click(first)
        qtbot.waitUntil(lambda: latest_button_colors() == (active, ready))
        simulator.expect(first, "el.classList.contains('effect-active') && el.getAttribute('aria-pressed')", "true")
        assert running.audio_routing_service.voice_effect == "echo"

        simulator.click(second)
        qtbot.waitUntil(lambda: latest_button_colors() == (ready, active))
        simulator.expect(first, "el.classList.contains('effect-ready') && !el.classList.contains('effect-active')", True)
        simulator.expect(second, "el.classList.contains('effect-active')", True)

        simulator.click(second)
        qtbot.waitUntil(lambda: latest_button_colors() == (ready, ready))
        simulator.expect(second, "el.classList.contains('effect-ready') && !el.classList.contains('effect-active')", True)
        assert running.audio_routing_service.voice_effect is None
    finally:
        running.close()



def test_emulated_fader_waits_for_pickup_and_keeps_physical_position_on_preset_change(qtbot, tmp_path, monkeypatch, stage_browser):
    running, _ = build_running(qtbot, tmp_path, monkeypatch)
    try:
        running.controller.set_volume(0, 0.7)
        running.configuration_service.save_active_to_preset(1, "Первый")
        running.controller.set_volume(0, 0.2)
        running.configuration_service.save_active_to_preset(4, "Четвёртый")
        running.controller.load_preset(0)
        connect_emulator(qtbot, running, stage_browser)
        running.main_window.show_page("simulator")
        sim = stage_browser(running.simulator.widget)
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state is not None)
        sim.expect(".strip input", "el.valueAsNumber", 0)
        sim.expect(".target", "el.hidden", False)
        sim.change(".strip input", 40, "input")
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state.sliders[0] == round(0.4 * 1023))
        assert running.configuration_service.stored_configuration.active.channels[0].volume == 0.7
        sim.change(".strip input", 69, "input")
        qtbot.waitUntil(lambda: abs(running.configuration_service.stored_configuration.active.channels[0].volume - 0.69) < 0.001)
        sim.expect(".target", "el.hidden", True)
        running.main_window.show_page("simulator")
        stage_browser(running.simulator.widget).click(".preset:last-child")
        qtbot.waitUntil(lambda: running.configuration_service.stored_configuration.active_preset_slot == 4)
        assert running.configuration_service.stored_configuration.active.channels[0].volume == 0.2
        sim.expect(".strip input", "el.valueAsNumber", 69)
        sim.expect(".target", "el.hidden", False)
        sim.change(".strip input", 40, "input")
        qtbot.waitUntil(lambda: running.panel_coordinator.latest_state.sliders[0] == round(0.4 * 1023))
        assert running.configuration_service.stored_configuration.active.channels[0].volume == 0.2
        sim.change(".strip input", 21, "input")
        qtbot.waitUntil(lambda: abs(running.configuration_service.stored_configuration.active.channels[0].volume - 0.21) < 0.001)
    finally:
        running.close()
