from dataclasses import replace

import pytest
from types import SimpleNamespace

from application.audio.models import ChannelAudioUpdate
from application.configuration.models import PresetConfig
from application.desktop.fl_studio_settings import FlStudioSettings
from application.fl_studio import FlStudioMode
from panel.host.connection import PanelConnectionStatus
from panel.host.events import MutePressed, PresetPressed
from panel.host.protocol import PanelState
from panel.host.session import PanelSample
from test_app_controller import ControllerContext


def sample(raw, *, initial=False, events=()):
    return PanelSample(PanelState((raw, 0, 0, 0), 0), events, initial)


def connected_context(tmp_path, target=0.5):
    context = ControllerContext(tmp_path)
    context.controller.set_volume(0, target)
    context.controller.handle_panel_connection_status(PanelConnectionStatus("connected", "test", "Подключено"))
    context.audio.applied.clear()
    return context


def volume(context):
    return context.service.stored_configuration.active.channels[0].volume


def test_fl_studio_mode_routes_physical_input_and_can_return_to_windows(tmp_path):
    messages = []
    output = SimpleNamespace(
        send_control_change=lambda controller, value, channel=0: messages.append((controller, value, channel)),
        close=lambda: None,
    )
    mode = FlStudioMode(lambda: None, lambda _name: output, lambda *_: SimpleNamespace(
        read=lambda: ((1, 0),), close=lambda: None,
    ))
    context = ControllerContext(tmp_path, fl_studio=mode)
    controller = context.controller
    controller.handle_panel_connection_status(PanelConnectionStatus("connected", "test", "Подключено"))
    controller.handle_panel_sample(sample(0, initial=True))
    before = context.service.stored_configuration
    controller.set_fl_studio_enabled(True)
    controller.handle_panel_sample(sample(1023, events=(MutePressed(0),)))
    assert messages == [(33, track, 0) for track in range(1, 5)] + [(1, 127, 3), (1, 127, 4)]
    assert context.service.stored_configuration == before

    controller.set_fl_studio_enabled(False)
    controller.handle_panel_sample(sample(1023, events=(MutePressed(0),)))
    assert context.service.stored_configuration.active.channels[0].muted
    assert len(messages) == 6


def test_fl_studio_mode_is_restored_even_when_midi_port_is_missing(tmp_path):
    settings_path = tmp_path / "fl_studio.ini"
    output = SimpleNamespace(send_control_change=lambda *_: None, close=lambda: None)
    input_port = SimpleNamespace(read=lambda: (), close=lambda: None)
    mode = FlStudioMode(lambda: None, lambda _: output, lambda *_: input_port)
    context = ControllerContext(tmp_path, fl_studio=mode, fl_studio_settings=FlStudioSettings(settings_path))
    context.controller.set_fl_studio_enabled(True)
    mode.close()

    def missing_port(_):
        raise OSError("Порт MIDI недоступен")

    restored = FlStudioMode(lambda: None, missing_port)
    context = ControllerContext(
        tmp_path, fl_studio=restored, fl_studio_settings=FlStudioSettings(settings_path),
    )
    context.controller.start(background=True, draft_available=False)
    assert restored.enabled
    assert not restored.midi_ready
    assert restored.error == "Порт MIDI недоступен"

    context.controller.set_fl_studio_enabled(False)
    assert not FlStudioSettings(settings_path).enabled()


def test_initial_state_and_motion_before_pickup_do_not_apply_audio(tmp_path):
    context = connected_context(tmp_path, 0.7)
    context.controller.handle_panel_sample(sample(0, initial=True))
    context.controller.handle_panel_sample(sample(400))
    assert volume(context) == 0.7
    assert context.audio.applied == []
    context.controller.handle_panel_sample(sample(700))
    assert volume(context) == pytest.approx(700 / 1023)
    assert len(context.audio.applied) == 1


def test_mute_does_not_reset_pickup_or_get_cleared_by_motion(tmp_path):
    context = connected_context(tmp_path)
    context.controller.handle_panel_sample(sample(512, initial=True))
    context.controller.handle_panel_sample(sample(600, events=(MutePressed(0),)))
    assert context.service.stored_configuration.active.channels[0].muted
    assert context.audio.fader_batches_ended == 1
    assert context.audio.coalesced == [context.audio.applied[0]]
    assert not context.audio.coalesced[0].channels[0].muted
    context.controller.handle_panel_sample(sample(200))
    assert volume(context) == pytest.approx(200 / 1023)
    assert context.service.stored_configuration.active.channels[0].muted


