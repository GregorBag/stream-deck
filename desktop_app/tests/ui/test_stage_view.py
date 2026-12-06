from dataclasses import replace
import sys

import pytest
from PySide6.QtCore import QPoint, Qt

from application.configuration.models import PresetConfig, SoundButtonConfig
from application.desktop.stage_view import StageView
from panel.host.fader_pickup import FaderPickupStatus
from test_main_window import CallbackRecorder, make_stored_configuration


@pytest.mark.parametrize("width,height", [(880, 515), (1091, 765), (1920, 900)])
def test_pickup_hint_keeps_readable_text_inside_channel(qtbot, stage_browser, width, height):
    view = StageView(CallbackRecorder().callbacks())
    qtbot.addWidget(view.widget)
    view.render(make_stored_configuration(), pending_pickups={1: FaderPickupStatus("down", 1.0)})
    view.widget.resize(width, height)
    view.widget.show()
    page = stage_browser(view.widget)
    page.expect(".strip:nth-child(2) .pickup-hint", "el.hidden", False)
    hint = page.element(".strip:nth-child(2) .pickup-hint", """{
        const hint = el.getBoundingClientRect();
        const strip = el.closest(".strip").getBoundingClientRect();
        const css = getComputedStyle(el);
        const percent = el.querySelector("span");
        const text = document.createRange();
        text.selectNodeContents(el);
        const ink = text.getBoundingClientRect();
        return {fontSize: parseFloat(css.fontSize), value: percent.textContent,
                boxLeft: hint.left, boxRight: hint.right, textLeft: ink.left, textRight: ink.right,
                stripLeft: strip.left, stripRight: strip.right,
                lines: new Set([...text.getClientRects()].map(rect => rect.top)).size};
    }""")
    assert 9 <= hint["fontSize"] <= 11
    assert hint["value"] == "100%"
    assert min(hint["boxLeft"], hint["textLeft"]) >= hint["stripLeft"]
    assert max(hint["boxRight"], hint["textRight"]) <= hint["stripRight"]
    assert hint["lines"] == 1
    page.expect('.strip[data-index="2"] .program-row .link', """{
        const css = getComputedStyle(el);
        const row = el.parentElement;
        return !el.hidden && css.whiteSpace === 'nowrap' && el.scrollWidth <= el.clientWidth
            && el.getBoundingClientRect().height <= row.getBoundingClientRect().height;
    }""", True)


def test_all_stage_controls_dispatch_their_own_slot(qtbot, stage_browser):
    recorder = CallbackRecorder()
    view = StageView(recorder.callbacks())
    qtbot.addWidget(view.widget)
    stored = make_stored_configuration()
    other_program = replace(stored.active.channels[2], application_path=r"C:\Apps\Other.exe")
    panel = replace(
        stored.active, channels=(other_program, *stored.active.channels[1:]),
        sound_buttons=(SoundButtonConfig("intro.mp3", "Заставка"),) * 8,
    )
    view.render(replace(stored, active=panel, presets=(PresetConfig("Эфир", panel),) * 4))
    view.set_playing_sounds({0, 1, 2, 3, 4, 5, 6, 7})
    view.widget.resize(880, 515)
    view.widget.show()
    browser = stage_browser(view.widget)
    assert browser.evaluate("document.documentElement.scrollHeight <= innerHeight")
    browser.expect(".preset .summary", "el.innerText.split('\\n').length", 2)
    expected = []

    def expect_call(*call):
        expected.append(call)
        qtbot.waitUntil(lambda: recorder.calls == expected)

    for index in range(4):
        strip = f'.strip[data-index="{index}"]'
        browser.element(strip + " input", "el.focus()")
        browser.expect(strip + " input", "el === document.activeElement", True)
        qtbot.keyClick(view.widget.focusProxy(), Qt.Key_Home)
        expect_call("volume", index, 0.0)
        browser.click(strip + " .mute")
        expect_call("mute", index)
        for action in ("load", "edit"):
            browser.click(f'.preset[data-index="{index}"] [data-action={action}]')
            expect_call(action + "_preset", index)
    for index in (6, 1, 4, 3, 2, 5, 0, 7):
        pad = f'.pad[data-index="{index}"]'
        browser.change(pad + " .sound-assignment", "sound")
        expect_call("sound_import", index, "sound")
        browser.expect(pad + " .sound-assignment", "el.value", "")
        for action, callback in (("play", "play"), ("clear", "sound_clear")):
            browser.click(f'{pad} [data-action={action}]')
            expect_call(callback, index)
    browser.click('.strip[data-index="2"] [data-action=application]')
    expect_call("application", 2)
    browser.element(".strip select", "{el.value='microphone'; el.dispatchEvent(new Event('change'))}")
    expect_call("channel_kind", 0, "microphone")
    browser.click("#save")
    expect_call("save_preset")


