import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QFileDialog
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


@pytest.mark.parametrize("kind", ["dialog", "tray"])
def test_popup_has_transparent_corners(qtbot, stage_browser, kind):
    from application.desktop.ui.color_dialog import ColorDialog
    from application.desktop.ui.tray_controller import TrayCallbacks, TrayMenu
    from panel.host.lighting import RgbColor

    if kind == "dialog":
        window = ColorDialog(RgbColor.parse("#224466"))
        view = window.page.widget
    else:
        noop = lambda: None
        tray = TrayMenu(TrayCallbacks(noop, noop, noop))
        window, view = tray.window, tray.widget
    qtbot.addWidget(window)
    window.show()
    stage_browser(view)

    def rounded_surface_is_painted():
        image = window.grab().toImage()
        width, height = image.width(), image.height()
        corners = [(0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)]
        return (
            all(image.pixelColor(x, y).alpha() == 0 for x, y in corners)
            and image.pixelColor(width // 2, 1).alpha() == 255
        )

    qtbot.waitUntil(rounded_surface_is_painted)


def test_sound_assignment_opens_native_audio_picker(monkeypatch, tmp_path, qapp):
    sound = tmp_path / "track.WAV"
    calls = []

    def pick(*args):
        calls.append(args)
        return str(sound), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", pick)
    assert DialogService().choose_button_assignment("sound") == sound
    assert calls == [(None, "Выберите звук", "", "Звуковые файлы (*.mp3 *.wav)")]


def test_effect_assignment_selects_pitch_without_coloration(in_next_dialog):
    def assign(page):
        page.expect("#effect-kind", "Array.from(el.options, option => option.text)", [
            "Без эффекта", "Робот", "Рация", "Монстр", "Эхо",
        ])
        page.expect("#effect-kind", "el.value", "pitch")
        border = page.element("#effect-kind", "{el.blur(); return getComputedStyle(el).borderColor;}")
        page.element("#effect-kind", "el.focus()")
        page.expect("#effect-kind", "getComputedStyle(el).outlineStyle", "none")
        page.expect("#effect-kind", "getComputedStyle(el).borderColor", border)
        page.expect("#effect-pitch-value", "el.value", "Исходная")
        page.change("#effect-pitch", 12, "input")
        page.expect("#effect-pitch-value", "el.value", "+12 полут.")
        page.change("#effect-pitch", -4, "input")
        page.expect("#effect-pitch-value", "el.value", "−4 полут.")
        page.click("#assign")

    in_next_dialog(assign)
    assert DialogService().choose_button_assignment("effect") == SoundButtonConfig(
        display_name="Без эффекта", voice_effect="pitch", pitch_semitones=-4,
    )


def test_effect_assignment_prefills_current_pitch_and_can_be_cancelled(in_next_dialog):
    current = SoundButtonConfig(display_name="Монстр", voice_effect="monster", pitch_semitones=-2)

    def cancel(page):
        page.expect("#effect-kind", "el.value", "monster")
        page.expect("#effect-pitch", "el.valueAsNumber", -2)
        page.click("#cancel")

    in_next_dialog(cancel)
    assert DialogService().choose_button_assignment("effect", current) is None


def test_effect_controls_only_hover_inside_their_own_bounds(dialog_browser):
    from application.desktop.ui.dialog_service import _VoiceEffectDialog

    dialog = _VoiceEffectDialog(None, None)
    page = dialog_browser(dialog)
    caption, value, slider = page.evaluate("""['effect-pitch-caption', 'effect-pitch-value', 'effect-pitch']
        .map(id => document.getElementById(id).getBoundingClientRect().toJSON())""")
    assert abs(caption["top"] - value["top"]) <= 1
    assert abs(caption["left"] - slider["left"]) <= 1
    assert abs(value["right"] - slider["right"]) <= 1
    assert slider["top"] > value["bottom"]
    target = page.view.focusProxy()

    def move_to(selector):
        point = QPointF(*page.element(selector, """{
            const r = el.getBoundingClientRect();
            return [r.x + r.width / 2, r.y + r.height / 2];
        }"""))
        move = QMouseEvent(
            QEvent.Type.MouseMove, point, target.mapToGlobal(point),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(target, move)
        page.expect(selector, "el.matches(':hover')", True)

    for control in ("#effect-kind", "#effect-pitch"):
        move_to(control)
        move_to(f"{control}-caption")
        page.expect(control, "el.matches(':hover')", False)

    move_to("#effect-pitch")
    move_to("#effect-pitch-value")
    page.expect("#effect-pitch", "el.matches(':hover')", False)


def test_pitch_slider_reaches_ends_and_keeps_hover_color_when_pressed(qtbot, dialog_browser):
    from application.desktop.ui.dialog_service import _VoiceEffectDialog

    dialog = _VoiceEffectDialog(None, None)
    page = dialog_browser(dialog)
    left, right, y = page.element("#effect-pitch", """{
        const r = el.getBoundingClientRect();
        return [r.left, r.right, r.y + r.height / 2];
    }""")
    target = page.view.focusProxy()

    def color_near_right_end():
        image = page.view.grab().toImage()
        scale = image.devicePixelRatio()
        return image.pixelColor(round((right - 3) * scale), round(y * scale))

    qtbot.mouseClick(target, Qt.LeftButton, pos=QPoint(round(left + 3), round(y)))
    page.expect("#effect-pitch", "el.valueAsNumber", -12)
    page.expect("#effect-pitch", "el.style.getPropertyValue('--slider-progress')", "0%")
    unfilled = color_near_right_end()

    endpoint = QPoint(round(right - 3), round(y))
    qtbot.mouseClick(target, Qt.LeftButton, pos=endpoint)
    page.expect("#effect-pitch", "el.valueAsNumber", 12)
    page.expect("#effect-pitch", "el.style.getPropertyValue('--slider-progress')", "100%")
    qtbot.waitUntil(lambda: color_near_right_end() != unfilled)

    def move_pointer(point, buttons=Qt.MouseButton.NoButton):
        move = QMouseEvent(
            QEvent.Type.MouseMove, point, target.mapToGlobal(point),
            Qt.MouseButton.NoButton, buttons, Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(target, move)

    slider_colors = """['--slider-fill', '--slider-thumb'].map(name => getComputedStyle(el).getPropertyValue(name))"""
    outside = QPointF(endpoint.x(), 5)
    move_pointer(outside)
    page.expect("#effect-pitch", "el.matches(':hover')", False)
    resting_colors = page.element("#effect-pitch", slider_colors)

    move_pointer(QPointF(endpoint))
    page.expect("#effect-pitch", "el.matches(':hover')", True)
    hover_colors = page.element("#effect-pitch", slider_colors)
    assert all(rest != hover for rest, hover in zip(resting_colors, hover_colors))
    qtbot.mousePress(target, Qt.LeftButton, pos=endpoint)
    try:
        page.expect("#effect-pitch", "el.matches(':active')", True)
        page.expect("#effect-pitch", slider_colors, hover_colors)
        move_pointer(outside, Qt.MouseButton.LeftButton)
        page.expect("#effect-pitch", slider_colors, hover_colors)
    finally:
        qtbot.mouseRelease(target, Qt.LeftButton, pos=outside.toPoint())


def test_cancelled_sound_assignment_returns_none(monkeypatch, qapp):
    calls = []

    def cancel(*args):
        calls.append(args)
        return "", ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", cancel)
    assert DialogService().choose_button_assignment("sound") is None
    assert len(calls) == 1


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
