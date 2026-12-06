"""Цвета физической панели и расчёт RGB с ограничением яркости."""

from dataclasses import dataclass, replace
import json
import math
import os
from pathlib import Path
import shutil
import tempfile

from application.configuration.models import PRESET_COUNT


@dataclass(frozen=True)
class RgbColor:
    red: int
    green: int
    blue: int

    def __post_init__(self) -> None:
        for value in (self.red, self.green, self.blue):
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255:
                raise ValueError("Компоненты RGB должны быть целыми числами от 0 до 255")

    @classmethod
    def parse(cls, text: str) -> "RgbColor":
        if not isinstance(text, str) or len(text) != 7 or not text.startswith("#"):
            raise ValueError("Введите RGB в формате #RRGGBB")
        if any(char not in "0123456789abcdefABCDEF" for char in text[1:]):
            raise ValueError("Введите RGB в формате #RRGGBB")
        return cls(*(int(text[index:index + 2], 16) for index in (1, 3, 5)))

    def to_hex(self) -> str:
        return f"#{self.red:02X}{self.green:02X}{self.blue:02X}"

    def to_rgb(self, brightness: float) -> tuple[int, int, int]:
        _validate_brightness(brightness)
        scale = brightness
        return tuple(round(value * scale) for value in (self.red, self.green, self.blue))


def standby_white_level(maximum: int, elapsed_ms: int) -> int:
    phase_ms = elapsed_ms % 1000 // 10 * 10
    angle = math.tau * phase_ms / 1000
    return int(maximum * (1 + math.cos(angle)) * 0.5 + 0.5)


def _validate_brightness(value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Яркость должна быть от 0 до 100%")


# Имена соответствуют настройкам, подписи используются в окне приложения.
COLOR_LABELS = {
    "sound_ready": "Звуковая кнопка — настроена",
    "sound_playing": "Звуковая кнопка — воспроизводится",
    "sound_unassigned": "Звуковая кнопка — не назначена",
    "voice_effect_active": "Голосовой эффект — активен",
    "voice_effect_ready": "Голосовой эффект — не активен",
    "mute_active": "Mute — канал активен",
    "mute_muted": "Mute — канал заглушён",
    "mute_unassigned": "Mute — канал не активен",
    "fader_pickup": "Состояние канала — ползунок не совпадает",
    "preset_active": "Пресет — активен",
    "preset_saved": "Пресет — сохранён",
    "preset_empty": "Пресет — пустой",
    "perimeter": "Подсветка периметра",
}

FL_STUDIO_COLOR_LABELS = {
    "fl_loop_ready": "Луп — доступен",
    "fl_loop_selected": "Луп — выбран",
    "fl_track_active": "Дорожка — активна",
    "fl_channel_active": "Состояние канала — активен",
    "fl_channel_muted": "Состояние канала — заглушён",
    "fl_fader_pickup": "Состояние канала — ползунок не совпадает",
    "fl_perimeter": "Периметр FL Studio",
}


@dataclass(frozen=True, kw_only=True)
class FlStudioPalette:
    fl_loop_ready: RgbColor = RgbColor(22, 85, 96)
    fl_loop_selected: RgbColor = RgbColor(57, 217, 244)
    fl_track_active: RgbColor = RgbColor(40, 27, 64)
    fl_channel_active: RgbColor = RgbColor(0, 255, 0)
    fl_channel_muted: RgbColor = RgbColor(255, 0, 0)
    fl_fader_pickup: RgbColor = RgbColor(255, 215, 0)
    fl_perimeter: RgbColor = RgbColor(161, 106, 255)

    def __post_init__(self) -> None:
        for name, color in self.colors().items():
            if not isinstance(color, RgbColor):
                raise ValueError(f"{name}: требуется цвет RGB")

    def colors(self) -> dict[str, RgbColor]:
        return {name: getattr(self, name) for name in FL_STUDIO_COLOR_LABELS}


@dataclass(frozen=True, kw_only=True)
class LightingPalette:
    sound_ready: RgbColor = RgbColor(22, 85, 96)
    sound_playing: RgbColor = RgbColor(57, 217, 244)
    sound_unassigned: RgbColor = RgbColor(0, 0, 0)
    mute_active: RgbColor = RgbColor(0, 255, 0)
    mute_muted: RgbColor = RgbColor(255, 0, 0)
    mute_unassigned: RgbColor = RgbColor(0, 0, 0)
    fader_pickup: RgbColor = RgbColor(255, 215, 0)
    preset_active: RgbColor = RgbColor(161, 106, 255)
    preset_saved: RgbColor = RgbColor(40, 27, 64)
    preset_empty: RgbColor = RgbColor(0, 0, 0)
    perimeter: RgbColor = RgbColor(161, 106, 255)
    voice_effect_active: RgbColor = RgbColor(255, 176, 64)
    voice_effect_ready: RgbColor = RgbColor(112, 73, 30)

    def __post_init__(self) -> None:
        for name in COLOR_LABELS:
            if not isinstance(getattr(self, name), RgbColor):
                raise ValueError(f"{name}: требуется цвет RGB")

    def colors(self) -> dict[str, RgbColor]:
        return {name: getattr(self, name) for name in COLOR_LABELS}


@dataclass(frozen=True)
class SlotLighting:
    palette: LightingPalette
    use_common: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.palette, LightingPalette) or type(self.use_common) is not bool:
            raise ValueError("Некорректная палитра слота пресета")