def test_presets_with_voice_effects_fit_in_compact_configuration(qtbot, stage_browser):
    view = StageView(CallbackRecorder().callbacks())
    qtbot.addWidget(view.widget)
    stored = make_stored_configuration()
    button = SoundButtonConfig(display_name="Робот", voice_effect="robot")
    panel = replace(stored.active, sound_buttons=(button, *stored.active.sound_buttons[1:]))
    view.render(replace(stored, active=panel, presets=(PresetConfig("Эфир", panel),) * 4))
    view.widget.resize(880, 495)
    view.widget.show()
    page = stage_browser(view.widget)
    page.expect(".preset .summary", "el.innerText.endsWith('Эффектов голоса: 1')", True)
    assert page.evaluate("document.querySelector('h1') === null")
    assert page.evaluate("""(() => {
        const presets = document.getElementById('presets').getBoundingClientRect();
        const save = document.getElementById('save').getBoundingClientRect();
        const top = document.querySelector('main h2').getBoundingClientRect().top;
        return top <= 12 && save.top >= presets.bottom && save.bottom <= innerHeight;
    })()""")
    assert page.evaluate("document.documentElement.scrollHeight <= innerHeight")


def test_sound_names_wrap_to_three_lines_in_compact_configuration(qtbot, stage_browser):
    recorder = CallbackRecorder()
    view = StageView(replace(recorder.callbacks(), fl_studio_toggle_requested=lambda: None))
    qtbot.addWidget(view.widget)
    stored = make_stored_configuration()
    long_name = "ОченьДлинноеНазваниеБезПробелов" * 4
    buttons = (SoundButtonConfig("short.mp3", "Мяу"),) + (SoundButtonConfig("long.mp3", long_name),) * 7
    view.render(replace(stored, active=replace(stored.active, sound_buttons=buttons)))
    view.widget.resize(880, 495)
    view.widget.show()
    page = stage_browser(view.widget)

    lines = "Math.round(el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight))"
    page.expect('.pad[data-index="0"] .sound-title', lines, 1)
    page.expect('.pad[data-index="1"] .sound-title', lines, 3)
    page.expect('.pad[data-index="1"] .sound-title', "el.textContent", long_name)
    assert page.evaluate("""Array.from(document.querySelectorAll('.pad')).every(pad => {
        const title = pad.querySelector('.sound-title').getBoundingClientRect();
        const actions = pad.querySelector('.actions').getBoundingClientRect();
        return title.bottom <= actions.top && actions.bottom <= pad.getBoundingClientRect().bottom;
    })""")
    assert page.evaluate("document.querySelector('.sound-scroll').getBoundingClientRect().right <= document.querySelector('#channels').getBoundingClientRect().left")
    page.click('.pad[data-index="7"] .sound-name')
    qtbot.waitUntil(lambda: recorder.calls == [("play", 7)])


