"""Проверки фонового выполнения аудиосервиса."""

from collections.abc import Callable
from dataclasses import replace
from threading import Event, Timer

from PySide6.QtCore import QThread
from pytestqt.qtbot import QtBot

from application.audio.models import ChannelAudioUpdate
from application.audio.worker import AudioCoordinator
from application.configuration.models import (
    MixerChannelConfig,
    PanelConfiguration,
    SoundButtonConfig,
)


def make_panel() -> PanelConfiguration:
    return PanelConfiguration(
        channels=tuple(
            MixerChannelConfig("unassigned", 0.5, False)
            for _ in range(4)
        ),
        sound_buttons=tuple(SoundButtonConfig() for _ in range(8)),
    )


class FakeAudioService:
    def __init__(self) -> None:
        self.apply_calls: list[tuple[PanelConfiguration, QThread]] = []
        self.adopt_configuration_calls: list[PanelConfiguration] = []
        self.adopt_calls: list[tuple[PanelConfiguration, int, QThread]] = []
        self.poll_threads: list[QThread] = []
        self.close_action: Callable[[], None] = lambda: None
        self.poll_action: Callable[[], tuple[object, ...]] = lambda: ()

    def apply_configuration(self, panel: PanelConfiguration) -> None:
        self.apply_calls.append((panel, QThread.currentThread()))

    def adopt_configuration(self, panel: PanelConfiguration) -> None:
        self.adopt_configuration_calls.append(panel)

    def adopt_channel(
        self,
        panel: PanelConfiguration,
        channel_index: int,
    ) -> None:
        self.adopt_calls.append((panel, channel_index, QThread.currentThread()))

    def poll(self) -> tuple[object, ...]:
        self.poll_threads.append(QThread.currentThread())
        return self.poll_action()

    def close(self) -> None:
        self.close_action()


def make_test_coordinator(service, on_updates, on_error) -> AudioCoordinator:
    return AudioCoordinator(
        service,
        on_updates,
        on_error,
        initialize_thread=lambda: None,
        uninitialize_thread=lambda: None,
    )


def test_coordinator_runs_commands_and_poll_in_worker_thread(
    qtbot: QtBot,
) -> None:
    service = FakeAudioService()
    updates: list[tuple[object, ...]] = []
    errors: list[str] = []
    coordinator = make_test_coordinator(
        service,
        updates.append,
        errors.append,
    )
    panel = make_panel()

    try:
        coordinator.start(panel)
        qtbot.waitUntil(lambda: bool(service.poll_threads))
        assert service.apply_calls == []
        assert service.adopt_configuration_calls == [panel]

        coordinator.apply_configuration(panel)
        coordinator.adopt_channel(panel, 2)
        qtbot.waitUntil(
            lambda: bool(service.apply_calls) and bool(service.adopt_calls)
        )

        main_thread = QThread.currentThread()
        assert coordinator.poll_interval_ms == 250
        assert coordinator.is_running
        assert service.poll_threads[0] is not main_thread
        assert service.apply_calls[-1][1] is service.poll_threads[0]
        assert service.adopt_calls[-1][2] is service.poll_threads[0]
        assert updates
        assert errors == []
    finally:
        coordinator.close()

    assert not coordinator.is_running


def test_coordinator_initializes_com_inside_worker_thread(qtbot: QtBot) -> None:
    service = FakeAudioService()
    initialized: list[QThread] = []
    uninitialized: list[QThread] = []
    closed: list[QThread] = []
    service.close_action = lambda: closed.append(QThread.currentThread())

    def uninitialize() -> None:
        if closed:
            uninitialized.append(QThread.currentThread())

    coordinator = AudioCoordinator(
        service,
        lambda updates: None,
        lambda error: None,
        initialize_thread=lambda: initialized.append(QThread.currentThread()),
        uninitialize_thread=uninitialize,
    )

    coordinator.start(make_panel())
    qtbot.waitUntil(lambda: bool(initialized))
    coordinator.close()

    assert initialized[0] is not QThread.currentThread()
    assert closed == initialized
    assert uninitialized == initialized


def test_coordinator_marks_updates_with_current_configuration_revision(
    qtbot: QtBot,
) -> None:
    service = FakeAudioService()
    service.poll_action = lambda: (
        ChannelAudioUpdate(0, 0.5, False, "active", "Динамики", False),
    )
    updates: list[tuple[ChannelAudioUpdate, ...]] = []
    coordinator = make_test_coordinator(
        service,
        updates.append,
        lambda error: None,
    )
    panel = make_panel()

    try:
        first_revision = coordinator.start(panel)
        qtbot.waitUntil(
            lambda: any(
                batch and batch[0].revision == first_revision
                for batch in updates
            )
        )
        second_revision = coordinator.apply_configuration(panel)
        qtbot.waitUntil(
            lambda: any(
                batch and batch[0].revision == second_revision
                for batch in updates
            )
        )
    finally:
        coordinator.close()

    assert second_revision == first_revision + 1


