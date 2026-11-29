import pytest

from panel.host.fader_pickup import FaderPickup


def test_initial_position_does_not_change_target_and_reports_direction():
    pickup = FaderPickup()
    assert pickup.update(0.1, 0.7) is None
    assert pickup.direction(0.7) == "up"
    assert pickup.update(0.4, 0.7) is None
    assert pickup.update(0.69, 0.7) == 0.69
    assert pickup.direction(0.69) is None
    assert pickup.update(0.3, 0.69) == 0.3


@pytest.mark.parametrize("before, after, target", ((0.2, 0.8, 0.5), (0.8, 0.2, 0.5)))
def test_fast_motion_crossing_target_is_captured(before, after, target):
    pickup = FaderPickup()
    assert pickup.update(before, target) is None
    assert pickup.update(after, target) == after


@pytest.mark.parametrize("value", (0.48, 0.52))
def test_two_percent_tolerance_is_inclusive(value):
    pickup = FaderPickup()
    pickup.update(0 if value < 0.5 else 1, 0.5)
    assert pickup.update(value, 0.5) == value


def test_just_outside_tolerance_does_not_capture():
    pickup = FaderPickup()
    pickup.update(0, 0.5)
    assert pickup.update(0.4799, 0.5) is None


def test_rearming_keeps_position_but_requires_new_target():
    pickup = FaderPickup()
    pickup.update(0.5, 0.5)
    assert pickup.update(0.6, 0.5) == 0.6
    pickup.arm()
    assert pickup.direction(0.2) == "down"
    assert pickup.update(0.5, 0.2) is None
    assert pickup.update(0.21, 0.2) == 0.21


def test_reset_discards_previous_connection_position():
    pickup = FaderPickup()
    pickup.update(0.9, 0.5)
    pickup.reset()
    assert pickup.update(0.1, 0.5) is None
    assert pickup.update(0.2, 0.5) is None


def test_observation_during_pause_requires_new_pickup():
    pickup = FaderPickup()
    pickup.update(0.5, 0.5)
    pickup.observe(0.1)
    assert pickup.update(0.2, 0.5) is None
    assert pickup.update(0.49, 0.5) == 0.49


def test_unchanged_samples_never_change_volume_after_rearming():
    pickup = FaderPickup()
    pickup.update(0.5, 0.5)
    pickup.arm()
    assert pickup.update(0.5, 0.8) is None
    assert pickup.update(0.5, 0.8) is None


def test_initial_position_in_tolerance_preserves_preset_until_motion():
    pickup = FaderPickup()
    assert pickup.update(0.49, 0.5) is None
    assert pickup.update(0.49, 0.5) is None
    assert pickup.update(0.4, 0.5) == 0.4


@pytest.mark.parametrize("value", (-1, 2, True, float("nan"), float("inf")))
def test_invalid_positions_are_rejected(value):
    pickup = FaderPickup()
    with pytest.raises(ValueError):
        pickup.update(value, 0.5)
    with pytest.raises(ValueError):
        pickup.update(0.5, value)
