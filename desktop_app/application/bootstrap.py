"""Сборка и запуск настольного приложения."""

import argparse
from dataclasses import dataclass, field, replace
import logging
from pathlib import Path
from collections.abc import Callable, Sequence
import sys

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QApplication

from application.controllers.app_controller import AppController
from application.desktop.app_paths import resolve_configuration_paths
from application.desktop.autostart import (
    WindowsAutostart,
    build_background_command,
)
from application.logging_setup import configure_logging
from application.fl_studio import FlStudioMode
from application.desktop.fl_studio_settings import FlStudioSettings
from application.controllers.settings_controller import SettingsController
from application.desktop.single_instance import SingleInstanceController
from application.audio.service import AudioService, UnavailableAudioBackend
from application.audio.device_registry import QtAudioDeviceRegistry
from application.audio.routing_models import AudioRoutingStatus
from application.audio.routing_service import AudioRoutingService
from application.audio.routing_settings import (
    AudioRoutingSettings,
    AudioRoutingSettingsRepository,
)
from application.audio.windows_backend import WindowsAudioBackend
from application.audio.worker import AudioCoordinator
from application.configuration.defaults import (
    create_default_stored_configuration,
)
from application.configuration.editor import PanelConfigurationEditor
from application.configuration.repository import (
    ConfigurationPaths,
    ConfigurationRepository,
)
from application.configuration.service import ConfigurationService
from application.configuration.workspace import ConfigurationWorkspace
from application.sounds.library import SoundLibrary
from application.sounds.playback import SoundPlaybackService
from application.sounds.qt_player import QtSoundPlayerFactory
from application.desktop.ui.dialog_service import DialogService
from application.desktop.ui.main_window import MainWindow, MainWindowCallbacks
from application.desktop.ui.settings_dialog import SettingsDialog
from panel.host.lighting import LightingSettings, LightingSettingsRepository
from panel.host.lighting_frame import build_lighting_frame
from panel.host.protocol import LedUpdate
from panel.host.worker import PanelCoordinator
from application.desktop.ui.tray_controller import TrayCallbacks, TrayController


_APPLICATION_NAME = "DJ Poltorashka"
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class StartupOptions:
    background: bool


@dataclass
class RunningApplication:
    application: QApplication
    paths: ConfigurationPaths
    repository: ConfigurationRepository
    configuration_service: ConfigurationService
    sound_library: SoundLibrary
    main_window: MainWindow
    dialogs: DialogService
    settings_dialog: SettingsDialog
    tray: TrayController
    audio_coordinator: AudioCoordinator
    sound_playback: SoundPlaybackService
    audio_routing_service: AudioRoutingService
    audio_device_registry: QtAudioDeviceRegistry
    panel_coordinator: PanelCoordinator
    fl_studio: FlStudioMode
    controller: AppController
    single_instance: SingleInstanceController
    draft_available: bool
    startup_errors: tuple[tuple[str, str], ...]
    _closed: bool = field(default=False, init=False, repr=False)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.panel_coordinator.close()
        self.fl_studio.close()
        self.sound_playback.close()
        self.audio_routing_service.close()
        self.audio_coordinator.close()
        self.tray.hide()
        self.main_window.hide()
        self.single_instance.close()


def parse_arguments(arguments: Sequence[str]) -> StartupOptions:
    parser = argparse.ArgumentParser(prog="dj-poltorashka")
    parser.add_argument("--background", action="store_true")
    namespace = parser.parse_args(arguments)
    return StartupOptions(background=namespace.background)