@pytest.mark.parametrize("width,height", [(880, 515), (1280, 765), (1920, 900)])
def test_mode_switch_and_save_align_with_channels_and_sound_buttons(qtbot, stage_browser, width, height):
    from types import SimpleNamespace

    from application.fl_studio import FlStudioMode

    recorder = CallbackRecorder()
    messages = []

    class Output:
        def send_control_change(self, controller, value, *, channel=0):
            messages.append((controller, value, channel))

        def close(self):
            pass

    mode = FlStudioMode(
        lambda: view.set_fl_studio_mode(mode),
        lambda _name: Output(),
        lambda *_: SimpleNamespace(
            read=lambda: ((1, 90), (2, 64), (3, 32), (4, 0), (33, 0), (0, 127), (32, 127)),
            close=lambda: None,
        ),
    )
    callbacks = replace(
        recorder.callbacks(),
        fl_studio_toggle_requested=lambda: mode.set_enabled(not mode.enabled),
        fl_studio_control_changed=mode.set_control,
    )
    view = StageView(callbacks)
    qtbot.addWidget(view.widget)
    stored = make_stored_configuration()
    buttons = (SoundButtonConfig("intro.mp3", "Заставка"),) * 7
    effect = SoundButtonConfig(display_name="ДлинноеНазваниеЭффекта" * 4, voice_effect="robot")
    panel = replace(stored.active, sound_buttons=(buttons[0], effect, *buttons[1:]))
    view.render(replace(stored, active=panel, presets=(PresetConfig("Эфир", panel),) * 4))
    view.widget.resize(width, height)
    view.widget.show()
    page = stage_browser(view.widget)

    assert page.evaluate("""(() => {
        const box = el => el.getBoundingClientRect();
        const bounds = selector => box(document.querySelector(selector));
        const [first, ...others] = [...document.querySelectorAll('#sounds .pad')].map(box);
        const last = others.at(-1);
        const toggle = bounds('#fl-studio-mode');
        const save = bounds('#save');
        const channels = bounds('#channels');
        const same = (left, right) => Math.abs(left - right) < 1;
        return same(toggle.left, first.left) && same(toggle.right, last.right)
            && same(toggle.top, save.top) && same(toggle.bottom, save.bottom)
            && same(toggle.bottom, channels.bottom) && last.bottom <= toggle.top
            && last.bottom <= bounds('.sound-scroll').bottom + 1
            && others.every(pad => same(pad.height, first.height));
    })()""")
    page.click('.pad[data-index="7"] .sound-name')
    qtbot.waitUntil(lambda: recorder.calls == [("play", 7)])

    def sizes(selector):
        return page.evaluate(f"""Array.from(document.querySelectorAll({selector!r}), el => {{
            const {{width, height}} = el.getBoundingClientRect();
            return [width, height];
        }})""")

    size_before = sizes("#fl-studio-mode, #sounds .pad")
    page.click("#fl-studio-mode")
    page.expect("#fl-configuration", "el.hidden", False)
    assert sizes("#fl-studio-mode, #fl-loops li") == size_before
    assert page.evaluate("""(() => {
        const bottom = selector => document.querySelector(selector).getBoundingClientRect().bottom;
        return Math.abs(bottom('#fl-tracks li:last-child') - bottom('#fl-mixer')) < 1;
    })()""")
    page.expect("#fl-configuration .memory h2", "el.textContent", "Запуск")
    page.expect("#fl-loops .fl-number-field label", "el.textContent", "Номер лупа:")
    assert page.evaluate("""(() => {
        const loops = [...document.querySelectorAll('#fl-loops li')];
        const sounds = [...document.querySelectorAll('#sounds .pad')];
        return loops.every((loop, i) => loop.dataset.index === sounds[i].dataset.index
            && loop.querySelector('input').valueAsNumber === i + 1);
    })()""")
    page.expect("#fl-tracks .fl-number-field label", "el.textContent", "Номер дорожки:")
    assert len(sizes("#fl-mixer input[type=range]")) == 4
    page.expect("#fl-mixer output", "el.textContent", "71")
    page.change("#fl-mixer input[type=range]", 63, event="input")
    qtbot.waitUntil(lambda: messages[-1] == (1, 80, 3))
    page.expect("#fl-mixer output", "el.textContent", "63")
    page.click("#fl-mixer .mute")
    qtbot.waitUntil(lambda: messages[-1] == (1, 127, 4))
    page.expect("#fl-mixer select", "el.options.length", 17)
    page.change("#fl-mixer select", "0")
    qtbot.waitUntil(lambda: mode.mixer_tracks[0] == 0)
    mode.poll_feedback()
    page.expect("#fl-mixer output", "el.textContent", "100")
    page.expect("#fl-mixer .mute", "el.getAttribute('aria-pressed')", "true")
    page.change("#fl-loops input", 17)
    page.change("#fl-tracks input", 50)
    qtbot.waitUntil(lambda: mode.loop_numbers[6] == 17 and mode.track_numbers[0] == 50)
    page.change("#fl-tracks input", 129)
    page.expect("#fl-tracks input", "el.valueAsNumber", 50)
    page.click("#fl-studio-mode")
    page.expect("#fl-configuration", "el.hidden", True)
    page.click("#fl-studio-mode")
    page.expect("#fl-configuration", "el.hidden", False)
    page.expect("#fl-loops input", "el.valueAsNumber", 17)
    page.expect("#fl-tracks input", "el.valueAsNumber", 50)