def test_new_preset_is_not_overwritten_by_earlier_motion_in_same_batch(tmp_path):
    context = connected_context(tmp_path)
    first = context.service.stored_configuration.active
    second = replace(first, channels=(replace(first.channels[0], volume=0.2), *first.channels[1:]))
    context.service.save_active_to_preset(1, "Первый")
    context.service.save_active_to_preset(4, "Четвёртый")
    context.controller.load_preset(0)
    context.service.replace_preset(4, PresetConfig("Четвёртый", second))
    context.controller.handle_panel_sample(sample(512, initial=True))
    context.controller.handle_panel_sample(sample(600))
    context.controller.handle_panel_sample(sample(600, events=(PresetPressed(3),)))
    assert volume(context) == 0.2
    context.controller.handle_panel_sample(sample(550))
    assert volume(context) == 0.2
    context.controller.handle_panel_sample(sample(210))
    assert volume(context) == pytest.approx(210 / 1023)
    assert context.service.stored_configuration.presets[0].panel.channels[0].volume == pytest.approx(600 / 1023)


def test_manual_and_external_volume_changes_rearm_pickup(tmp_path):
    context = connected_context(tmp_path)
    context.controller.handle_panel_sample(sample(512, initial=True))
    context.controller.handle_panel_sample(sample(600))
    context.controller.set_volume(0, 0.2)
    context.controller.handle_panel_sample(sample(500))
    assert volume(context) == 0.2
    context.controller.handle_panel_sample(sample(210))
    assert volume(context) == pytest.approx(210 / 1023)
    revision = context.audio.revision
    context.controller.handle_audio_updates((ChannelAudioUpdate(0, 0.8, False, "active", None, True, revision=revision),))
    context.controller.handle_panel_sample(sample(400))
    assert volume(context) == 0.8
    context.controller.handle_panel_sample(sample(810))
    assert volume(context) == pytest.approx(810 / 1023)


def test_channel_assignment_and_reconnect_require_new_pickup(tmp_path):
    context = connected_context(tmp_path)
    context.controller.handle_panel_sample(sample(512, initial=True))
    context.controller.handle_panel_sample(sample(600))
    context.controller.set_channel(0, "microphone")
    context.controller.set_volume(0, 0.2)
    context.controller.handle_panel_sample(sample(550))
    assert volume(context) == 0.2
    context.controller.handle_panel_connection_status(PanelConnectionStatus())
    context.controller.handle_panel_connection_status(PanelConnectionStatus("connected", "test", "Подключено"))
    context.controller.handle_panel_sample(sample(100, initial=True))
    assert volume(context) == 0.2
    context.controller.handle_panel_sample(sample(205))
    assert volume(context) == pytest.approx(205 / 1023)


def test_failed_draft_write_keeps_volume_and_rearms_pickup(tmp_path):
    context = connected_context(tmp_path)
    context.controller.handle_panel_sample(sample(512, initial=True))
    context.repository.fail_draft_save = True
    context.controller.handle_panel_sample(sample(700))
    assert volume(context) == 0.5
    assert context.dialogs.errors
    context.repository.fail_draft_save = False
    context.controller.handle_panel_sample(sample(650))
    assert volume(context) == 0.5
    context.controller.handle_panel_sample(sample(510))
    assert volume(context) == pytest.approx(510 / 1023)



def test_ordered_protocol_batch_cannot_pick_up_new_preset_using_old_motion(tmp_path):
    from panel.host.protocol import Hello, encode_message
    from panel.host.session import PanelSession
    context = connected_context(tmp_path)
    panel = context.service.stored_configuration.active
    context.service.save_active_to_preset(1, "Первый")
    context.service.save_active_to_preset(4, "Четвёртый")
    context.controller.load_preset(0)
    other = replace(panel, channels=(replace(panel.channels[0], volume=0.7), *panel.channels[1:]))
    context.service.replace_preset(4, PresetConfig("Четвёртый", other))
    session = PanelSession(lambda data: len(data))
    session.start(0)
    session.receive(encode_message(Hello()), 0)
    result = session.receive(
        b"STATE 512 0 0 0 0000\nSTATE 800 0 0 0 0000\n"
        b"STATE 800 0 0 0 8000\nSTATE 790 0 0 0 0000\n", 1
    )
    assert [sample.is_initial for sample in result.samples] == [True, False, False, False]
    for item in result.samples:
        context.controller.handle_panel_sample(item)
    assert volume(context) == 0.7
    assert context.service.stored_configuration.presets[0].panel.channels[0].volume == pytest.approx(800 / 1023)
    context.controller.handle_panel_sample(sample(710))
    assert volume(context) == pytest.approx(710 / 1023)


def test_samples_after_disconnect_are_ignored(tmp_path):
    context = connected_context(tmp_path)
    context.controller.handle_panel_sample(sample(512, initial=True))
    context.controller.handle_panel_connection_status(PanelConnectionStatus())
    context.controller.handle_panel_sample(sample(800, events=(MutePressed(0),)))
    assert volume(context) == 0.5
    assert not context.service.stored_configuration.active.channels[0].muted
