from dataclasses import replace

from application.configuration.defaults import create_default_stored_configuration
from application.configuration.models import PresetConfig, SoundButtonConfig
from panel.host.lighting import FlStudioPalette, LightingPalette, LightingSettings, RgbColor, SlotLighting
from panel.host.lighting_frame import build_lighting_frame


def test_frame_uses_active_slot_palette_and_common_brightness():
    stored = create_default_stored_configuration()
    stored = replace(stored, presets=(
        PresetConfig("Первый", stored.active), PresetConfig("Второй", stored.active), None, None,
    ))
    custom = SlotLighting(LightingPalette(perimeter=RgbColor(100, 40, 20), fader_pickup=RgbColor(32, 64, 96)))
    settings = LightingSettings(brightness=0.25).with_slot(1, custom)
    for slot, expected in ((None, settings.perimeter.to_rgb(0.25)), (1, (25, 10, 5)),
                           (2, settings.perimeter.to_rgb(0.25))):
        frame = build_lighting_frame(
            replace(stored, active_preset_slot=slot), settings, connected=True, waiting_faders=frozenset({0}),
        )
        assert frame.perimeter == (expected,) * 8
        assert frame.buttons[8] == ((8, 16, 24) if slot == 1 else settings.fader_pickup.to_rgb(0.25))


def test_fl_studio_frame_uses_its_own_palette():
    stored = create_default_stored_configuration()
    palette = FlStudioPalette(
        fl_loop_ready=RgbColor(8, 16, 24), fl_loop_selected=RgbColor(32, 40, 48),
        fl_channel_active=RgbColor(56, 64, 72), fl_track_active=RgbColor(80, 88, 96),
        fl_channel_muted=RgbColor(64, 0, 0), fl_fader_pickup=RgbColor(80, 40, 0),
        fl_perimeter=RgbColor(104, 112, 120),
    )
    settings = LightingSettings(brightness=0.25, fl_studio=palette)
    frame = build_lighting_frame(
        stored, settings, connected=True, fl_studio_enabled=True, selected_loop=1,
        fl_muted_channels=(False, True, True, None), waiting_faders=frozenset({2}),
    )
    assert frame.buttons[:8] == ((2, 4, 6), (8, 10, 12)) + ((2, 4, 6),) * 6
    assert frame.buttons[8:12] == ((14, 16, 18), (16, 0, 0), (20, 10, 0), (0, 0, 0))
    assert frame.buttons[12:] == ((20, 22, 24),) * 4
    pending = build_lighting_frame(
        stored, settings, connected=True, fl_studio_enabled=True,
        fl_muted_channels=(False, None, None, None), fl_pending_mute_colors=((1, 2, 3),) * 4,
    )
    assert pending.buttons[8:12] == ((14, 16, 18), (1, 2, 3), (1, 2, 3), (1, 2, 3))
    assert frame.perimeter == ((26, 28, 30),) * 8
    assert build_lighting_frame(stored, settings, connected=True).perimeter == (settings.perimeter.to_rgb(0.25),) * 8


def test_disconnection_blinks_only_perimeter_at_one_hertz():
    stored = create_default_stored_configuration()
    settings = LightingSettings()
    connected = build_lighting_frame(stored, settings, connected=True)
    for elapsed, level in ((0, 128), (100, 116), (250, 64), (400, 12), (500, 0),
                           (600, 12), (750, 64), (900, 116), (1000, 128)):
        frame = build_lighting_frame(stored, settings, connected=False, elapsed_ms=elapsed)
        assert frame.perimeter == ((level, level, level),) * 8
        assert frame.buttons == connected.buttons
    assert len(connected.buttons) == 16


def test_mute_has_three_configurable_states_and_active_preset_is_highlighted():
    stored = create_default_stored_configuration()
    channels = list(stored.active.channels)
    channels[0] = replace(channels[0], channel_kind="master", muted=False)
    channels[1] = replace(channels[1], channel_kind="microphone", muted=True)
    channels[2] = replace(channels[2], channel_kind="unassigned", muted=False)
    panel = replace(stored.active, channels=tuple(channels))
    stored = replace(stored, active=panel, presets=(PresetConfig("Первый", panel), None, None, PresetConfig("Четвёртый", panel)), active_preset_slot=4)
    settings = LightingSettings(mute_active=RgbColor(10, 0, 0), mute_muted=RgbColor(0, 20, 0),
                                mute_unassigned=RgbColor(0, 0, 30), preset_empty=RgbColor(20, 40, 60))
    frame = build_lighting_frame(stored, settings, connected=True)
    assert frame.buttons[8:11] == ((5, 0, 0), (0, 10, 0), (0, 0, 15))
    assert frame.buttons[12] == settings.preset_saved.to_rgb(0.5)
    assert frame.buttons[13:15] == ((10, 20, 30),) * 2
    assert frame.buttons[15] == settings.preset_active.to_rgb(0.5)


def test_voice_effect_and_sound_states_have_distinct_colors():
    stored = create_default_stored_configuration()
    buttons = (
        SoundButtonConfig(display_name="Эхо", voice_effect="echo"),
        SoundButtonConfig(sound_id="intro.wav", display_name="Заставка"),
        SoundButtonConfig(display_name="Робот", voice_effect="robot"),
        SoundButtonConfig(sound_id="outro.wav", display_name="Финал"),
        *stored.active.sound_buttons[4:],
    )
    stored = replace(stored, active=replace(stored.active, sound_buttons=buttons))
    settings = LightingSettings(
        voice_effect_active=RgbColor(255, 96, 32),
        voice_effect_ready=RgbColor(112, 52, 18),
    )
    frame = build_lighting_frame(
        stored, settings, connected=True, playing_buttons=frozenset({0, 1, 2}),
        active_voice_effect_index=0,
    )
    assert frame.buttons[:5] == (
        settings.voice_effect_active.to_rgb(0.5),
        settings.sound_playing.to_rgb(0.5),
        settings.voice_effect_ready.to_rgb(0.5),
        settings.sound_ready.to_rgb(0.5),
        settings.sound_unassigned.to_rgb(0.5),
    )
