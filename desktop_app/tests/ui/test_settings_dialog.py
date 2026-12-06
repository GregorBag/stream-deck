import pytest
from pytestqt.qtbot import QtBot

from application.audio.routing_models import AudioDeviceDescriptor, AudioRoutingStatus
from application.audio.routing_settings import AudioRoutingSettings
from application.desktop.fl_studio_settings import FlStudioSettings
from application.desktop.ui.settings_dialog import SettingsDialog
from application.fl_studio import fl_studio_script_path


class FakeController:
    def __init__(self) -> None:
        self.settings = AudioRoutingSettings("02", None, 0.4, 0.7)
        self.input_values: list[str | None] = []
        self.monitor_values: list[str | None] = []
        self.microphone_values: list[float] = []
        self.sound_values: list[float] = []

    def autostart_enabled(self) -> bool:
        return False

    def set_autostart_enabled(self, enabled: bool) -> bool:
        return enabled

    def routing_settings(self) -> AudioRoutingSettings:
        return self.settings

    def input_devices(self) -> tuple[AudioDeviceDescriptor, ...]:
        return (
            AudioDeviceDescriptor("01", "Микрофон"),
            AudioDeviceDescriptor("02", "Микрофон"),
        )

    def monitor_devices(self) -> tuple[AudioDeviceDescriptor, ...]:
        return (AudioDeviceDescriptor("10", "Наушники"),)

    def set_input_device(self, value: str | None) -> None:
        self.input_values.append(value)

    def set_monitor_device(self, value: str | None) -> None:
        self.monitor_values.append(value)

    def set_microphone_gain(self, value: float) -> None:
        self.microphone_values.append(value)

    def set_sound_gain(self, value: float) -> None:
        self.sound_values.append(value)


def make_dialog(qtbot: QtBot) -> tuple[SettingsDialog, FakeController]:
    controller = FakeController()
    dialog = SettingsDialog(controller, lambda title, message: None)
    qtbot.addWidget(dialog.widget)
    return dialog, controller


def test_can_install_fl_studio_script_only_when_missing(qtbot, stage_browser, tmp_path, monkeypatch):
    user_data = tmp_path / "Image-Line" / "FL Studio"
    (user_data / "Settings").mkdir(parents=True)
    settings_path = tmp_path / "fl_studio.ini"
    settings = FlStudioSettings(settings_path)
    monkeypatch.setattr(settings, "user_data", lambda: user_data)
    errors = []
    dialog = SettingsDialog(FakeController(), lambda *error: errors.append(error), fl_studio_settings=settings)
    qtbot.addWidget(dialog.widget)
    dialog.open()
    page = stage_browser(dialog.widget)

    page.expect("#fl_script_install", "el.disabled", False)
    assert str(user_data) not in page.element("#fl-script", "el.textContent")
    page.click("#fl_script_install")
    page.expect("#fl_script_install", "el.disabled", True)
    page.expect("#fl-script-status", "el.textContent", "Скрипт установлен. Перезапустите FL Studio.")
    assert fl_studio_script_path(user_data).read_text(encoding="utf-8").startswith("# name=DJ Poltorashka")
    assert not errors

    dialog.refresh()
    page.expect("#fl-script-status", "el.textContent", "Скрипт установлен.")

    settings.set_user_data(user_data.parent)
    assert FlStudioSettings(settings_path).user_data() == user_data


def test_disconnected_monitor_displays_system_device(qtbot, stage_browser, monkeypatch):
    dialog, controller = make_dialog(qtbot)
    controller.settings = AudioRoutingSettings(monitor_device_id="10")
    outputs = []
    monkeypatch.setattr(controller, "monitor_devices", lambda: tuple(outputs))

    dialog.open()
    page = stage_browser(dialog.widget)

    page.expect("#monitor_device", "el.selectedOptions[0].text", "Системное устройство")
    assert not controller.monitor_values

    outputs.append(AudioDeviceDescriptor("10", "Наушники"))
    dialog.refresh()

    page.expect("#monitor_device", "el.value", "10")


