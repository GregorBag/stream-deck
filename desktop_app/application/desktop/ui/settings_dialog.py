"""Единая форма системных настроек."""

from collections import Counter
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QTimer, Slot
from PySide6.QtWidgets import QFileDialog
from application.configuration.models import PRESET_COUNT
from application.desktop.ui.color_dialog import ColorDialog
from application.fl_studio import fl_studio_script_path, install_fl_studio_script

from application.desktop.web_page import WebPanel
from panel.host.lighting import COLOR_LABELS, FL_STUDIO_COLOR_LABELS, LightingPalette, SlotLighting
from panel.host.protocol import CalibrationCommand, CalibrationReply
from panel.host.transport import EMULATOR_PORT


_CALIBRATION_CONFIRMATIONS = {
    CalibrationReply.SAVED: "Калибровка сохранена на панели.",
    CalibrationReply.CANCELLED: "Калибровка отменена.",
}


def device_options(devices, selected):
    counts = Counter(device.description.casefold() for device in devices)
    options = [{"value": "", "text": "Системное устройство"}]
    for device in devices:
        text = device.description
        if counts[text.casefold()] > 1:
            text = f"{text} — {device.device_id}"
        options.append({"value": device.device_id, "text": text})
    if selected and not any(option["value"] == selected for option in options):
        options.append({"value": selected, "text": f"Недоступно — {selected}"})
    return options


