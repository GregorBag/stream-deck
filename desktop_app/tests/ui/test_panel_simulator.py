from PySide6.QtCore import Qt
import pytest
from pytestqt.qtbot import QtBot

from application.configuration.models import (
    MixerChannelConfig,
    PanelConfiguration,
    SoundButtonConfig,
)
from panel.host.events import (
    MutePressed,
    PanelEvent,
    PanelPauseChanged,
    PresetPressed,
    SliderChanged,
    SoundPressed,
)
from application.desktop.ui.panel_simulator import PanelSimulator


def make_panel() -> PanelConfiguration:
    return PanelConfiguration(
        channels=(
            MixerChannelConfig("master", 0.6, False),
            MixerChannelConfig("unassigned", 0.0, False),
            MixerChannelConfig("microphone", 0.4, True),
            MixerChannelConfig("unassigned", 0.0, False),
        ),
        sound_buttons=(
            SoundButtonConfig("intro.mp3", "Заставка"),
            *(SoundButtonConfig() for _ in range(7)),
        ),
    )


@pytest.mark.parametrize("width,height", [(1280, 845), (880, 515)])
def test_board_layout_and_actions(qtbot, stage_browser, width, height):
    events = []
    sim = PanelSimulator(events.append)
    qtbot.addWidget(sim.widget)
    sim.render(make_panel())
    sim.widget.resize(width, height)
    sim.show()
    page = stage_browser(sim.widget)
    assert page.evaluate("Array.from(document.querySelectorAll('.pad'), p => +p.dataset.index)") == [6,1,4,3,2,5,0,7]
    assert page.evaluate("Array.from(document.querySelectorAll('.pad small'), e => e.textContent)") == [f"Кнопка {n}" for n in (4, 5, 3, 6, 2, 7, 1, 8)]
    assert page.evaluate("document.querySelectorAll('.strip').length") == 4
    assert page.evaluate("document.querySelectorAll('.preset').length") == 4
    assert page.evaluate("channels.getBoundingClientRect().right < presets.getBoundingClientRect().left")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth && document.documentElement.scrollHeight <= innerHeight")
    page.expect(".strip input", "el.valueAsNumber", 60)
    page.expect(".strip:nth-child(2) input", "el.disabled", True)
    page.expect(".pad[data-index='0'] strong", "el.textContent", "Заставка")
    page.expect(".pad[data-index='1']", "el.disabled", True)
    assert not events
    page.change(".strip input", 25, "input")
    for selector in [".mute", ".pad[data-index='0']", ".preset:last-child", "#pause"]:
        page.click(selector)
    qtbot.waitUntil(lambda: events == [SliderChanged(0, .25), MutePressed(0), SoundPressed(0), PresetPressed(3), PanelPauseChanged(True)])
    page.expect("#status", "el.textContent", "Кнопка 1 нажата")
    assert page.evaluate("Array.from(document.querySelectorAll('main input, main button')).every(el => el.disabled)")
    page.click("#pause")
    page.expect(".mute", "el.disabled", False)
    qtbot.waitUntil(lambda: events[-1] == PanelPauseChanged(False))


def test_physical_mode_preserves_position_across_configuration_renders(qtbot, stage_browser):
    from panel.host.protocol import PanelState
    from dataclasses import replace
    events = []
    sim = PanelSimulator(events.append)
    qtbot.addWidget(sim.widget)
    sim.set_physical_mode(True)
    sim.set_physical_state(PanelState((409, 0, 0, 0), 0))
    panel = make_panel()
    sim.render(replace(panel, channels=(replace(panel.channels[0], volume=.7), *panel.channels[1:])))
    sim.set_fader_pickup((True, False, False, False))
    sim.show()
    page = stage_browser(sim.widget)
    page.expect(".strip input", "el.valueAsNumber", 40)
    page.expect(".strip output", "el.textContent", "70")
    page.expect(".target", "el.hidden", False)
    assert "Подхват" not in page.evaluate("document.body.innerText")
    sim.set_physical_mode(False)
    page.expect(".strip input", "el.valueAsNumber", 70)
    assert not events
