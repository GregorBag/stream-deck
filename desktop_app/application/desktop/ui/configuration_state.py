"""Состояние конфигурации для настольных представлений."""

from pathlib import PureWindowsPath

from application.audio.models import ChannelAudioUpdate
from application.audio.routing_models import AudioRoutingStatus
from application.configuration.models import StoredConfiguration
from application.desktop.ui.panel_layout import SOUND_BUTTON_NUMBERS
from panel.host.fader_pickup import FaderPickupStatus


def channel_name(channel):
    names = {"unassigned": "Не назначен", "master": "Общая громкость", "microphone": "Микрофон"}
    return channel.display_name or (PureWindowsPath(channel.application_path).stem if channel.application_path else names.get(channel.channel_kind, "Программа"))


def configuration_state(
    stored: StoredConfiguration,
    audio_states: tuple[ChannelAudioUpdate, ...],
    pending_pickups: dict[int, FaderPickupStatus] | None = None,
) -> dict:
    states = {state.channel_index: state for state in audio_states}
    pending_pickups = pending_pickups or {}
    channels = []
    for index, channel in enumerate(stored.active.channels):
        name = channel_name(channel)
        state = states.get(index)
        if state is not None and state.display_name is not None:
            name = state.display_name
        unavailable = state is not None and state.availability == "unavailable"
        base_icon = "microphone" if channel.channel_kind == "microphone" else "speaker"
        pickup = pending_pickups.get(index)
        channels.append({
            "index": index, "name": name, "kind": channel.channel_kind,
            "volume": round(channel.volume * 100), "muted": channel.muted,
            "pickup": {"direction": pickup.direction, "position": round(pickup.position * 100)} if pickup else None,
            "assigned": channel.channel_kind != "unassigned",
            "application_enabled": channel.channel_kind == "application",
            "availability_text": "Временно недоступно" if unavailable else "",
            "accent": "#f448bd",
            "icon_name": f"{base_icon}_muted" if channel.muted else base_icon,
        })
    sounds = [
        {"index": index, "number": SOUND_BUTTON_NUMBERS[index],
         "name": "Смена тона" if sound.voice_effect == "pitch" else sound.display_name or "Пусто",
         "assigned": sound.assigned, "voice_effect": sound.voice_effect is not None, "accent": "#39d9f4"}
        for index, sound in enumerate(stored.active.sound_buttons)
    ]
    presets = []
    for index, preset in enumerate(stored.presets):
        summary = "Нет сохранённой настройки"
        if preset is not None:
            channel_count = sum(channel.channel_kind != "unassigned" for channel in preset.panel.channels)
            sound_count = sum(sound.sound_id is not None for sound in preset.panel.sound_buttons)
            summary = f"Каналов: {channel_count}\nЗвуков: {sound_count}"
            effect_count = sum(sound.voice_effect is not None for sound in preset.panel.sound_buttons)
            if effect_count:
                summary += f"\nЭффектов голоса: {effect_count}"
        presets.append({"index": index, "name": preset.name if preset else "Пусто", "summary": summary, "assigned": preset is not None, "active": stored.active_preset_slot == index + 1, "accent": "#a16aff"})
    return {"channels": channels, "sounds": sounds, "presets": presets, "active_slot": stored.active_preset_slot}


def microphone_status(state: AudioRoutingStatus) -> str:
    message = "активен" if state.code == "active" else state.message
    prefix = "Виртуальный микрофон"
    if message.casefold().startswith(prefix.casefold()):
        message = message[len(prefix):].lstrip(" :—–-")
    return f"Виртуальный микрофон: {message}"