def test_coordinator_keeps_latest_fader_update_between_ordered_commands(
    qtbot: QtBot,
) -> None:
    service = FakeAudioService()
    poll_started = Event()
    release_poll = Event()
    updates: list[tuple[ChannelAudioUpdate, ...]] = []

    def poll() -> tuple[ChannelAudioUpdate, ...]:
        poll_started.set()
        release_poll.wait(timeout=5)
        return (ChannelAudioUpdate(0, 0.5, False, "active", "Динамики", False),)

    service.poll_action = poll
    coordinator = make_test_coordinator(service, updates.append, lambda error: None)
    initial = make_panel()

    def panel_at(volume: float) -> PanelConfiguration:
        return replace(
            initial, channels=(MixerChannelConfig("master", volume, False), *initial.channels[1:]),
        )

    try:
        coordinator.start(initial)
        qtbot.waitUntil(poll_started.is_set)
        coordinator.apply_configuration(panel_at(0.1), coalesce_faders=True)
        coordinator.apply_configuration(panel_at(0.2), coalesce_faders=True)
        coordinator.end_fader_batch()
        coordinator.apply_configuration(panel_at(0.3), coalesce_faders=True)
        coordinator.apply_configuration(panel_at(0.4), coalesce_faders=True)
        coordinator.apply_configuration(panel_at(0.5))
        coordinator.apply_configuration(panel_at(0.6), coalesce_faders=True)
        coordinator.apply_configuration(panel_at(0.7), coalesce_faders=True)
        coordinator.adopt_channel(panel_at(0.7), 0)
        coordinator.apply_configuration(panel_at(0.8), coalesce_faders=True)
        final_revision = coordinator.apply_configuration(panel_at(0.9), coalesce_faders=True)

        release_poll.set()
        qtbot.waitUntil(lambda: any(batch[0].revision == final_revision for batch in updates))

        assert [panel.channels[0].volume for panel, _ in service.apply_calls] == [
            0.2, 0.4, 0.5, 0.7, 0.9,
        ]
        assert [panel for panel, _, _ in service.adopt_calls] == [panel_at(0.7)]

        next_revision = coordinator.apply_configuration(panel_at(1.0), coalesce_faders=True)
        qtbot.waitUntil(lambda: any(batch[0].revision == next_revision for batch in updates))
        assert service.apply_calls[-1][0] == panel_at(1.0)
        coordinator.apply_configuration(panel_at(0.0), coalesce_faders=True)
    finally:
        release_poll.set()
        coordinator.close()

    assert service.apply_calls[-1][0] == panel_at(0.0)


def test_coordinator_reports_repeated_error_only_once_until_success(
    qtbot: QtBot,
) -> None:
    service = FakeAudioService()
    errors: list[str] = []
    attempts = 0

    def poll() -> tuple[object, ...]:
        nonlocal attempts
        attempts += 1
        if attempts <= 2 or attempts == 4:
            raise RuntimeError("ошибка опроса")
        return ()

    service.poll_action = poll
    coordinator = make_test_coordinator(
        service,
        lambda updates: None,
        errors.append,
    )

    try:
        coordinator.start(make_panel())
        qtbot.waitUntil(lambda: attempts >= 4, timeout=1500)
        qtbot.waitUntil(lambda: len(errors) >= 2)
        assert errors == ["ошибка опроса", "ошибка опроса"]
    finally:
        coordinator.close()


def test_close_waits_for_active_poll_and_stops_thread(qtbot: QtBot) -> None:
    service = FakeAudioService()
    poll_started = Event()
    release_poll = Event()

    def blocking_poll() -> tuple[object, ...]:
        poll_started.set()
        release_poll.wait(timeout=2)
        return ()

    service.poll_action = blocking_poll
    coordinator = make_test_coordinator(
        service,
        lambda updates: None,
        lambda error: None,
    )
    coordinator.start(make_panel())
    qtbot.waitUntil(poll_started.is_set)

    release_timer = Timer(0.1, release_poll.set)
    release_timer.start()
    coordinator.close()
    release_timer.join(timeout=1)

    assert not coordinator.is_running
    assert release_poll.is_set()