def test_audio_settings_and_refresh(qtbot, stage_browser, monkeypatch):
    dialog, controller = make_dialog(qtbot)
    dialog.open()
    page = stage_browser(dialog.widget)
    assert page.evaluate("document.querySelector('h1') === null")
    page.expect("#input_device", "el.value", "02")
    assert page.element("#input_device", "el.options[1].text !== el.options[2].text")
    page.expect("#monitor_device", "el.value", "")
    page.expect("#microphone_gain + output", "el.value", "40%")
    page.expect("#sound_gain + output", "el.value", "70%")
    assert not controller.input_values and not controller.sound_values
    page.change("#input_device", "")
    page.change("#sound_gain", 25)
    qtbot.waitUntil(lambda: controller.input_values == [None] and controller.sound_values == [.25])
    page.expect("#sound_gain + output", "el.value", "25%")
    controller.settings = AudioRoutingSettings("disconnected", None, 1.0, 0.0)
    dialog.refresh()
    page.expect("#input_device", "el.selectedOptions[0].text", "Недоступно — disconnected")
    page.expect("#microphone_gain + output", "el.value", "100%")
    def fail(value):
        raise OSError("Недоступно")
    monkeypatch.setattr(controller, "set_sound_gain", fail)
    page.change("#sound_gain", 50)
    page.expect("#sound_gain", "el.valueAsNumber", 0)
    for code, message in [("active","Активен"), ("cable_missing","VB-CABLE не найден"),
                          ("microphone_missing","Микрофон недоступен"), ("monitor_missing","Мониторинг недоступен"),
                          ("pipeline_error","Ошибка аудиопотока")]:
        dialog.set_virtual_microphone_status(AudioRoutingStatus(code, message))
        page.expect("#microphone-status", "el.textContent", "" if code == "active" else message)


def make_lighting_dialog(qtbot, tmp_path, *, preset_names=None):
    from types import SimpleNamespace
    from application.controllers.settings_controller import SettingsController
    from panel.host.lighting import LightingSettingsRepository
    repository = LightingSettingsRepository(tmp_path / "lighting.json")
    controller = SettingsController(SimpleNamespace(is_enabled=lambda: False), lighting_repository=repository)
    errors = []
    dialog = SettingsDialog(controller, lambda *args: errors.append(args), preset_names=preset_names)
    qtbot.addWidget(dialog.widget)
    dialog.open()
    return dialog, controller, repository, errors


def test_slot_palette_can_follow_common_and_restore_custom_colors(qtbot, stage_browser, tmp_path, monkeypatch):
    from application.desktop.ui.color_dialog import ColorDialog
    from panel.host.lighting import RgbColor

    dialog, controller, repository, errors = make_lighting_dialog(
        qtbot, tmp_path, preset_names=lambda: ("Стрим", None, None, None),
    )
    page = stage_browser(dialog.widget)
    page.expect("#lighting_slot", "el.options.length", 5)
    page.expect("#lighting_slot option:last-child", "el.textContent", "Пресет 4 · Пусто")
    page.expect("#lighting_slot option:nth-child(2)", "el.textContent", "Пресет 1 · Стрим")
    page.change("#lighting_slot", "1")
    page.expect("#perimeter", "el.disabled", True)
    assert page.evaluate("""(() => {
        const bounds = selector => document.querySelector(selector).getBoundingClientRect();
        const select = bounds('#lighting_slot');
        const checkbox = bounds('#lighting-use-common-label');
        const perimeter = bounds('#perimeter');
        return Math.abs(select.left - perimeter.left) < 1
            && Math.abs(select.right - checkbox.right) < 1
            && Math.abs(checkbox.top + checkbox.height / 2 - perimeter.top - perimeter.height / 2) < 1
            && getComputedStyle(document.querySelector('#lighting-use-common-label')).fontWeight === '600';
    })()""")
    page.click("#lighting_use_common")
    page.expect("#perimeter", "el.disabled", False)
    common_color = controller.lighting_settings().perimeter
    page.expect("#perimeter", "el.value", common_color.to_hex())

    custom_color = RgbColor.parse("#123456")

    def choose(picker):
        picker.color = custom_color
        return True

    monkeypatch.setattr(ColorDialog, "run", choose)
    page.click("#perimeter")
    page.expect("#perimeter", "el.value", custom_color.to_hex())
    page.click("#lighting_use_common")
    page.expect("#perimeter", "el.value", common_color.to_hex())
    assert repository.load().palette_for(1).perimeter == common_color
    page.click("#lighting_use_common")
    page.expect("#perimeter", "el.value", custom_color.to_hex())
    saved = repository.load()
    assert saved.palette_for(1).perimeter == custom_color
    assert saved.palette_for(2).perimeter == saved.perimeter == common_color
    assert not errors


