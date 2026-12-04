from pathlib import Path

from application.configuration.models import (
    MixerChannelConfig, PanelConfiguration, PresetConfig, SoundButtonConfig,
)
from application.desktop.ui.preset_edit_dialog import PresetEditDialog, PresetEditResult
from application.desktop.ui.dialog_service import DialogService


def make_preset() -> PresetConfig:
    panel = PanelConfiguration(
        channels=(
            MixerChannelConfig("master", 0.5, False),
            MixerChannelConfig("application", 0.3, False, r"C:\Apps\Player.exe"),
            *(MixerChannelConfig("unassigned", 0.5, False) for _ in range(2)),
        ),
        sound_buttons=(SoundButtonConfig("old.mp3", "Старый"), *(SoundButtonConfig() for _ in range(7))),
    )
    return PresetConfig("Работа", panel)


def make_dialog(choose_application=lambda: None, choose_sound=lambda kind, current: None, errors=None):
    errors = errors if errors is not None else []
    return PresetEditDialog(choose_application, choose_sound, lambda title, message: errors.append((title, message)))


def test_dialog_starts_from_preset_and_submits_edits(in_next_dialog):
    results = []
    def change(page):
        page.expect("#edit-name", "el.value", "Работа")
        page.expect("#volume-0", "el.value", "50")
        page.change("#edit-name", "  Игры  ")
        page.change("#volume-0", 70)
        page.click("#save")
    in_next_dialog(change)
    DialogService().edit_preset(make_preset(), lambda result: results.append(result) or True)
    assert results[0].name == "Игры"
    assert results[0].panel.channels[0].volume == 0.7
    assert results[0].sound_sources == (None,) * 8


def test_cancel_does_not_call_save(in_next_dialog):
    in_next_dialog(lambda page: page.click("#cancel"))
    results = []
    make_dialog().edit(make_preset(), results.append)
    assert results == []


def test_duplicate_channel_keeps_previous_panel(in_next_dialog):
    errors, results = [], []
    def change(page):
        page.change("#kind-2", "master")
        page.expect("#kind-2", "el.value", "unassigned")
        page.click("#save")
    in_next_dialog(change)
    make_dialog(errors=errors).edit(make_preset(), lambda result: results.append(result) or True)
    assert "уже назначен" in errors[0][1]
    assert results[0].panel.channels[2].channel_kind == "unassigned"


def test_cancelled_application_choice_keeps_channel(in_next_dialog):
    results = []
    def change(page):
        page.click("#app-1")
        page.click("#save")
    in_next_dialog(change)
    make_dialog().edit(make_preset(), lambda result: results.append(result) or True)
    assert results[0].panel.channels[1].application_path == r"c:\apps\player.exe"


def test_replacing_sound_twice_keeps_last_source(in_next_dialog):
    sources = iter((Path("C:/Sounds/one.mp3"), Path("C:/Sounds/two.mp3")))
    results = []
    def change(page):
        page.expect("#import-0", "el.selectedOptions[0].text", "Заменить")
        page.expect("#import-0", "Array.from(el.querySelectorAll('option:not([hidden])'), option => option.value)",
                    ["sound", "effect"])
        page.change("#import-0", "sound")
        page.change("#import-0", "sound")
        page.click("#save")
    in_next_dialog(change)
    make_dialog(choose_sound=lambda kind, current: next(sources)).edit(make_preset(), lambda r: results.append(r) or True)
    assert results[0].sound_sources[0] == Path("C:/Sounds/two.mp3")


def test_effect_replaces_pending_audio_import(in_next_dialog):
    effect = SoundButtonConfig(display_name="Рация", voice_effect="radio", pitch_semitones=4)
    choices = {"sound": Path("C:/Sounds/intro.wav"), "effect": effect}
    results = []

    def change(page):
        page.change("#import-0", "sound")
        page.change("#import-0", "effect")
        page.click("#save")

    in_next_dialog(change)
    make_dialog(choose_sound=lambda kind, current: choices[kind]).edit(make_preset(), lambda r: results.append(r) or True)
    assert results[0].panel.sound_buttons[0] == effect
    assert results[0].sound_sources[0] is None


def test_failed_save_callback_keeps_dialog_open(qtbot, dialog_browser):
    dialog = make_dialog()
    results = []
    dialog.prepare(make_preset(), lambda result: results.append(result) or False)
    page = dialog_browser(dialog)
    page.click("#save")
    qtbot.waitUntil(lambda: len(results) == 1)
    assert dialog.isVisible()