@pytest.mark.parametrize("width,height", [(880, 515), (1280, 765), (1920, 1080)])
def test_top_sound_names_keep_their_full_line_during_playback(qtbot, stage_browser, width, height):
    view = StageView(CallbackRecorder().callbacks())
    qtbot.addWidget(view.widget)
    stored = make_stored_configuration()
    buttons = [SoundButtonConfig("intro.mp3", "spongebob-fail")] * 8
    buttons[1] = SoundButtonConfig(display_name="Робот", voice_effect="robot")
    panel = replace(stored.active, sound_buttons=tuple(buttons))
    view.render(replace(stored, active=panel))
    view.widget.resize(width, height)
    view.widget.show()
    page = stage_browser(view.widget)
    page.expect('.pad[data-index="6"] small', "el.textContent", "Звук")
    page.expect('.pad[data-index="1"] small', "el.textContent", "Голосовой эффект")
    border = page.element(".pad", "getComputedStyle(el).borderColor")
    names = """[...document.querySelectorAll('.pad .sound-name')].slice(0, 2).map(name => {
        const box = name.getBoundingClientRect();
        const range = document.createRange();
        range.selectNodeContents(name);
        const text = range.getBoundingClientRect();
        return [box.top, text.top - box.top, box.bottom - text.bottom];
    })"""
    before = page.evaluate(names)
    bounds = page.evaluate("""[...document.querySelectorAll('.pad .sound-name')].slice(0, 2).map(name => {
        const {left, top, right, bottom} = name.getBoundingClientRect();
        return [left, top, right, bottom];
    })""")

    def painted_text_rows(background):
        image = view.widget.grab().toImage()
        scale = image.devicePixelRatio()
        rows = []
        for box in bounds:
            left, top, right, bottom = (round(value * scale) for value in box)
            if image.pixelColor(left + 1, top + 1).name() != background:
                return []
            rows.append([
                sum(image.pixelColor(x, y).lightness() > 145 for x in range(left, right))
                for y in range(top, bottom)
            ])
        return rows

    qtbot.waitUntil(lambda: len(painted_text_rows("#212630")) == 2)
    before_paint = painted_text_rows("#212630")
    assert all(max(rows) > 10 for rows in before_paint)

    view.set_playing_sounds({6})
    view.set_active_voice_effect(1)
    page.expect(".pad .playing-label", "el.hidden", False)
    page.expect(".pad", "getComputedStyle(el).borderColor", border)
    page.expect('.pad[data-index="1"]', "getComputedStyle(el).borderColor", border)
    header_width, content_width = page.element('.pad[data-index="1"] .pad-head', "[el.clientWidth, el.scrollWidth]")
    assert content_width <= header_width
    after = page.evaluate(names)
    assert after == before
    assert all(above >= 1 and below >= 1 for _, above, below in after)
    def playback_text_is_painted():
        painted = painted_text_rows("#283328")
        return len(painted) == len(before_paint) and all(
            actual > 0 for before_rows, playing_rows in zip(before_paint, painted)
            for expected, actual in zip(before_rows, playing_rows) if expected > 5
        )
    qtbot.waitUntil(playback_text_is_painted)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows WebEngine composition")
