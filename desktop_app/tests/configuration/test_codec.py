import copy
from dataclasses import replace

import pytest

from application.configuration.codec import (
    decode_panel_configuration,
    decode_stored_configuration,
    encode_panel_configuration,
    encode_stored_configuration,
)
from application.configuration.models import (
    MixerChannelConfig,
    PanelConfiguration,
    PresetConfig,
    SoundButtonConfig,
    StoredConfiguration,
)


def make_panel(volume: float = 0.5) -> PanelConfiguration:
    return PanelConfiguration(
        channels=(
            MixerChannelConfig("master", volume, False, display_name="Система"),
            MixerChannelConfig(
                "application",
                0.7,
                True,
                application_path=r"C:\Apps\Player.exe",
                display_name="Player",
            ),
            MixerChannelConfig("microphone", 0.4, False, display_name="Микрофон"),
            MixerChannelConfig("unassigned", 0.3, True),
        ),
        sound_buttons=(
            SoundButtonConfig("intro.mp3", "Заставка"),
            *(SoundButtonConfig() for _ in range(7)),
        ),
    )


def make_stored_configuration() -> StoredConfiguration:
    active = make_panel(0.8)
    baseline = make_panel(0.5)
    return StoredConfiguration(
        active=active,
        baseline=baseline,
        presets=(PresetConfig("Основной", baseline), None, PresetConfig("Игры", active), PresetConfig("Четвёртый", active)),
    )


def test_stored_configuration_round_trip_preserves_all_fields() -> None:
    stored = make_stored_configuration()

    encoded = encode_stored_configuration(stored)
    decoded = decode_stored_configuration(encoded)

    assert encoded["schema_version"] == 3
    assert decoded == stored


def test_panel_configuration_round_trip_preserves_all_fields() -> None:
    panel = make_panel()

    encoded = encode_panel_configuration(panel)
    decoded = decode_panel_configuration(encoded)

    assert decoded == panel


def test_voice_effect_assignment_round_trips_with_existing_sound_buttons() -> None:
    stored = make_stored_configuration()
    buttons = list(stored.active.sound_buttons)
    buttons[1] = SoundButtonConfig(display_name="Рация", voice_effect="radio")
    panel = replace(stored.active, sound_buttons=tuple(buttons))
    changed = replace(stored, active=panel)

    encoded = encode_stored_configuration(changed)
    assert "voice_effect" not in encoded["active"]["sound_buttons"][0]
    assert "pitch_semitones" not in encoded["active"]["sound_buttons"][1]
    assert decode_stored_configuration(encoded) == changed


def test_voice_pitch_round_trips_in_saved_presets() -> None:
    stored = make_stored_configuration()
    preset = stored.presets[0]
    buttons = list(preset.panel.sound_buttons)
    buttons[1] = SoundButtonConfig(display_name="Без эффекта", voice_effect="pitch", pitch_semitones=12)
    buttons[2] = SoundButtonConfig(display_name="Монстр", voice_effect="monster", pitch_semitones=-2)
    changed = replace(stored, presets=(replace(preset, panel=replace(preset.panel, sound_buttons=tuple(buttons))), *stored.presets[1:]))
    assert decode_stored_configuration(encode_stored_configuration(changed)) == changed


@pytest.mark.parametrize("pitch", (-13, 13, 0.5, True, "3", None))
def test_invalid_voice_pitch_is_rejected(pitch):
    with pytest.raises(ValueError, match="Высота голоса"):
        SoundButtonConfig(display_name="Рация", voice_effect="radio", pitch_semitones=pitch)


@pytest.mark.parametrize("effect", ("anime", "chorus", "telephone", "bass_boost"))
def test_removed_effect_clears_only_its_assignment_when_loading_configuration(effect):
    stored = make_stored_configuration()
    encoded = encode_stored_configuration(stored)
    for panel in (encoded["active"], encoded["baseline"], encoded["presets"][0]["panel"]):
        panel["sound_buttons"][1] = {
            "sound_id": None, "display_name": "Удалённый эффект", "voice_effect": effect,
        }

    decoded = decode_stored_configuration(encoded)

    assert decoded == stored
    assert encode_stored_configuration(decoded) == encode_stored_configuration(stored)
    assert decode_panel_configuration(encoded["active"]) == stored.active


