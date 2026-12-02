"""Единая форма системных настроек."""

from collections import Counter
from dataclasses import replace

from PySide6.QtCore import QTimer, Slot
from application.desktop.ui.color_dialog import ColorDialog

from application.desktop.web_page import WebPanel
from panel.host.lighting import COLOR_LABELS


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
    def __init__(self, controller, show_error, parent=None):
        super().__init__("settings.html", "settings_page", dict(
            autostart=False, routing=None, lighting=None, ports=[], port="",
            has_panel=hasattr(controller, "panel_ports"), disconnect=False,
            connection="Панель не подключена", microphone="Состояние ещё не определено",
            revision=0,
        ), parent)
        self._controller = controller
        self._show_error = show_error
        self._brightness_unlocked = False
        self._selected_panel_port = ""

    def open(self):
        self.refresh()
        self.widget.show()

    def refresh(self):
        changes = dict(revision=self.state["revision"] + 1)
        try:
            changes["autostart"] = self._controller.autostart_enabled()
        except OSError as error:
            self._show_error("Автозапуск", str(error))
            changes["autostart"] = False
        if hasattr(self._controller, "routing_settings"):
            settings = self._controller.routing_settings()
            changes["routing"] = dict(
                input_device=settings.input_device_id or "", monitor_device=settings.monitor_device_id or "",
                inputs=device_options(self._controller.input_devices(), settings.input_device_id),
                monitors=device_options(self._controller.monitor_devices(), settings.monitor_device_id),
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

    def set_panel_connection_status(self, status):
        selected = self._controller.selected_panel_port() or ""
        if selected != self._selected_panel_port:
            preserve_selection = self.state["port"] != self._selected_panel_port
            self._selected_panel_port = selected
            if not preserve_selection:
                self.refresh_panel_ports(preserve_selection=False)
        self.update(connection=status.message, disconnect=status.port_name is not None)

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

    def _lighting_state(self):
        lighting = self._controller.lighting_settings()
        return dict(brightness=round(lighting.brightness * 100), unlocked=self._brightness_unlocked,
                    colors={name: getattr(lighting, name).to_hex() for name in COLOR_LABELS})

    def _refresh_lighting(self):
        self.update(lighting=self._lighting_state(), revision=self.state["revision"] + 1)

    @Slot(str)
    def choose_color(self, name):
        if name in COLOR_LABELS:
            QTimer.singleShot(0, self, lambda: self._choose_color(name))

    def _choose_color(self, name):
        initial = getattr(self._controller.lighting_settings(), name)
        dialog = ColorDialog(initial, self.widget)
        if not dialog.run() or dialog.color == initial:
            return
        current = self._controller.lighting_settings()
        try:
            self._controller.set_lighting_settings(replace(current, **{name: dialog.color}))
        except (OSError, ValueError) as error:
            self._show_error("Подсветка панели", str(error))
        self._refresh_lighting()