@dataclass(frozen=True)
class LightingSettings(LightingPalette):
    brightness: float = 0.5
    slots: tuple[SlotLighting | None, ...] = (None,) * PRESET_COUNT
    fl_studio: FlStudioPalette = FlStudioPalette()

    def __post_init__(self) -> None:
        super().__post_init__()
        _validate_brightness(self.brightness)
        if not isinstance(self.fl_studio, FlStudioPalette):
            raise ValueError("Ожидалась палитра FL Studio")
        if not isinstance(self.slots, tuple) or len(self.slots) != PRESET_COUNT or any(
            slot is not None and not isinstance(slot, SlotLighting) for slot in self.slots
        ):
            raise ValueError(f"Ожидались настройки для {PRESET_COUNT} слотов пресетов")

    def palette_for(self, slot: int | None) -> LightingPalette:
        custom = self.slots[slot - 1] if slot is not None else None
        return custom.palette if custom is not None and not custom.use_common else self

    def with_slot(self, slot: int, lighting: SlotLighting) -> "LightingSettings":
        slots = list(self.slots)
        slots[slot - 1] = lighting
        return replace(self, slots=tuple(slots))


def _decode_colors(data: dict, labels: dict[str, str] = COLOR_LABELS) -> dict[str, RgbColor]:
    return {name: RgbColor.parse(data[name]) for name in labels if name in data}


def _decode_slot(data: object) -> SlotLighting | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("Ожидалась палитра слота пресета")
    return SlotLighting(LightingPalette(**_decode_colors(data)), data.get("use_common", False))


class LightingSettingsRepository:
    """Сохраняет подсветку отдельно от аудионастроек и пресетов."""

    def __init__(self, path: Path):
        self._path = Path(path)
        self._corrupt = False

    def load(self) -> LightingSettings:
        if not self._path.exists():
            return LightingSettings()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data.get("schema_version") != 1:
                raise ValueError("Ожидались настройки подсветки версии 1")
            values = _decode_colors(data)
            if "brightness" in data:
                values["brightness"] = data["brightness"]
            if "fl_studio" in data:
                palette = data["fl_studio"]
                if not isinstance(palette, dict):
                    raise ValueError("Ожидалась палитра FL Studio")
                colors = _decode_colors(palette, FL_STUDIO_COLOR_LABELS)
                for previous_name, name in (("fl_track_launch", "fl_track_active"),
                                            ("fl_track_mute", "fl_channel_muted")):
                    if name not in colors and previous_name in palette:
                        colors[name] = RgbColor.parse(palette[previous_name])
                values["fl_studio"] = FlStudioPalette(**colors)
            if "slots" in data:
                if not isinstance(data["slots"], list) or len(data["slots"]) != PRESET_COUNT:
                    raise ValueError(f"Ожидались настройки для {PRESET_COUNT} слотов пресетов")
                values["slots"] = tuple(_decode_slot(slot) for slot in data["slots"])
            return LightingSettings(**values)
        except (ValueError, TypeError) as error:
            self._corrupt = True
            raise ValueError(f"{self._path.name}: {error}") from error

    def save(self, settings: LightingSettings) -> None:
        if not isinstance(settings, LightingSettings):
            raise ValueError("Ожидались LightingSettings")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if self._corrupt and self._path.exists():
            backup = self._path.with_name(f"{self._path.name}.corrupt")
            suffix = 1
            while backup.exists():
                backup = self._path.with_name(f"{self._path.name}.corrupt.{suffix}")
                suffix += 1
            shutil.copy2(self._path, backup)
            self._corrupt = False
        data = {"schema_version": 1, "brightness": settings.brightness}
        data.update({name: color.to_hex() for name, color in settings.colors().items()})
        data["fl_studio"] = {name: color.to_hex() for name, color in settings.fl_studio.colors().items()}
        data["slots"] = [
            None if slot is None else {
                "use_common": slot.use_common,
                **{name: color.to_hex() for name, color in slot.palette.colors().items()},
            }
            for slot in settings.slots
        ]
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._path.parent, delete=False) as output:
                temporary_path = Path(output.name)
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_path, self._path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