def test_assignment_labels_and_clear_icons_are_fully_painted_after_maximizing(qtbot, stage_browser):
    from application.desktop.ui.main_window import MainWindow

    window = MainWindow(CallbackRecorder().callbacks())
    qtbot.addWidget(window.widget)
    stored = make_stored_configuration()
    panel = replace(stored.active, sound_buttons=(SoundButtonConfig("intro.mp3", "Заставка"),) * 8)
    window.render(replace(stored, active=panel))
    window.widget.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
    window.show()
    view = window.configuration_view_.widget
    assert view.testAttribute(Qt.WidgetAttribute.WA_NativeWindow)
    page = stage_browser(view)
    window.widget.showMaximized()
    qtbot.waitUntil(window.widget.isMaximized)
    qtbot.waitUntil(lambda: page.evaluate("innerWidth") == view.width())
    assert page.evaluate("[...document.querySelectorAll('.sound-assignment')].every(el => el.selectedOptions[0].text === 'Заменить')")
    boxes = page.evaluate("""[...document.querySelectorAll('.pad')].slice(0, 4).map(pad => {
        const label = pad.querySelector('.sound-assignment').getBoundingClientRect();
        const clear = pad.querySelector('[data-action=clear]').getBoundingClientRect();
        return [
            [label.left + 5, label.top + 2, label.right - 23, label.bottom - 2],
            [clear.left + 2, clear.top + 2, clear.right - 2, clear.bottom - 2],
        ];
    }).flat()""")

    def painted_rows():
        screen = view.screen()
        origin = view.mapToGlobal(QPoint()) - screen.geometry().topLeft()
        image = screen.grabWindow(0, origin.x(), origin.y(), view.width(), view.height()).toImage()
        scale = image.devicePixelRatio()
        glyph_rows = []
        for box in boxes:
            left, top, right, bottom = (round(value * scale) for value in box)
            rows = [sum(image.pixelColor(x, y).lightness() > 125 for x in range(left, right))
                    for y in range(top, bottom)]
            glyph_rows.append([count for count in rows if count])
        return glyph_rows

    def text_rows_match():
        first_left, first_clear, first_right, first_right_clear, *reference = painted_rows()
        first_row = (first_left, first_clear, first_right, first_right_clear)
        return min(map(len, reference)) >= 5 and all(
            len(first) == len(second) for first, second in zip(first_row, reference)
        )

    qtbot.waitUntil(text_rows_match)