class SettingsDialog(WebPanel):
    def __init__(
        self, controller, show_error, parent=None, *, preset_names=None, fl_studio_settings=None,
    ):
        super().__init__("settings.html", "settings_page", dict(
            autostart=False, routing=None, lighting=None, ports=[], port="",
            has_panel=hasattr(controller, "panel_ports"), disconnect=False,
            fl_studio_enabled=False,
            fl_script=None,
            connection="Панель не подключена", microphone="Состояние ещё не определено",
            calibration_available=False, calibration_step="START", calibration_busy=False,
            calibration_message="Подключите панель для калибровки.",
            revision=0,
        ), parent)
        self._controller = controller
        self._show_error = show_error
        self._fl_studio_settings = fl_studio_settings
        self._preset_names = preset_names or (lambda: (None,) * PRESET_COUNT)
        self._lighting_slot: int | None = None
        self._brightness_unlocked = False
        self._selected_panel_port = ""
        self._calibration_pending: CalibrationCommand | None = None
        self._calibration_timer = QTimer(self)
        self._calibration_timer.setSingleShot(True)
        self._calibration_timer.timeout.connect(self._calibration_timeout)
        self.widget.installEventFilter(self)

    def open(self):
        self.refresh()
        self.widget.show()

    def refresh(self):
        changes = dict(revision=self.state["revision"] + 1)
        if self._fl_studio_settings is not None:
            changes["fl_script"] = self._fl_script_state()
        fl_studio_enabled = self.state["fl_studio_enabled"]
        if not fl_studio_enabled:
            try:
                changes["autostart"] = self._controller.autostart_enabled()
            except OSError as error:
                self._show_error("Автозапуск", str(error))
                changes["autostart"] = False
        if not fl_studio_enabled and hasattr(self._controller, "routing_settings"):
            settings = self._controller.routing_settings()
            monitors = device_options(self._controller.monitor_devices(), None)
            monitor_device = settings.monitor_device_id or ""
            if not any(option["value"] == monitor_device for option in monitors):
                monitor_device = ""
            changes["routing"] = dict(
                input_device=settings.input_device_id or "", monitor_device=monitor_device,
                inputs=device_options(self._controller.input_devices(), settings.input_device_id),
                monitors=monitors,
                microphone_gain=round(settings.microphone_gain * 100), sound_gain=round(settings.sound_gain * 100),
            )
        if hasattr(self._controller, "lighting_settings"):
            if self._controller.lighting_settings().brightness > 0.5:
                self._brightness_unlocked = True
            changes["lighting"] = self._lighting_state()
        self.update(**changes)
        if self.state["has_panel"]:
            self.set_panel_connection_status(self._controller.panel_status())
            self.refresh_panel_ports(preserve_selection=False)
            self._controller.refresh_panel_ports()

    def refresh_panel_ports(self, *, preserve_selection=True):
        value = self.state["port"] if preserve_selection else self._controller.selected_panel_port() or ""
        options = [dict(value="", text="Не выбран")]
        for port in self._controller.panel_ports():
            text = port.description if port.name.startswith("emulator://") else f"{port.name} — {port.description}"
            options.append(dict(value=port.name, text=text))
        if value and not any(option["value"] == value for option in options):
            options.append(dict(value=value, text=f"Недоступен — {value}"))
        self.update(ports=options, port=value)

    def set_fl_studio_mode(self, enabled: bool) -> None:
        changes = dict(fl_studio_enabled=enabled)
        if enabled != self.state["fl_studio_enabled"] and hasattr(self._controller, "lighting_settings"):
            changes.update(lighting=self._lighting_state(enabled), revision=self.state["revision"] + 1)
        self.update(**changes)

    def set_panel_connection_status(self, status):
        selected = self._controller.selected_panel_port() or ""
        if selected != self._selected_panel_port:
            preserve_selection = self.state["port"] != self._selected_panel_port
            self._selected_panel_port = selected
            if not preserve_selection:
                self.refresh_panel_ports(preserve_selection=False)
        available = (
            status.code == "connected" and status.port_name != EMULATOR_PORT
            and hasattr(self._controller, "calibrate_faders")
        )
        if available != self.state["calibration_available"]:
            self._calibration_timer.stop()
            self._calibration_pending = None
            self.update(calibration_available=available, calibration_step="START", calibration_busy=False,
                        calibration_message="")
        if not available:
            message = "Подключите панель для калибровки."
            if status.port_name == EMULATOR_PORT:
                message = "Калибровка доступна на физической панели."
            elif status.code == "reconnecting":
                message = ""
            self.update(calibration_message=message)
        connection = "Повторное подключение…" if status.code == "reconnecting" else status.message
        self.update(connection=connection, disconnect=status.port_name is not None)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Hide and watched is getattr(self, "widget", None):
            if self.state["calibration_message"] in _CALIBRATION_CONFIRMATIONS.values():
                self.update(calibration_message="")
            self._cancel_hidden_calibration()
        return super().eventFilter(watched, event)

    def _cancel_hidden_calibration(self):
        if self._calibration_pending not in (CalibrationCommand.HIGH, CalibrationCommand.CANCEL) and (
            self._calibration_pending is not None or self.state["calibration_step"] != "START"
        ):
            self._send_calibration(CalibrationCommand.CANCEL)

    def _send_calibration(self, command: CalibrationCommand):
        self._calibration_pending = command
        self.update(calibration_busy=True, calibration_message="Сохраняем на панели…" if command == CalibrationCommand.HIGH else "")
        self._calibration_timer.start(2000)
        self._controller.calibrate_faders(command)

    def _calibration_timeout(self):
        command = self._calibration_pending
        if command in (CalibrationCommand.START, CalibrationCommand.LOW, CalibrationCommand.HIGH):
            self._controller.calibrate_faders(CalibrationCommand.CANCEL)
        self._calibration_pending = None
        message = "Панель не ответила. Проверьте подключение и повторите калибровку."
        if command == CalibrationCommand.START:
            message = "Панель не ответила. Для калибровки нужна прошивка с её поддержкой."
        elif command == CalibrationCommand.HIGH:
            message = "Панель не подтвердила сохранение. Проверьте подключение."
        self.update(calibration_step="START", calibration_busy=False, calibration_message=message)

    def handle_calibration_reply(self, reply: CalibrationReply):
        pending = self._calibration_pending
        expected = {
            CalibrationCommand.START: (CalibrationReply.READY,),
            CalibrationCommand.LOW: (CalibrationReply.LOW_OK, CalibrationReply.UNSTABLE, CalibrationReply.BAD_STATE),
            CalibrationCommand.HIGH: (CalibrationReply.SAVED, CalibrationReply.UNSTABLE, CalibrationReply.RANGE_ERROR,
                                      CalibrationReply.STORAGE_ERROR, CalibrationReply.BAD_STATE),
            CalibrationCommand.CANCEL: (CalibrationReply.CANCELLED,),
        }
        if reply not in expected.get(pending, ()):
            return
        self._calibration_timer.stop()
        self._calibration_pending = None
        step, message = {
            CalibrationReply.READY: ("LOW", ""),
            CalibrationReply.LOW_OK: ("HIGH", ""),
            CalibrationReply.SAVED: ("START", _CALIBRATION_CONFIRMATIONS[CalibrationReply.SAVED]),
            CalibrationReply.CANCELLED: ("START", _CALIBRATION_CONFIRMATIONS[CalibrationReply.CANCELLED]),
            CalibrationReply.UNSTABLE: (self.state["calibration_step"], "Удерживайте все ползунки у упора и повторите замер."),
            CalibrationReply.RANGE_ERROR: ("LOW", "Ход одного или нескольких ползунков слишком мал. Повторите оба замера."),
            CalibrationReply.STORAGE_ERROR: ("HIGH", "Панель не смогла сохранить калибровку. Повторите или отмените."),
            CalibrationReply.BAD_STATE: ("START", "Калибровка прервана. Начните заново."),
        }[reply]
        if reply == CalibrationReply.BAD_STATE:
            self._controller.calibrate_faders(CalibrationCommand.CANCEL)
        if reply in _CALIBRATION_CONFIRMATIONS and not self.widget.isVisible():
            message = ""
        self.update(calibration_step=step, calibration_busy=False, calibration_message=message)
        if not self.widget.isVisible():
            self._cancel_hidden_calibration()

    def set_virtual_microphone_status(self, state):
        message = state.message
        prefix = "Виртуальный микрофон"
        if message.casefold().startswith(prefix.casefold()):
            message = message[len(prefix):].lstrip(" :—–-")
        self.update(microphone="" if state.code == "active" else message)

    @Slot(str, str)
    def change(self, action, value):
        QTimer.singleShot(0, self, lambda: self._change(action, value))

    def _change(self, action, value):
        controller = self._controller
        if action == "port":
            self.update(port=value)
        elif action == "refresh":
            controller.refresh_panel_ports()
        elif action in ("fl_script_directory", "fl_script_install") and self._fl_studio_settings is not None:
            self._change_fl_script(action)
        elif action == "calibration" and self.state["calibration_available"] and not self.state["calibration_busy"]:
            step = self.state["calibration_step"]
            if value == step or (value == "CANCEL" and step != "START"):
                self._send_calibration(CalibrationCommand(value))
        elif action in ("connect", "disconnect"):
            try:
                controller.select_panel_port(value or None)
            except (OSError, ValueError) as error:
                self._show_error("Подключение панели", str(error))
        elif action == "autostart":
            try:
                enabled = controller.set_autostart_enabled(value == "true")
            except OSError as error:
                self._show_error("Автозапуск", str(error))
                try:
                    enabled = controller.autostart_enabled()
                except OSError:
                    enabled = self.state["autostart"]
            self.update(autostart=enabled)
            self.state_changed.emit()
        elif action == "lighting_slot":
            if not self.state["fl_studio_enabled"] and value in ("", *(str(slot) for slot in range(1, PRESET_COUNT + 1))):
                self._lighting_slot = int(value) if value else None
                self._refresh_lighting()
        elif action == "lighting_use_common" and not self.state["fl_studio_enabled"] and self._lighting_slot is not None:
            current = controller.lighting_settings()
            slot = self._lighting_slot
            custom = current.slots[slot - 1]
            use_common = value == "true"
            if custom is not None:
                self._save_lighting(current.with_slot(slot, replace(custom, use_common=use_common)))
            elif not use_common:
                self._save_lighting(current.with_slot(slot, SlotLighting(LightingPalette(**current.colors()))))
        elif action in ("brightness", "brightness_lock"):
            current = controller.lighting_settings()
            unlocked = self._brightness_unlocked
            try:
                if action == "brightness_lock":
                    unlocked = not unlocked
                    brightness = current.brightness if unlocked else min(0.5, current.brightness)
                else:
                    percent = int(value)
                    maximum = 100 if unlocked else 50
                    if not 0 <= percent <= maximum:
                        raise ValueError(f"Яркость должна быть от 0 до {maximum}%")
                    brightness = percent / 100
                if brightness != current.brightness:
                    controller.set_lighting_settings(replace(current, brightness=brightness))
                self._brightness_unlocked = unlocked
            except (OSError, ValueError) as error:
                self._show_error("Подсветка панели", str(error))
            self._refresh_lighting()
        elif action in ("input_device", "monitor_device", "microphone_gain", "sound_gain"):
            routing = dict(self.state["routing"])
            try:
                if action.endswith("_gain"):
                    percent = int(value)
                    if not 0 <= percent <= 100:
                        raise ValueError("Громкость должна быть от 0 до 100%")
                    getattr(controller, f"set_{action}")(percent / 100)
                    routing[action] = percent
                else:
                    getattr(controller, f"set_{action}")(value or None)
                    routing[action] = value
                self.update(routing=routing)
            except (OSError, ValueError) as error:
                self._show_error("Виртуальный микрофон", str(error))
                self.state_changed.emit()

    def _fl_script_state(self):
        directory = self._fl_studio_settings.user_data()
        script = fl_studio_script_path(directory)
        if script.exists():
            return dict(can_install=False, message="Скрипт установлен.")
        if not (directory / "Settings").is_dir():
            return dict(can_install=False, message="Выберите каталог данных FL Studio.")
        return dict(can_install=True, message="Скрипт не установлен.")

    def _change_fl_script(self, action):
        settings = self._fl_studio_settings
        try:
            if action == "fl_script_directory":
                directory = QFileDialog.getExistingDirectory(self.widget, "Каталог данных FL Studio", str(settings.user_data()))
                if directory:
                    settings.set_user_data(Path(directory))
            elif self._fl_script_state()["can_install"]:
                install_fl_studio_script(settings.user_data(), replace_existing=False)
                self.update(fl_script={**self._fl_script_state(),
                                       "message": "Скрипт установлен. Перезапустите FL Studio."})
                return
        except OSError as error:
            self._show_error("FL Studio", str(error))
        self.update(fl_script=self._fl_script_state())

    def _lighting_state(self, fl_studio_enabled: bool | None = None):
        if fl_studio_enabled is None:
            fl_studio_enabled = self.state["fl_studio_enabled"]
        lighting = self._controller.lighting_settings()
        slot = self._lighting_slot
        palette = lighting.fl_studio if fl_studio_enabled else lighting.palette_for(slot)
        options = [dict(value="", text="Общая")]
        for index, name in enumerate(self._preset_names(), 1):
            options.append(dict(value=str(index), text=f"Пресет {index} · {name or 'Пусто'}"))
        return dict(
            brightness=round(lighting.brightness * 100), unlocked=self._brightness_unlocked,
            options=options, slot=str(slot) if slot is not None else "",
            use_common=not fl_studio_enabled and slot is not None and palette is lighting,
            colors={name: color.to_hex() for name, color in palette.colors().items()},
        )

    def _refresh_lighting(self):
        self.update(lighting=self._lighting_state(), revision=self.state["revision"] + 1)

    @Slot(str)
    def choose_color(self, name):
        if name in COLOR_LABELS or name in FL_STUDIO_COLOR_LABELS:
            QTimer.singleShot(0, self, lambda: self._choose_color(name))

    def _choose_color(self, name):
        slot = self._lighting_slot
        fl_studio_enabled = self.state["fl_studio_enabled"]
        current = self._controller.lighting_settings()
        palette = current.fl_studio if fl_studio_enabled else current.palette_for(slot)
        if (slot is not None and palette is current) or name not in palette.colors():
            return
        initial = getattr(palette, name)
        dialog = ColorDialog(initial, self.widget)
        if not dialog.run() or dialog.color == initial:
            return
        current = self._controller.lighting_settings()
        if fl_studio_enabled:
            updated = replace(current, fl_studio=replace(current.fl_studio, **{name: dialog.color}))
        elif slot is None:
            updated = replace(current, **{name: dialog.color})
        else:
            custom = current.slots[slot - 1]
            if custom is None or custom.use_common:
                return
            updated = current.with_slot(slot, replace(custom, palette=replace(custom.palette, **{name: dialog.color})))
        self._save_lighting(updated)

    def _save_lighting(self, settings):
        try:
            self._controller.set_lighting_settings(settings)
        except (OSError, ValueError) as error:
            self._show_error("Подсветка панели", str(error))
        self._refresh_lighting()