def test_palette_caption_does_not_focus_select_and_keyboard_focus_is_green(
    qtbot, stage_browser, tmp_path,
):
    from PySide6.QtCore import Qt

    dialog, *_ = make_lighting_dialog(qtbot, tmp_path)
    page = stage_browser(dialog.widget)

    page.click("#lighting-slot-caption")
    page.expect("#lighting_slot", "el === document.activeElement", False)
    page.expect("#lighting-slot-caption", "getComputedStyle(el).userSelect", "auto")

    page.element("#brightness-lock", "el.focus()")
    qtbot.keyClick(dialog.widget.focusProxy(), Qt.Key_Tab)
    page.expect("#lighting_slot", "el.matches(':focus-visible')", True)
    page.expect("#lighting_slot", "getComputedStyle(el).borderTopColor", "rgb(169, 233, 90)")
    page.expect("#lighting_slot", "getComputedStyle(el).outlineStyle", "none")


def test_settings_controls_only_hover_inside_their_own_bounds(qtbot, stage_browser, tmp_path):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    dialog, *_ = make_lighting_dialog(qtbot, tmp_path)
    page = stage_browser(dialog.widget)
    target = dialog.widget.focusProxy()

    for control_id in ("port", "input_device", "monitor_device", "microphone_gain", "sound_gain", "brightness", "lighting_slot"):
        selector = f"#{control_id}"
        areas = page.element(selector, """{
            el.scrollIntoView({block: 'center'});
            const rect = el.getBoundingClientRect();
            const caption = document.getElementById(el.getAttribute('aria-labelledby')).getBoundingClientRect();
            const y = rect.top + rect.height / 2;
            const areas = {
                control: [rect.left + rect.width / 2, y],
                caption: [caption.left + 4, caption.top + caption.height / 2],
                gap: [rect.left - 8, y],
            };
            if (el.type === 'range') {
                const value = el.nextElementSibling.getBoundingClientRect();
                areas.value = [value.left + value.width / 2, y];
            }
            return Object.fromEntries(Object.entries(areas).map(([name, point]) => [name, {
                point, cursor: getComputedStyle(document.elementFromPoint(...point)).cursor,
            }]));
        }""")
        for area, data in areas.items():
            point = QPointF(*data["point"])
            QApplication.sendEvent(target, QMouseEvent(
                QEvent.Type.MouseMove, point, target.mapToGlobal(point),
                Qt.NoButton, Qt.NoButton, Qt.NoModifier,
            ))
            page.expect(selector, "el.matches(':hover')", area == "control")
            if control_id in ("port", "input_device", "monitor_device", "lighting_slot"):
                border = "rgb(169, 233, 90)" if area == "control" else "rgb(60, 68, 79)"
                page.expect(selector, "getComputedStyle(el).borderTopColor", border)
            if area != "control":
                assert data["cursor"] in ("auto", "default"), (control_id, area)
            elif control_id in ("microphone_gain", "sound_gain", "brightness"):
                assert data["cursor"] == "pointer", control_id