def test_stage_layout_and_external_state(qtbot, stage_browser):
    recorder = CallbackRecorder()
    view = StageView(recorder.callbacks())
    qtbot.addWidget(view.widget)
    stored = make_stored_configuration()
    channels = list(stored.active.channels)
    channels[1] = replace(channels[1], display_name="Наушники (WH-1000XM6)")
    channels[3] = replace(channels[3], display_name="CABLE Output (VB-Audio Virtual Cable)")
    stored = replace(stored, active=replace(stored.active, channels=tuple(channels)))
    view.render(stored)
    view.widget.show()
    browser = stage_browser(view.widget)
    for width, height in ((1920, 1080), (1280, 845), (880, 515)):
        view.widget.resize(width, height)
        qtbot.waitUntil(lambda: browser.evaluate("innerWidth") == width)
        assert browser.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert browser.evaluate("Array.from(document.querySelectorAll('.pad'), e => +e.dataset.index)") == [6, 1, 4, 3, 2, 5, 0, 7]
        assert browser.evaluate("document.querySelectorAll('.strip input').length") == 4
        assert browser.evaluate("document.querySelectorAll('.preset').length") == 4
        assert browser.evaluate("document.querySelector('[title]') === null")
        for index in (1, 3):
            geometry = browser.element(f'.strip[data-index="{index}"] h3', """{
                const box = el.getBoundingClientRect();
                const style = getComputedStyle(el);
                const lines = Number(style.webkitLineClamp);
                const range = document.createRange();
                range.selectNodeContents(el);
                const visible = [...range.getClientRects()].filter(line => (line.top + line.bottom) / 2 < box.bottom);
                return {
                    allocated: box.height,
                    lines,
                    expected: parseFloat(style.lineHeight) * 2 + parseFloat(style.paddingBottom),
                    space_below: visible.map(line => box.bottom - line.bottom)
                };
            }""")
            assert geometry["lines"] == 2
            assert abs(geometry["allocated"] - geometry["expected"]) < 1
            assert geometry["space_below"] and min(geometry["space_below"]) >= 1
        for index in (0, 1):
            assert browser.element(f'.pad[data-index="{index}"] .sound-assignment', """{
                const style = getComputedStyle(el);
                const context = document.createElement('canvas').getContext('2d');
                context.font = style.font;
                const text = context.measureText(el.selectedOptions[0].text).width;
                const padding = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
                const arrowSpace = el.clientWidth - text - padding;
                const clearGap = el.nextElementSibling.getBoundingClientRect().left - el.getBoundingClientRect().right;
                return arrowSpace >= 18 && arrowSpace <= 30 && clearGap <= 4;
            }""")
        assert browser.element(".scale", """{
            const ends = Array.from(el.children, label => {
                const range = document.createRange();
                range.selectNodeContents(label);
                return range.getBoundingClientRect().right;
            });
            return Math.max(...ends) - Math.min(...ends) < 1;
        }""")
        x, y = browser.element(".fader", """{
            const rect = el.getBoundingClientRect();
            return [Math.floor(rect.left), Math.round(rect.top)];
        }""")
        def top_tick_visible():
            image = view.widget.grab().toImage()
            scale = image.devicePixelRatio()
            return any(image.pixelColor(round(x * scale), round(y * scale) + dy).name() == "#3c444f"
                       for dy in (-1, 0, 1))
        qtbot.waitUntil(top_tick_visible)
    browser.expect(".strip input", "el.disabled", True)
    browser.expect('.pad[data-index="1"] [data-action=play]', "el.disabled", True)
    browser.expect('.preset[data-index="1"] [data-action=load]', "el.disabled", True)
    volume = '.strip[data-index="1"]'
    browser.element(volume + " input", "el.focus()")
    view.set_playing_sounds({0})
    browser.expect(volume + " input", "el.valueAsNumber", 65)
    browser.expect('.pad[data-index="0"] .playing-label', "el.hidden", False)
    updated = list(stored.active.channels)
    updated[1] = replace(updated[1], volume=0.27, display_name="Очень длинное название устройства " * 8)
    view.render(replace(stored, active=replace(stored.active, channels=tuple(updated))))
    view.set_playing_sounds(set())
    browser.expect(volume + " input", "el.valueAsNumber", 27)
    browser.expect(volume + " input", "el === document.activeElement", True)
    browser.expect(volume + " .mute", "el.getAttribute('aria-pressed')", "true")
    browser.expect('.pad[data-index="0"] .playing-label', "el.hidden", True)
    assert not recorder.calls


def test_mute_keeps_fader_height_in_compact_window(qtbot, stage_browser):
    stored = make_stored_configuration()
    view = StageView(CallbackRecorder().callbacks())
    qtbot.addWidget(view.widget)
    view.widget.resize(880, 515)
    view.widget.show()
    page = stage_browser(view.widget)
    strip = '.strip[data-index="1"]'
    coords = """{
        const bounds = selector => {
            const rect = el.querySelector(selector).getBoundingClientRect();
            return [rect.top, rect.height];
        };
        return [bounds('.fader'), bounds('.mute')];
    }"""

    def render_muted(muted):
        channels = list(stored.active.channels)
        channels[1] = replace(channels[1], muted=muted)
        view.render(replace(stored, active=replace(stored.active, channels=tuple(channels))))
        page.expect(strip + " .mute", "el.getAttribute('aria-pressed')", str(muted).lower())

    render_muted(False)
    page.expect(strip + " .mute", "el.disabled", False)
    before = page.element(strip, coords)
    render_muted(True)
    assert page.element(strip, coords) == before
    page.expect(strip + " .mute span", "el.scrollWidth <= el.clientWidth", True)