def test_unassigned_channel_round_trip_keeps_schema_version_three() -> None:
    panel = PanelConfiguration(
        channels=(
            MixerChannelConfig("master", 1.0, False),
            MixerChannelConfig("unassigned", 0.0, False),
            MixerChannelConfig("unassigned", 0.0, False),
            MixerChannelConfig("unassigned", 0.0, False),
        ),
        sound_buttons=tuple(SoundButtonConfig() for _ in range(8)),
    )
    stored = StoredConfiguration(
        active=panel,
        baseline=panel,
        presets=(None, None, None, None),
    )

    encoded = encode_stored_configuration(stored)

    assert encoded["schema_version"] == 3
    assert decode_stored_configuration(encoded) == stored


def test_decoder_rejects_unknown_schema_version() -> None:
    encoded = encode_stored_configuration(make_stored_configuration())
    encoded["schema_version"] = 4

    with pytest.raises(ValueError, match="schema_version"):
        decode_stored_configuration(encoded)


def test_decoder_rejects_missing_required_field() -> None:
    encoded = encode_stored_configuration(make_stored_configuration())
    del encoded["active"]

    with pytest.raises(ValueError, match="active"):
        decode_stored_configuration(encoded)


def test_decoder_rejects_invalid_channel_kind() -> None:
    encoded = encode_stored_configuration(make_stored_configuration())
    active = encoded["active"]
    assert isinstance(active, dict)
    channels = active["channels"]
    assert isinstance(channels, list)
    channel = channels[0]
    assert isinstance(channel, dict)
    channel["channel_kind"] = "speakers"

    with pytest.raises(ValueError, match=r"active\.channels\[0\]\.channel_kind"):
        decode_stored_configuration(encoded)


def test_decoder_wraps_model_validation_error() -> None:
    encoded = encode_stored_configuration(make_stored_configuration())
    invalid = copy.deepcopy(encoded)
    active = invalid["active"]
    assert isinstance(active, dict)
    channels = active["channels"]
    assert isinstance(channels, list)
    channel = channels[0]
    assert isinstance(channel, dict)
    channel["volume"] = 2.0

    with pytest.raises(ValueError, match=r"active\.channels\[0\]"):
        decode_stored_configuration(invalid)


def test_decode_rejects_configuration_with_duplicate_targets() -> None:
    encoded = encode_panel_configuration(make_panel())
    channels = encoded["channels"]
    assert isinstance(channels, list)
    duplicate = channels[3]
    assert isinstance(duplicate, dict)
    duplicate["channel_kind"] = "master"

    with pytest.raises(ValueError, match=r"panel: Общая громкость"):
        decode_panel_configuration(encoded)


@pytest.mark.parametrize("occupied", (False, True))
def test_legacy_configuration_adds_empty_fourth_slot_without_changing_data(occupied):
    encoded = encode_stored_configuration(make_stored_configuration())
    encoded["schema_version"] = 1
    encoded["presets"] = encoded["presets"][:3] if occupied else [None] * 3
    original = copy.deepcopy(encoded)

    migrated = decode_stored_configuration(encoded)
    saved = encode_stored_configuration(migrated)

    assert encoded == original
    assert saved["schema_version"] == 3
    assert saved["active"] == original["active"]
    assert saved["baseline"] == original["baseline"]
    assert saved["presets"] == [*original["presets"], None]
    assert decode_stored_configuration(saved) == migrated


@pytest.mark.parametrize("version, count", [(1, 2), (1, 4), (2, 3), (2, 5)])
def test_decoder_rejects_wrong_slot_count_for_schema_version(version, count):
    encoded = encode_stored_configuration(make_stored_configuration())
    encoded["schema_version"] = version
    encoded["presets"] = [None] * count
    with pytest.raises(ValueError):
        decode_stored_configuration(encoded)


@pytest.mark.parametrize("slot", (1, 3, 4))
def test_active_preset_slot_survives_round_trip(slot):
    stored = replace(make_stored_configuration(), active_preset_slot=slot)
    assert decode_stored_configuration(encode_stored_configuration(stored)) == stored


@pytest.mark.parametrize("slot", (0, 5, True, 1.5, 2))
def test_invalid_or_empty_active_slot_is_rejected(slot):
    encoded = encode_stored_configuration(make_stored_configuration())
    encoded["active_preset_slot"] = slot
    with pytest.raises(ValueError):
        decode_stored_configuration(encoded)


def test_version_two_migrates_without_guessing_active_slot():
    encoded = encode_stored_configuration(make_stored_configuration())
    encoded["schema_version"] = 2
    del encoded["active_preset_slot"]
    assert decode_stored_configuration(encoded).active_preset_slot is None