@pytest.mark.parametrize("width,height", [(880,565), (1280,845), (1920,1080)])
def test_lighting_save_and_palette(qtbot, stage_browser, tmp_path, monkeypatch, in_next_dialog, width, height):
    dialog, controller, repository, errors = make_lighting_dialog(qtbot, tmp_path)
    dialog.widget.resize(width, height)
    page = stage_browser(dialog.widget)
    assert page.evaluate("document.querySelector('main').scrollWidth <= innerWidth")
    assert page.evaluate("document.querySelector('#lighting h3') === null")
    assert page.evaluate("document.querySelectorAll('#palette button.color').length") == 13
    page.expect("#palette > .color-group:last-child button", "el.id", "perimeter")
    page.expect("#sound_ready", "el.getAttribute('aria-label')", "Звуковая кнопка — Настроена")
    page.expect("#colors-mute_active", "el.textContent", "Состояние канала")
    page.expect("#voice_effect_active", "el.textContent", "Активен")
    page.expect("#voice_effect_active + #voice_effect_ready", "el.textContent", "Не активен")
    assert page.evaluate("""(() => {
        const field = document.querySelector('#fader_pickup');
        const box = el => el.getBoundingClientRect();
        return box(field).top === box(document.querySelector('#mute_active')).top
            && Math.abs(box(field).right - box(field.parentElement).right) < 1;
    })()""")
    assert page.evaluate("""(() => {
        document.querySelector('#perimeter').scrollIntoView({block: 'center'});
        const groups = [...document.querySelectorAll('#palette .color-group')];
        const rect = el => el.getBoundingClientRect();
        const firstButton = rect(groups[0].querySelector('button'));
        return groups.length === 5 && groups.every(group => {
            const heading = document.getElementById(group.getAttribute('aria-labelledby'));
            const button = rect(group.querySelector('button'));
            const text = document.createRange();
            text.selectNodeContents(heading);
            const ink = text.getBoundingClientRect();
            const title = rect(heading);
            return group.firstElementChild === heading
                && button.left === firstButton.left && button.width === firstButton.width
                && title.top === button.top && title.height === 48 && button.height >= 48
                && ink.top > title.top && ink.bottom < title.bottom && ink.right < button.left;
        });
    })()""")
    page.expect("#brightness", "el.max", "50")
    page.change("#brightness", 30)
    qtbot.waitUntil(lambda: repository.load().brightness == .3)
    selector = "#voice_effect_ready"
    active_color = controller.lighting_settings().voice_effect_active
    from application.desktop.ui.color_dialog import ColorDialog
    original_run = ColorDialog.run
    def choose(picker):
        picker.change("#hex", "#123abc", "input")
        picker.click("#apply")
    def cancel(picker):
        picker.change("#red", 255, "input")
        picker.click("#cancel")
    choices = iter([choose, cancel])
    results = []
    def run(dialog):
        in_next_dialog(next(choices))
        accepted = original_run(dialog)
        results.append(accepted)
        return accepted
    monkeypatch.setattr(ColorDialog, "run", run)
    page.click(selector)
    page.expect(selector, "el.value", "#123ABC")
    page.click(selector)
    qtbot.waitUntil(lambda: len(results) == 2)
    assert results == [True, False]
    saved = controller.lighting_settings()
    assert saved == repository.load()
    assert saved.voice_effect_ready.to_hex() == "#123ABC"
    assert saved.voice_effect_active == active_color
    assert saved.brightness == .3
    assert not errors


@pytest.mark.parametrize("width,height", [(880, 515), (1280, 564)])
def test_settings_hover_at_bottom_keeps_labels_still(qtbot, stage_browser, tmp_path, width, height):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    from panel.host.connection import PanelConnectionStatus
    dialog, *_ = make_lighting_dialog(qtbot, tmp_path)
    dialog.set_panel_connection_status(PanelConnectionStatus("connected", "COM5", "Панель подключена"))
    dialog.widget.resize(width, height)
    page = stage_browser(dialog.widget)
    page.element("body", "el.scrollTop = el.scrollHeight")
    page.expect("body", "Math.abs(el.scrollHeight - el.clientHeight - el.scrollTop) <= 1", True)
    page.expect("body", "el.scrollTop > 0", True)
    page.expect("#autostart", "el.getBoundingClientRect().bottom <= innerHeight", True)
    geometry = """[document.body.scrollTop, ...Array.from(document.querySelectorAll('#palette button, #palette h4, #calibration-action'),
        el => { const r = el.getBoundingClientRect(); return [r.x, r.y, r.width, r.height] })]"""
    before = page.evaluate(geometry)
    for selector in ("#perimeter", "#preset_empty", "#calibration-action"):
        x, y = page.element(selector, "{ const r = el.getBoundingClientRect(); return [r.x+r.width/2, r.y+r.height/2] }")
        target = dialog.widget.focusProxy()
        position = QPointF(x, y)
        QApplication.sendEvent(target, QMouseEvent(
            QEvent.Type.MouseMove, position, target.mapToGlobal(position),
            Qt.NoButton, Qt.NoButton, Qt.NoModifier,
        ))
        page.expect(selector, "el.matches(':hover')", True)
        assert page.evaluate(geometry) == before

    x, top = page.element("#calibration-action", """{
        const rect = el.getBoundingClientRect();
        return [rect.left + rect.width / 2, rect.top];
    }""")
    def top_border_is_painted():
        image = dialog.widget.grab().toImage()
        scale = image.devicePixelRatio()
        return any(image.pixelColor(round(x * scale), round(top * scale) + dy).name() == "#a9e95a"
                   for dy in (-1, 0, 1))
    qtbot.waitUntil(top_border_is_painted)