def build_application(data_root: Path | None = None) -> RunningApplication:
    _set_qt_identity()
    application = _ensure_application()
    paths = resolve_configuration_paths(data_root)
    configure_logging(paths.logs_dir)

    repository = ConfigurationRepository(paths)
    default = create_default_stored_configuration()
    startup_errors: list[tuple[str, str]] = []
    routing_repository = AudioRoutingSettingsRepository(paths.settings_file)
    lighting_repository = LightingSettingsRepository(paths.root / "lighting.json")
    try:
        lighting_settings = lighting_repository.load()
    except (OSError, ValueError) as error:
        lighting_settings = LightingSettings()
        startup_errors.append(("Подсветка панели", str(error)))
    try:
        routing_settings = routing_repository.load()
    except (OSError, ValueError) as error:
        routing_settings = AudioRoutingSettings()
        startup_errors.append(("Виртуальный микрофон", str(error)))
    try:
        stored = repository.load(default)
    except (OSError, ValueError) as error:
        stored = default
        startup_errors.append(("Конфигурация", str(error)))

    draft_available = False
    try:
        draft_available = repository.load_draft() is not None
    except (OSError, ValueError) as error:
        startup_errors.append(("Черновик", str(error)))

    sound_library = SoundLibrary(paths.sounds_dir)
    configuration_service = ConfigurationService(
        ConfigurationWorkspace(stored),
        repository,
        sound_library,
    )
    try:
        audio_backend = WindowsAudioBackend()
    except Exception as error:
        message = str(error).strip() or type(error).__name__
        startup_errors.append(("Аудиосистема", message))
        audio_backend = UnavailableAudioBackend(message)
    audio_service = AudioService(audio_backend)
    controller_reference: list[AppController] = []

    def controller() -> AppController:
        if not controller_reference:
            raise RuntimeError("Контроллер приложения ещё не создан")
        return controller_reference[0]

    def toggle_fl_studio_mode() -> None:
        try:
            controller().set_fl_studio_enabled(not fl_studio.enabled)
        except OSError as error:
            dialogs.show_error("FL Studio", str(error))

    main_window = MainWindow(
        MainWindowCallbacks(
            channel_kind_changed=lambda index, kind: controller().set_channel(
                index,
                kind,
            ),
            application_requested=lambda index: controller().set_channel(
                index,
                "application",
            ),
            volume_changed=lambda index, volume: controller().set_volume(
                index,
                volume,
            ),
            mute_toggled=lambda index: controller().toggle_mute(index),
            sound_import_requested=lambda index, kind: controller().import_sound(index, kind),
            sound_requested=lambda index: controller().press_sound(index),
            sound_clear_requested=lambda index: controller().clear_sound(index),
            save_preset_requested=lambda: controller().save_active_to_preset(),
            load_preset_requested=lambda index: controller().load_preset(index),
            edit_preset_requested=lambda index: controller().edit_preset(index),
            fl_studio_toggle_requested=toggle_fl_studio_mode,
            fl_studio_control_changed=lambda control, index, value: fl_studio.set_control(control, index, value),
        )
    )
    panel_status_consumers = []

    def receive_panel_events(events) -> None:
        for event in events:
            controller().handle_panel_event(event)

    def report_panel_status(status) -> None:
        if controller_reference:
            controller().handle_panel_connection_status(status)
        for consumer in tuple(panel_status_consumers):
            consumer(status)

    def receive_panel_sample(sample) -> None:
        controller().handle_panel_sample(sample)

    panel_coordinator = PanelCoordinator(receive_panel_events, report_panel_status, on_sample=receive_panel_sample)
    settings_controller_reference: list[SettingsController] = []
    playing_buttons: set[int] = set()
    fl_lighting_state = None
    last_lighting_frame = None

    def fl_channel_lighting() -> tuple[tuple[bool | None, ...], frozenset[int]]:
        muted = fl_studio.muted
        if not fl_studio.midi_ready:
            return (None,) * len(muted), frozenset()
        return muted, frozenset(index for index, pickup in enumerate(fl_studio.pickups) if pickup is not None)

    def refresh_fl_studio() -> None:
        nonlocal fl_lighting_state
        main_window.set_fl_studio_mode(fl_studio)
        settings_dialog.set_fl_studio_mode(fl_studio.enabled)
        if fl_studio.midi_ready and not fl_feedback_timer.isActive():
            fl_feedback_timer.start()
            if None in fl_studio.volumes or None in fl_studio.muted:
                fl_initial_feedback_timer.start()
        elif not fl_studio.midi_ready:
            fl_feedback_timer.stop()
            fl_initial_feedback_timer.stop()
        lighting_state = (
            fl_studio.enabled, fl_studio.selected_loop, fl_channel_lighting(),
            fl_studio.midi_ready, fl_studio.sync_error,
        )
        if lighting_state != fl_lighting_state:
            fl_lighting_state = lighting_state
            refresh_panel_lighting()

    fl_studio = FlStudioMode(refresh_fl_studio)
    fl_initial_feedback_timer = QTimer(main_window.widget)
    fl_initial_feedback_timer.setInterval(10)

    def receive_initial_fl_feedback() -> None:
        fl_studio.receive_feedback()
        if None not in fl_studio.volumes and None not in fl_studio.muted:
            fl_initial_feedback_timer.stop()

    def poll_fl_feedback() -> None:
        fl_initial_feedback_timer.stop()
        fl_studio.poll_feedback()

    fl_initial_feedback_timer.timeout.connect(receive_initial_fl_feedback)
    fl_feedback_timer = QTimer(main_window.widget)
    fl_feedback_timer.setInterval(100)
    fl_feedback_timer.timeout.connect(poll_fl_feedback)

    def refresh_panel_lighting(stored=None) -> None:
        nonlocal last_lighting_frame
        if not settings_controller_reference:
            return
        waiting_faders = frozenset(controller().pending_fader_pickups) if controller_reference else frozenset()
        current = settings_controller_reference[0].lighting_settings()
        stored = stored or configuration_service.stored_configuration
        fl_muted_channels, fl_waiting_faders = fl_channel_lighting()
        if fl_studio.enabled:
            waiting_faders = fl_waiting_faders
            pickup_color = current.fl_studio.fl_fader_pickup
        else:
            pickup_color = current.palette_for(stored.active_preset_slot).fader_pickup
        main_window.set_pickup_color(pickup_color)
        brightness = round(current.brightness * 100)
        pending_mute_colors = ((0, 0, 0),) * len(fl_muted_channels)
        if last_lighting_frame is not None and fl_studio.midi_ready and not fl_studio.sync_error:
            pending_mute_colors = last_lighting_frame.buttons[8:12]
        frame = build_lighting_frame(
            stored,
            replace(current, brightness=brightness / 100),
            connected=True,
            playing_buttons=frozenset(playing_buttons),
            active_voice_effect_index=controller().active_voice_effect_index if controller_reference else None,
            waiting_faders=waiting_faders,
            fl_studio_enabled=fl_studio.enabled,
            selected_loop=fl_studio.selected_loop,
            fl_muted_channels=fl_muted_channels,
            fl_pending_mute_colors=pending_mute_colors,
        )
        last_lighting_frame = frame
        panel_coordinator.set_lighting(LedUpdate(brightness, frame.perimeter + frame.buttons))

    routing_status_consumers: list[Callable[[AudioRoutingStatus], None]] = []

    def report_routing_status(status: AudioRoutingStatus) -> None:
        if status.code == "pipeline_error":
            _LOGGER.error("Ошибка виртуального микрофона: %s", status.message)
        elif status.code != "active":
            _LOGGER.warning("Виртуальный микрофон: %s", status.message)
        for consumer in tuple(routing_status_consumers):
            consumer(status)

    audio_device_registry = QtAudioDeviceRegistry()
    audio_routing_service = AudioRoutingService(
        audio_device_registry,
        routing_settings,
        report_routing_status,
    )

    def report_sound_error(button_index: int, message: str) -> None:
        _LOGGER.error(
            "Ошибка звуковой кнопки %s: %s",
            button_index + 1,
            message,
        )
        playing_buttons.discard(button_index)
        main_window.set_playing_sounds(playing_buttons)
        refresh_panel_lighting()

    def report_sound_started(index: int, _path: Path) -> None:
        playing_buttons.add(index)
        main_window.set_playing_sounds(playing_buttons)
        refresh_panel_lighting()

    def report_sound_finished(index: int) -> None:
        playing_buttons.discard(index)
        main_window.set_playing_sounds(playing_buttons)
        refresh_panel_lighting()

    def current_mix_gains() -> tuple[float, float]:
        current = settings_controller_reference[0].routing_settings()
        return current.microphone_gain, current.sound_gain

    sound_player_factory = QtSoundPlayerFactory(
        monitor_device_provider=audio_routing_service.monitor_device,
        cable_device_provider=audio_routing_service.cable_device,
        mix_gains_provider=current_mix_gains,
        on_routing_error=audio_routing_service.report_pipeline_error,
        on_routing_active=audio_routing_service.report_pipeline_active,
    )
    sound_playback = SoundPlaybackService(
        sound_player_factory,
        report_sound_started,
        report_sound_finished,
        report_sound_error,
    )
    dialogs = DialogService(main_window.widget)

    def report_audio_error(message: str) -> None:
        _LOGGER.error("Ошибка аудиосистемы: %s", message)
        dialogs.show_error("Аудиосистема", message)

    audio_coordinator = AudioCoordinator(
        audio_service,
        lambda updates: controller().handle_audio_updates(updates),
        report_audio_error,
    )
    autostart = WindowsAutostart(
        build_background_command(
            Path(sys.executable),
            packaged=bool(getattr(sys, "frozen", False)),
        )
    )
    def apply_routing_settings(settings: AudioRoutingSettings) -> None:
        audio_routing_service.apply(settings)
        sound_player_factory.update_output_devices()
        sound_player_factory.update_mix_gains()

    settings_controller = SettingsController(
        autostart,
        routing_repository,
        audio_device_registry,
        apply_routing_settings,
        routing_settings,
        lighting_repository=lighting_repository,
        initial_lighting_settings=lighting_settings,
        panel_coordinator=panel_coordinator,
        panel_settings_path=paths.root / "panel.ini",
        on_lighting_change=lambda settings: refresh_panel_lighting(),
    )
    settings_controller_reference.append(settings_controller)

    fl_studio_settings = FlStudioSettings(paths.root / "fl_studio.ini")
    settings_dialog = SettingsDialog(
        settings_controller,
        dialogs.show_error,
        main_window.widget,
        preset_names=lambda: tuple(
            preset.name if preset is not None else None
            for preset in configuration_service.stored_configuration.presets
        ),
        fl_studio_settings=fl_studio_settings,
    )
    panel_status_consumers.extend((
        settings_controller.handle_panel_connection_status,
        main_window.set_panel_connection_status,
        settings_dialog.set_panel_connection_status,
    ))
    panel_coordinator.on_ports_changed = settings_dialog.refresh_panel_ports
    panel_coordinator.on_calibration_reply = settings_dialog.handle_calibration_reply
    main_window.add_settings_page(
        settings_dialog.widget,
        settings_dialog.refresh,
    )
    tray = TrayController(
        TrayCallbacks(
            open_main=lambda: controller().show_main_window(),
            open_settings=lambda: controller().show_settings(),
            exit_application=lambda: controller().request_exit(),
        )
    )
    routing_status_consumers.extend(
        (
            settings_dialog.set_virtual_microphone_status,
            tray.set_virtual_microphone_status,
        )
    )
    audio_routing_service.start()
    app_controller = AppController(
        configuration_service=configuration_service,
        editor=PanelConfigurationEditor(),
        sound_library=sound_library,
        main_window=main_window,
        dialogs=dialogs,
        settings_dialog=settings_dialog,
        tray=tray,
        audio_coordinator=audio_coordinator,
        sound_playback=sound_playback,
        quit_application=application.quit,
        set_voice_effect=lambda effect: audio_routing_service.set_voice_effect(effect),
        on_configuration_change=refresh_panel_lighting,
        restore_panel_connection=settings_controller.restore_panel_connection,
        on_voice_effect_change=refresh_panel_lighting,
        fl_studio=fl_studio,
        fl_studio_settings=fl_studio_settings,
    )
    controller_reference.append(app_controller)
    refresh_panel_lighting()

    return RunningApplication(
        application=application,
        paths=paths,
        repository=repository,
        configuration_service=configuration_service,
        sound_library=sound_library,
        main_window=main_window,
        dialogs=dialogs,
        settings_dialog=settings_dialog,
        tray=tray,
        audio_coordinator=audio_coordinator,
        sound_playback=sound_playback,
        audio_routing_service=audio_routing_service,
        audio_device_registry=audio_device_registry,
        panel_coordinator=panel_coordinator,
        fl_studio=fl_studio,
        controller=app_controller,
        single_instance=SingleInstanceController(),
        draft_available=draft_available,
        startup_errors=tuple(startup_errors),
    )


