"""Подхват физического ползунка без изменения заданной громкости до захвата."""

from dataclasses import dataclass
import math
from typing import Literal


PICKUP_TOLERANCE = 0.02


@dataclass(frozen=True)
class FaderPickupStatus:
    direction: Literal["up", "down"]
    position: float


def _near(value: float, target: float) -> bool:
    return abs(value - target) <= PICKUP_TOLERANCE + 1e-12


def _require_position(value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Положение должно быть конечным числом от 0 до 1")


class FaderPickup:
    def __init__(self) -> None:
        self._previous: float | None = None
        self._captured = False

    def reset(self) -> None:
        self._previous = None
        self._captured = False

    def arm(self) -> None:
        self._captured = False

    def observe(self, value: float) -> None:
        _require_position(value)
        self._previous = value
        self._captured = False

    def direction(self, target: float) -> Literal["up", "down"] | None:
        status = self.pending(target)
        return status.direction if status is not None else None

    def pending(self, target: float) -> FaderPickupStatus | None:
        _require_position(target)
        position = self._previous
        if self._captured or position is None or _near(position, target):
            return None
        return FaderPickupStatus("up" if position < target else "down", position)

    def update(self, value: float, target: float) -> float | None:
        _require_position(value)
        _require_position(target)
        previous = self._previous
        self._previous = value
        if previous is None:
            self._captured = _near(value, target)
            return None
        if value == previous:
            return None
        if not self._captured:
            reached = _near(value, target) or _near(previous, target)
            crossed = min(previous, value) <= target <= max(previous, value)
            if not reached and not crossed:
                return None
            self._captured = True
        return value