def test_failed_color_autosave_preserves_saved_swatch(qtbot, tmp_path, stage_browser, monkeypatch):
    from application.desktop.ui.color_dialog import ColorDialog
    from panel.host.lighting import LightingSettings, RgbColor
    dialog, controller, repository, errors = make_lighting_dialog(qtbot, tmp_path)
    page = stage_browser(dialog.widget)
    def choose(picker):
        picker.color = RgbColor.parse("#112233")
        return True
    monkeypatch.setattr(ColorDialog, "run", choose)
    def fail(settings):
        raise OSError("write failed")
    monkeypatch.setattr(repository, "save", fail)
    page.click("#perimeter")
    qtbot.waitUntil(lambda: len(errors) == 1)
    assert controller.lighting_settings() == repository.load() == LightingSettings()
    page.expect("#perimeter", "el.value", LightingSettings().perimeter.to_hex())


def test_brightness_unlock_save_reopen_and_relock(qtbot, tmp_path, stage_browser):
    dialog, _, repository, errors = make_lighting_dialog(qtbot, tmp_path)
    page = stage_browser(dialog.widget)
    page.expect("#brightness", "el.max", "50")
    page.click("#brightness-lock")
    page.expect("#brightness", "el.max", "100")
    page.change("#brightness", 100)
    qtbot.waitUntil(lambda: repository.load().brightness == 1)

    reopened, _, _, reopen_errors = make_lighting_dialog(qtbot, tmp_path)
    page = stage_browser(reopened.widget)
    page.expect("#brightness", "el.valueAsNumber", 100)
    page.click("#brightness-lock")
    page.expect("#brightness", "el.max", "50")
    assert repository.load().brightness == .5
    assert not errors and not reopen_errors


def test_port_refresh_preserves_missing_selection(qtbot, tmp_path, stage_browser):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QLineEdit, QPushButton
    from application.controllers.settings_controller import SettingsController
    from panel.host.connection import PanelConnectionStatus
    from panel.host.transport import PanelPort
    selected = []
    panel = SimpleNamespace(
        ports=(PanelPort("COM3", "USB"),), selected_port=None,
        status=PanelConnectionStatus(), select_port=selected.append,
        refresh_ports=lambda: None,
    )
    controller = SettingsController(SimpleNamespace(is_enabled=lambda: False), panel_coordinator=panel)
    dialog = SettingsDialog(controller, lambda *args: None)
    qtbot.addWidget(dialog.widget)
    dialog.open()
    page = stage_browser(dialog.widget)
    page.change("#port", "COM3")
    assert page.evaluate("""(() => {
        const center = el => { const r = el.getBoundingClientRect(); return r.y + r.height / 2; };
        const status = center(document.querySelector('#panel-status'));
        return [...document.querySelectorAll('#connection button')].every(el => Math.abs(center(el) - status) <= 1);
    })()""")
    qtbot.waitUntil(lambda: dialog.state["port"] == "COM3")
    panel.ports = ()
    dialog.refresh_panel_ports()
    page.expect("#port", "el.selectedOptions[0].text", "Недоступен — COM3")
    assert selected == []
    page.click("#connect")
    qtbot.waitUntil(lambda: selected == ["COM3"])

    panel.selected_port = "COM3"
    dialog.set_panel_connection_status(PanelConnectionStatus(
        "reconnecting", "COM3", "Не удаётся найти указанный файл. Повторное подключение…",
    ))
    page.expect("#panel-status", "el.textContent", "Повторное подключение…")
    page.expect("#calibration-status", "el.hidden", True)
    page.expect("#calibration-action", "el.disabled", True)

    dialog.set_panel_connection_status(PanelConnectionStatus("connected", "COM3", "Панель подключена"))
    page.expect("#panel-status", "el.textContent", "Панель подключена")
    page.expect("#calibration-action", "el.disabled", False)

def test_color_surface_and_exact_inputs(dialog_browser):
    from application.desktop.ui.color_dialog import ColorDialog
    from panel.host.lighting import RgbColor

    dialog = ColorDialog(RgbColor.parse("#224466"))
    page = dialog_browser(dialog)
    page.expect("#hex", "el.value", "#224466")
    page.change("#hex", "#12", "input")
    page.expect("#apply", "el.disabled", True)
    page.change("#red", 255, "input")
    page.expect("#hex", "el.value", "#FF4466")
    page.click("#hue")
    page.click("#plane")
    assert abs(int(page.element("#red", "el.value")) - 64) <= 2
    assert abs(int(page.element("#green", "el.value")) - 128) <= 2
    assert abs(int(page.element("#blue", "el.value")) - 128) <= 2