def main(arguments: Sequence[str] | None = None) -> int:
    options = parse_arguments(sys.argv[1:] if arguments is None else arguments)
    _set_qt_identity()
    _ensure_application()
    try:
        running = build_application()
    except Exception as error:
        DialogService().show_error("Ошибка запуска", str(error))
        return 1

    command = "ping" if options.background else "show"
    if running.single_instance.notify_existing(command):
        running.close()
        return 0
    if not running.tray.is_available():
        running.dialogs.show_error("Системный трей", "Системный трей недоступен")
        running.close()
        return 1

    try:
        running.single_instance.listen(
            running.controller.handle_instance_command
        )
    except Exception as error:
        if running.single_instance.notify_existing(command):
            running.close()
            return 0
        running.dialogs.show_error("Ошибка запуска", str(error))
        running.close()
        return 1

    try:
        for title, message in running.startup_errors:
            running.dialogs.show_error(title, message)
        running.controller.start(
            background=options.background,
            draft_available=running.draft_available,
        )
        return running.application.exec()
    except Exception as error:
        running.dialogs.show_error("Ошибка запуска", str(error))
        return 1
    finally:
        running.close()


def _set_qt_identity() -> None:
    QCoreApplication.setOrganizationName(_APPLICATION_NAME)
    QCoreApplication.setApplicationName(_APPLICATION_NAME)


def _ensure_application() -> QApplication:
    application = QApplication.instance()
    if application is None:
        application = QApplication([])
    return application