def test_stage_drag_keeps_control_during_external_update(qtbot, stage_browser):
    recorder = CallbackRecorder()
    stored = make_stored_configuration()
    view = StageView(recorder.callbacks())
    qtbot.addWidget(view.widget)
    view.render(stored)
    view.widget.resize(1280, 790)
    view.widget.show()
    browser = stage_browser(view.widget)
    slider = '.strip[data-index="1"] input'
    x, y, height = browser.element(slider, """{
        const rect = el.getBoundingClientRect();
        return [Math.round(rect.x + rect.width/2), Math.ceil(rect.y), Math.floor(rect.height)];
    }""")
    target = view.widget.focusProxy()
    qtbot.mousePress(target, Qt.LeftButton, pos=QPoint(x, y + height // 2))
    qtbot.waitUntil(lambda: bool(recorder.calls))
    held = browser.element(slider, "el.valueAsNumber")
    assert 45 <= held <= 55
    channels = list(stored.active.channels)
    channels[1] = replace(channels[1], volume=0.2)
    view.render(replace(stored, active=replace(stored.active, channels=tuple(channels))))
    assert browser.element(slider, "el.valueAsNumber") == held
    qtbot.mouseMove(target, QPoint(x, y + 1))
    qtbot.waitUntil(lambda: recorder.calls[-1] == ("volume", 1, 1.0))
    qtbot.mouseRelease(target, Qt.LeftButton, pos=QPoint(x, y + 1))
    browser.expect(slider, "el.valueAsNumber", 20)
    qtbot.mouseClick(target, Qt.LeftButton, pos=QPoint(x, y + height - 1))
    qtbot.waitUntil(lambda: recorder.calls[-1] == ("volume", 1, 0.0))


def test_waiting_application_channel_has_no_status_label(qtbot, stage_browser):
    from application.audio.models import ChannelAudioUpdate

    view = StageView(CallbackRecorder().callbacks())
    qtbot.addWidget(view.widget)
    stored = make_stored_configuration()
    update = ChannelAudioUpdate(2, .4, False, "unavailable", None, False)
    view.render(stored, (update,))
    view.widget.show()
    page = stage_browser(view.widget)
    status = '.strip[data-index="2"] .availability'
    page.expect(status, "el.textContent", "Временно недоступно")

    view.render(stored, (replace(update, availability="waiting"),))
    page.expect(status, "el.textContent", "")
    page.expect(status, "getComputedStyle(el).display", "none")


def test_preset_uses_device_names_before_next_audio_poll(qtbot, stage_browser):
    from application.audio.models import ChannelAudioUpdate

    view = StageView(CallbackRecorder().callbacks())
    qtbot.addWidget(view.widget)
    stored = make_stored_configuration()
    view.render(stored, (ChannelAudioUpdate(1, .65, True, "active", "Динамики USB", False),
                         ChannelAudioUpdate(3, .8, False, "active", "Студийный USB", False)))
    view.widget.show()
    page = stage_browser(view.widget)
    page.expect(".strip:nth-child(2) h3", "el.textContent", "Динамики USB")
    free, master, program, mic = stored.active.channels
    panel = replace(stored.active, channels=(mic, program, free, master))
    view.render(replace(stored, active=panel, baseline=panel,
                        presets=(PresetConfig("Эфир", panel), None, None, None), active_preset_slot=1))
    page.expect(".strip:first-child h3", "el.textContent", "Студийный USB")
    page.expect(".strip:last-child h3", "el.textContent", "Динамики USB")
    page.expect(".strip:last-child output", "el.textContent", "65")
    page.expect(".preset.chosen .active-mark", "el.textContent", "Активен")
    page.expect(".preset.chosen .status-dot", "el.getClientRects().length > 0 && getComputedStyle(el).backgroundColor", "rgb(169, 233, 90)")
    assert page.evaluate("Array.from(document.querySelectorAll('.preset .status-dot')).filter(el => el.getClientRects().length).length") == 1
