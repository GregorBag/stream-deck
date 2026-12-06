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
    waiting_faders: frozenset[int] = frozenset(),
    fl_studio_enabled: bool = False,
    selected_loop: int | None = None,
    fl_muted_channels: tuple[bool | None, ...] = (None,) * 4,
    fl_pending_mute_colors: tuple[tuple[int, int, int], ...] = ((0, 0, 0),) * 4,
) -> LightingFrame:
    if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, int) or elapsed_ms < 0:
        raise ValueError("Время должно быть целым неотрицательным числом миллисекунд")
    palette = settings.palette_for(stored.active_preset_slot)
    if connected:
        perimeter_color = settings.fl_studio.fl_perimeter if fl_studio_enabled else palette.perimeter
        perimeter = perimeter_color.to_rgb(settings.brightness)
    else:
        level = standby_white_level(round(255 * settings.brightness), elapsed_ms)
        perimeter = (level, level, level)
    if fl_studio_enabled:
        fl_palette = settings.fl_studio
        loop_colors = tuple(
            (fl_palette.fl_loop_selected if index == selected_loop else fl_palette.fl_loop_ready)
            .to_rgb(settings.brightness)
            for index in range(8)
        )
        mute_colors = []
        for index, muted in enumerate(fl_muted_channels):
            if connected and index in waiting_faders:
                color = fl_palette.fl_fader_pickup
            elif muted is not None:
                color = fl_palette.fl_channel_muted if muted else fl_palette.fl_channel_active
            else:
                mute_colors.append(fl_pending_mute_colors[index])
                continue
            mute_colors.append(color.to_rgb(settings.brightness))
        track_colors = (fl_palette.fl_track_active.to_rgb(settings.brightness),) * 4
        return LightingFrame(
            perimeter=(perimeter,) * 8,
            buttons=loop_colors + tuple(mute_colors) + track_colors,
        )
    colors = []
    for index, sound in enumerate(stored.active.sound_buttons):
        if not sound.assigned:
            colors.append(palette.sound_unassigned)
        elif sound.voice_effect is not None:
            colors.append(
                palette.voice_effect_active if index == active_voice_effect_index else palette.voice_effect_ready
            )
        elif index in playing_buttons:
            colors.append(palette.sound_playing)
        else:
            colors.append(palette.sound_ready)
    for index, channel in enumerate(stored.active.channels):
        if channel.channel_kind == "unassigned":
            colors.append(palette.mute_unassigned)
        elif connected and index in waiting_faders:
            colors.append(palette.fader_pickup)
        else:
            colors.append(palette.mute_muted if channel.muted else palette.mute_active)
    for slot, preset in enumerate(stored.presets, 1):
        if preset is None:
            colors.append(palette.preset_empty)
        else:
            colors.append(palette.preset_active if stored.active_preset_slot == slot else palette.preset_saved)
    return LightingFrame(
        perimeter=(perimeter,) * 8,
        buttons=tuple(color.to_rgb(settings.brightness) for color in colors),
    )
