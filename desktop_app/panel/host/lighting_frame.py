"""Расчёт логического кадра подсветки панели."""

from dataclasses import dataclass

from application.configuration.models import StoredConfiguration
from panel.host.lighting import LightingSettings, standby_white_level


@dataclass(frozen=True)
class LightingFrame:
    """Логический порядок: LED1–LED8 и SW1–SW16; не порядок передачи по проводу."""

    perimeter: tuple[tuple[int, int, int], ...]
    buttons: tuple[tuple[int, int, int], ...]


def build_lighting_frame(
    stored: StoredConfiguration,
    settings: LightingSettings,
    *,
    connected: bool,
    elapsed_ms: int = 0,
    playing_buttons: frozenset[int] = frozenset(),
    active_voice_effect_index: int | None = None,
) -> LightingFrame:
    if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, int) or elapsed_ms < 0:
        raise ValueError("Время должно быть целым неотрицательным числом миллисекунд")
    if connected:
        perimeter = settings.perimeter.to_rgb(settings.brightness)
    else:
        level = standby_white_level(round(255 * settings.brightness), elapsed_ms)
        perimeter = (level, level, level)
    colors = []
    for index, sound in enumerate(stored.active.sound_buttons):
        if not sound.assigned:
            colors.append(settings.sound_unassigned)
        elif sound.voice_effect is not None:
            colors.append(
                settings.voice_effect_active if index == active_voice_effect_index else settings.voice_effect_ready
            )
        elif index in playing_buttons:
            colors.append(settings.sound_playing)
        else:
            colors.append(settings.sound_ready)
    for channel in stored.active.channels:
        if channel.channel_kind == "unassigned":
            colors.append(settings.mute_unassigned)
        else:
            colors.append(settings.mute_muted if channel.muted else settings.mute_active)
    for slot, preset in enumerate(stored.presets, 1):
        if preset is None:
            colors.append(settings.preset_empty)
        else:
            colors.append(settings.preset_active if stored.active_preset_slot == slot else settings.preset_saved)
    return LightingFrame(
        perimeter=(perimeter,) * 8,
        buttons=tuple(color.to_rgb(settings.brightness) for color in colors),
    )
