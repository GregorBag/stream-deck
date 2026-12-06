"""Координация пользовательского интерфейса и конфигурации приложения."""

from dataclasses import replace
import logging
from pathlib import Path

from application.audio.models import AudioTarget, ChannelAudioUpdate
from application.configuration.models import (
    ButtonAssignmentKind,
    ChannelKind,
    MixerChannelConfig,
    PresetConfig,
    SoundButtonConfig,
    VoiceEffectSettings,
)
from panel.host.event_router import PanelEventRouter
from panel.host.fader_pickup import FaderPickup, FaderPickupStatus
from panel.host.session import PanelSample
from application.desktop.ui.preset_edit_dialog import PresetEditResult


_LOGGER = logging.getLogger(__name__)


class AppController:
    """Выполняет пользовательские операции и синхронизирует представления."""

    def __init__(
        self,
        configuration_service,
        editor,
        sound_library,
        main_window,
        dialogs,
        settings_dialog,
        tray,
        audio_coordinator,
        sound_playback,
        quit_application,
        set_voice_effect,
        on_configuration_change=None,
        restore_panel_connection=None,
        on_voice_effect_change=None,
        fl_studio=None,
        fl_studio_settings=None,
    ):
        self._configuration_service = configuration_service
        self._editor = editor
        self._sound_library = sound_library
        self._main_window = main_window
        self._dialogs = dialogs
        self._settings_dialog = settings_dialog
        self._tray = tray
        self._audio_coordinator = audio_coordinator
        self._sound_playback = sound_playback
        self._quit_application = quit_application
        self._set_voice_effect = set_voice_effect
        self._active_effect: tuple[int, SoundButtonConfig] | None = None
        self._restore_panel_connection = restore_panel_connection
        self._on_configuration_change = on_configuration_change or (lambda stored: None)
        self._on_voice_effect_change = on_voice_effect_change or (lambda: None)
        self._audio_states: dict[int, ChannelAudioUpdate] = {}
        self._audio_revision = 0
        self._faders = tuple(FaderPickup() for _ in range(4))
        self._physical_connected = False
        self._fl_studio = fl_studio
        self._fl_studio_settings = fl_studio_settings
        self._event_router = PanelEventRouter(
            self.set_volume,
            self.toggle_mute,
            self.press_sound,
            self.load_preset,
        )

    def start(self, background: bool, draft_available: bool) -> None:
        if draft_available:
            try:
                if self._dialogs.ask_restore():
                    self._configuration_service.restore_draft()
                else:
                    self._configuration_service.discard_draft()
            except (OSError, ValueError, LookupError) as error:
                self._dialogs.show_error("Восстановление", str(error))

        self._audio_revision = self._audio_coordinator.start(
            self._active_configuration
        )
        if self._fl_studio_settings is not None and self._fl_studio_settings.enabled():
            self._fl_studio.set_enabled(True, allow_disconnected=True)
        self._refresh()
        self._tray.show()
        if not background:
            self._main_window.show()
        if self._restore_panel_connection is not None:
            try:
                self._restore_panel_connection()
            except (OSError, ValueError) as error:
                self._dialogs.show_error("Подключение панели", str(error))

    def show_main_window(self) -> None:
        self._main_window.show_page("configuration")

    def show_settings(self) -> None:
        self._main_window.show_page("settings")

    def set_volume(self, channel_index: int, volume: float) -> None:
        panel = self._editor.set_volume(
            self._active_configuration,
            channel_index,
            volume,
        )
        if self._replace_active(panel, "Конфигурация", refresh=False):
            self._faders[channel_index].arm()
            self._refresh()

    def toggle_mute(self, channel_index: int) -> None:
        current = self._active_configuration
        panel = self._editor.toggle_mute(current, channel_index)
        if panel is not current:
            self._replace_active(panel, "Конфигурация")

    def set_channel(self, channel_index: int, channel_kind: ChannelKind) -> None:
        current = self._active_configuration.channels[channel_index]
        application_path: str | None = None
        display_name: str | None = None
        if channel_kind == "application":
            selected_path = self._dialogs.choose_application_file()
            if selected_path is None:
                self._refresh()
                return
            application_path = str(selected_path)
            display_name = Path(selected_path).stem

        try:
            channel = MixerChannelConfig(
                channel_kind=channel_kind,
                volume=current.volume,
                muted=current.muted,
                application_path=application_path,
                display_name=display_name,
            )
            panel = self._editor.set_channel(
                self._active_configuration,
                channel_index,
                channel,
            )
        except ValueError as error:
            self._dialogs.show_error("Конфигурация", str(error))
            self._refresh()
            return
        if not self._replace_active(
            panel,
            "Конфигурация",
            sync_audio=channel_kind != "application",
            refresh=False,
        ):
            return
        self._audio_states.pop(channel_index, None)
        self._faders[channel_index].arm()
        self._refresh()
        if channel_kind == "application":
            self._audio_revision = self._audio_coordinator.adopt_channel(
                panel,
                channel_index,
            )

    def import_sound(self, button_index: int, kind: ButtonAssignmentKind) -> None:
        if kind == "effect" and 0 <= button_index < len(self._active_configuration.sound_buttons):
            current = self._active_configuration.sound_buttons[button_index]
            selection = self._dialogs.choose_button_assignment(kind, current)
        else:
            selection = self._dialogs.choose_button_assignment(kind)
        if selection is None:
            return

        imported = None
        try:
            if isinstance(selection, SoundButtonConfig):
                sound = selection
            else:
                imported = self._sound_library.import_file(selection)
                sound = SoundButtonConfig(imported.sound_id, imported.display_name)
            panel = self._editor.set_sound(
                self._active_configuration,
                button_index,
                sound,
            )
            self._configuration_service.replace_active(panel)
        except (OSError, ValueError) as error:
            if imported is not None:
                try:
                    imported.path.unlink(missing_ok=True)
                except OSError:
                    _LOGGER.exception("Не удалось удалить звук после ошибки назначения: %s", imported.path)
            title = "Эффект голоса" if isinstance(selection, SoundButtonConfig) else "Импорт звука"
            self._dialogs.show_error(title, str(error))
        self._refresh()

    def clear_sound(self, button_index: int) -> None:
        panel = self._editor.clear_sound(
            self._active_configuration,
            button_index,
        )
        self._replace_active(panel, "Конфигурация")

    def load_preset(self, preset_index: int) -> None:
        presets = self._configuration_service.stored_configuration.presets
        if 0 <= preset_index < len(presets) and presets[preset_index] is None:
            return
        try:
            panel = self._configuration_service.load_preset(preset_index + 1)
        except (OSError, ValueError, LookupError) as error:
            self._dialogs.show_error("Пресет", str(error))
        else:
            if self._active_effect is not None:
                self._select_voice_effect(None)
            self._audio_states.clear()
            self._arm_faders()
            self._audio_revision = self._audio_coordinator.apply_configuration(
                panel
            )
        self._refresh()

    def edit_preset(self, preset_index: int) -> None:
        presets = self._configuration_service.stored_configuration.presets
        if (
            isinstance(preset_index, bool)
            or not isinstance(preset_index, int)
            or not 0 <= preset_index < len(presets)
        ):
            self._dialogs.show_error("Пресет", "Неизвестный слот пресета")
            return
        preset = presets[preset_index]
        if preset is None:
            self._dialogs.show_error("Пресет", "Выбранный слот пресета пуст")
            return
        self._dialogs.edit_preset(
            preset,
            lambda result: self._save_edited_preset(preset_index, result),
        )

    def _save_edited_preset(
        self,
        preset_index: int,
        result: PresetEditResult,
    ) -> bool:
        imported_paths: list[Path] = []
        try:
            panel = result.panel
            for button_index, source in enumerate(result.sound_sources):
                if source is None:
                    continue
                imported = self._sound_library.import_file(source)
                imported_paths.append(imported.path)
                panel = self._editor.set_sound(
                    panel,
                    button_index,
                    SoundButtonConfig(imported.sound_id, imported.display_name),
                )
            self._configuration_service.replace_preset(
                preset_index + 1,
                PresetConfig(result.name, panel),
            )
        except (OSError, ValueError, LookupError, IndexError) as error:
            for path in imported_paths:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    _LOGGER.exception("Не удалось удалить звук после ошибки пресета: %s", path)
            self._dialogs.show_error("Пресет", str(error))
            return False
        self._refresh()
        return True

    def save_active_to_preset(self) -> bool:
        selection = self._dialogs.choose_preset(
            self._configuration_service.stored_configuration
        )
        if selection is None:
            return False

        preset_index, name = selection
        current = self._configuration_service.stored_configuration.presets[
            preset_index
        ]
        if current is not None and not self._dialogs.confirm_overwrite(current.name):
            return False

        try:
            self._configuration_service.save_active_to_preset(
                preset_index + 1,
                name,
            )
        except (OSError, ValueError) as error:
            self._dialogs.show_error("Пресет", str(error))
            self._refresh()
            return False
        self._refresh()
        return True

    def press_sound(self, button_index: int) -> None:
        buttons = self._active_configuration.sound_buttons
        if (
            isinstance(button_index, bool)
            or not isinstance(button_index, int)
            or not 0 <= button_index < len(buttons)
        ):
            _LOGGER.warning("Неизвестная звуковая кнопка")
            return

        sound = buttons[button_index]
        if sound.voice_effect is not None:
            selection = (button_index, sound)
            self._select_voice_effect(None if self._active_effect == selection else selection)
            return
        if sound.sound_id is None:
            return

        path = self._sound_library.resolve(sound.sound_id)
        if path is None:
            _LOGGER.error("Звуковой файл не найден: %s", sound.display_name)
            return

        try:
            self._sound_playback.play(button_index, path)
        except Exception:
            _LOGGER.exception("Ошибка воспроизведения звуковой кнопки")

    @property
    def active_voice_effect_index(self) -> int | None:
        return self._active_effect[0] if self._active_effect is not None else None

    def _select_voice_effect(self, selection: tuple[int, SoundButtonConfig] | None) -> None:
        self._active_effect = selection
        settings = None
        if selection is not None:
            button = selection[1]
            assert button.voice_effect is not None
            settings = VoiceEffectSettings(button.voice_effect, button.pitch_semitones)
        self._set_voice_effect(settings)
        self._main_window.set_active_voice_effect(self.active_voice_effect_index)
        self._on_voice_effect_change()

    def handle_audio_updates(
        self,
        updates: tuple[ChannelAudioUpdate, ...],
    ) -> None:
        channel_count = len(self._active_configuration.channels)
        valid_updates = tuple(
            update
            for update in updates
            if 0 <= update.channel_index < channel_count
            and update.revision == self._audio_revision
            and (
                update.target is None
                or update.target
                == AudioTarget.for_channel(
                    self._active_configuration.channels[update.channel_index]
                )
            )
        )
        for update in valid_updates:
            self._audio_states[update.channel_index] = update

        panel = self._active_configuration
        externally_changed = False
        moved_targets = set()
        for update in valid_updates:
            if not update.externally_changed:
                continue
            if panel.channels[update.channel_index].volume != update.volume:
                moved_targets.add(update.channel_index)
            channel = replace(
                panel.channels[update.channel_index],
                volume=update.volume,
                muted=update.muted,
            )
            panel = self._editor.set_channel(
                panel,
                update.channel_index,
                channel,
            )
            externally_changed = True

        if externally_changed:
            try:
                self._configuration_service.replace_active(panel)
            except (OSError, ValueError) as error:
                self._dialogs.show_error("Аудиосистема", str(error))
            else:
                for index in moved_targets:
                    self._faders[index].arm()
        self._refresh()

    def handle_panel_event(self, event) -> None:
        self._audio_coordinator.end_fader_batch()
        self._event_router.route(event)

    def _arm_faders(self) -> None:
        for fader in self._faders:
            fader.arm()

    @property
    def pending_fader_pickups(self) -> dict[int, FaderPickupStatus]:
        return {
            index: status
            for index, (channel, fader) in enumerate(zip(self._active_configuration.channels, self._faders))
            if channel.channel_kind != "unassigned"
            and (status := fader.pending(channel.volume)) is not None
        }

    def handle_panel_connection_status(self, status) -> None:
        connected = status.code == "connected"
        if connected != self._physical_connected:
            self._physical_connected = connected
            if self._fl_studio is not None:
                self._fl_studio.reset_panel()
            for fader in self._faders:
                fader.reset()
            self._refresh()

    def handle_panel_sample(self, sample: PanelSample) -> None:
        if not self._physical_connected:
            return
        if self._fl_studio is not None:
            self._fl_studio.handle_sample(sample)
            if self._fl_studio.enabled:
                return
        if sample.is_initial:
            for fader in self._faders:
                fader.reset()
        panel = self._active_configuration
        changed = False
        for index, raw_value in enumerate(sample.state.sliders):
            physical_value = raw_value / 1023
            channel = panel.channels[index]
            fader = self._faders[index]
            if channel.channel_kind == "unassigned":
                fader.observe(physical_value)
                continue
            value = fader.update(physical_value, channel.volume)
            if value is not None and value != channel.volume:
                panel = self._editor.set_volume(panel, index, value)
                changed = True
        if changed and not self._replace_active(
            panel, "Конфигурация", refresh=False, coalesce_faders=True,
        ):
            self._arm_faders()
        # Внутри STATE сначала обрабатываются ползунки, затем кнопки.
        # Пресет сохраняет состояние на момент нажатия и заново включает подхват.
        for event in sample.events:
            self.handle_panel_event(event)
        self._refresh()

    def set_fl_studio_enabled(self, enabled: bool) -> None:
        self._fl_studio.set_enabled(enabled)
        self._audio_coordinator.end_fader_batch()
        for fader in self._faders:
            fader.reset()
        self._refresh()
        if self._fl_studio_settings is not None:
            self._fl_studio_settings.set_enabled(enabled)

    def handle_instance_command(self, command: str) -> None:
        if command == "show":
            self.show_main_window()
            return
        if command == "ping":
            return
        raise ValueError("Неизвестная команда экземпляра")

    def request_exit(self) -> None:
        if not self._configuration_service.is_dirty:
            self._finish_exit()
            return

        choice = self._dialogs.ask_exit()
        if choice == "cancel":
            return
        if choice == "save":
            if self.save_active_to_preset():
                self._finish_exit()
            return
        if choice == "discard":
            try:
                self._configuration_service.discard_unsaved_and_exit()
            except (OSError, ValueError) as error:
                self._dialogs.show_error("Конфигурация", str(error))
                self._refresh()
                return
            self._finish_exit()
            return
        raise ValueError("Неизвестный вариант выхода")

    @property
    def _active_configuration(self):
        return self._configuration_service.stored_configuration.active

    def _replace_active(
        self,
        panel,
        error_title: str,
        sync_audio: bool = True,
        refresh: bool = True,
        coalesce_faders: bool = False,
    ) -> bool:
        try:
            self._configuration_service.replace_active(panel)
        except (OSError, ValueError) as error:
            self._dialogs.show_error(error_title, str(error))
            replaced = False
        else:
            replaced = True
            if sync_audio:
                self._audio_revision = (
                    self._audio_coordinator.apply_configuration(
                        panel, coalesce_faders=coalesce_faders,
                    )
                )
        if refresh or not replaced:
            self._refresh()
        return replaced

    def _refresh(self) -> None:
        stored = self._configuration_service.stored_configuration
        if self._active_effect is not None:
            index, assignment = self._active_effect
            if stored.active.sound_buttons[index] != assignment:
                self._select_voice_effect(None)
        audio_states = tuple(
            self._audio_states[index]
            for index in sorted(self._audio_states)
        )
        self._main_window.render(stored, audio_states, self.pending_fader_pickups)
        self._on_configuration_change(stored)

    def _finish_exit(self) -> None:
        self._tray.hide()
        self._quit_application()
