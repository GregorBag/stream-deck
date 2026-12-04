"""Фоновый relay физического микрофона в VB-CABLE."""

from collections.abc import Callable
import logging
import math
import time
from typing import Protocol

from PySide6.QtCore import QIODevice, QObject, QThread, QTimer, Qt, Signal, Slot, qVersion
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QAudioSource, QtAudio

from application.audio.pcm_processing import ClockResampler, VoiceEffectProcessor
from application.audio.routing_models import AudioRoutingStatus
from application.configuration.models import VoiceEffectSettings


_RELAY_BUFFER_US = 200_000
_RELAY_PREROLL_US = 100_000
_RELAY_BLOCK_US = 10_000
_LOGGER = logging.getLogger(__name__)


def _format_key(audio_format: QAudioFormat) -> tuple[int, int, object]:
    return (
        audio_format.sampleRate(),
        audio_format.channelCount(),
        audio_format.sampleFormat(),
    )


def _fallback_format(channels: int) -> QAudioFormat:
    audio_format = QAudioFormat()
    audio_format.setSampleRate(48_000)
    audio_format.setChannelCount(channels)
    audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    return audio_format


def select_relay_format(input_device: object, cable_device: object) -> QAudioFormat | None:
    """Выбирает общий PCM-формат без неявного преобразования Qt."""

    candidates = [
        input_device.preferredFormat(),  # type: ignore[attr-defined]
        cable_device.preferredFormat(),  # type: ignore[attr-defined]
        _fallback_format(1),
        _fallback_format(2),
    ]
    visited: set[tuple[int, int, object]] = set()
    for candidate in candidates:
        key = _format_key(candidate)
        if key in visited or not candidate.isValid():
            continue
        visited.add(key)
        if input_device.isFormatSupported(candidate) and (  # type: ignore[attr-defined]
            cable_device.isFormatSupported(candidate)  # type: ignore[attr-defined]
        ):
            return candidate
    return None


class RelayRuntime(Protocol):
    def apply(
        self,
        input_device: object,
        cable_device: object,
        audio_format: QAudioFormat,
        volume: float,
        generation: int,
    ) -> None:
        ...

    def stop(self) -> None:
        ...

    def set_voice_effect(self, effect: VoiceEffectSettings | None) -> None:
        ...

    def close(self) -> None:
        ...


class _RelayWorker(QObject):
    configured = Signal(int)
    error = Signal(int, str)

    def __init__(
        self,
        source_factory: Callable[[object, QAudioFormat], object],
        sink_factory: Callable[[object, QAudioFormat], object],
    ) -> None:
        super().__init__()
        self._source_factory = source_factory
        self._sink_factory = sink_factory
        self._source: object | None = None
        self._sink: object | None = None
        self._audio_format: QAudioFormat | None = None
        self._source_io: QIODevice | None = None
        self._sink_io: QIODevice | None = None
        self._effect_processor: VoiceEffectProcessor | None = None
        self._resampler: ClockResampler | None = None
        self._voice_effect: VoiceEffectSettings | None = None
        self._frame_bytes = 0
        self._block_bytes = 0
        self._buffer_bytes = 0
        self._input_tail = b""
        self._pending_output = b""
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.setTimerType(Qt.TimerType.PreciseTimer)
        self._retry.setInterval(5)
        self._retry.timeout.connect(self._pump)
        self._generation = 0
        self._configuring = False
        self._sink_state: QtAudio.State | None = None
        self._sink_underruns = 0
        self._last_underrun_log = -math.inf

    @Slot(object, object, object, float, int)
    def configure(
        self,
        input_device: object,
        cable_device: object,
        audio_format: QAudioFormat,
        volume: float,
        generation: int,
    ) -> None:
        self._generation = generation
        self._configuring = True
        self.stop()
        try:
            source = self._source_factory(input_device, audio_format)
            sink = self._sink_factory(cable_device, audio_format)
            self._source = source
            self._sink = sink
            self._connect_state_signal(source)
            self._connect_state_signal(sink)
            buffer_bytes = max(
                audio_format.bytesPerFrame(),
                audio_format.bytesForDuration(_RELAY_BUFFER_US),
            )
            sink.setBufferSize(buffer_bytes)  # type: ignore[attr-defined]
            sink.setVolume(volume)  # type: ignore[attr-defined]
            sink_io = sink.start()  # type: ignore[attr-defined]
            if sink_io is None:
                raise RuntimeError("Qt не открыл выход VB-CABLE")
            self._audio_format = audio_format
            self._sink_io = sink_io
            self._buffer_bytes = sink.bufferSize()  # type: ignore[attr-defined]
            self._frame_bytes = audio_format.bytesPerFrame()
            self._block_bytes = max(self._frame_bytes, audio_format.bytesForDuration(_RELAY_BLOCK_US))
            target_frames = min(
                audio_format.framesForDuration(_RELAY_PREROLL_US),
                self._buffer_bytes // (2 * self._frame_bytes),
            )
            self._effect_processor = VoiceEffectProcessor(audio_format, self._voice_effect)
            self._resampler = ClockResampler(audio_format, target_frames)
            self._sink_underruns = 0
            self._last_underrun_log = -math.inf
            self._start_input()
            # Opening the input can block longer than the output's entire preroll.
            self._prime_output(target_frames * self._frame_bytes)
            self._transfer_audio()
            self._configuring = False
            self.configured.emit(generation)
        except Exception as error:
            self.stop()
            self._configuring = False
            self._emit_error(error)

    def _prime_output(self, target: int) -> None:
        assert self._sink is not None and self._sink_io is not None
        assert self._audio_format is not None
        audio_format = self._audio_format
        free = self._sink.bytesFree()  # type: ignore[attr-defined]
        buffered = max(0, self._buffer_bytes - free)
        count = max(0, min(free, target - buffered))
        count -= count % audio_format.bytesPerFrame()
        if not count:
            return
        silence = 128 if audio_format.sampleFormat() == QAudioFormat.SampleFormat.UInt8 else 0
        if self._sink_io.write(bytes([silence]) * count) != count:
            raise RuntimeError("Не удалось заполнить буфер VB-CABLE")
        _LOGGER.info(
            "Буфер VB-CABLE после открытия микрофона: добавлено %.1f мс запаса",
            audio_format.durationForBytes(count) / 1000,
        )

    def _start_input(self) -> None:
        assert self._source is not None and self._sink is not None
        assert self._sink_io is not None and self._audio_format is not None
        self._source_io = self._source.start()  # type: ignore[attr-defined]
        if self._source_io is None:
            raise RuntimeError("Qt не открыл вход микрофона")
        self._source_io.readyRead.connect(self._pump)
        self._require_started(self._source)
        self._require_started(self._sink)
        read_state = getattr(self._sink, "state", None)
        self._sink_state = read_state() if read_state is not None else None
        _LOGGER.info(
            "Виртуальный микрофон: Qt %s, синхронизация потока, голос %s, %d Гц, каналов %d, %s",
            qVersion(),
            self._voice_effect or "без эффекта",
            self._audio_format.sampleRate(),
            self._audio_format.channelCount(),
            self._audio_format.sampleFormat().name,
        )

    @Slot()
    def _pump(self) -> None:
        if self._configuring:
            return
        try:
            self._transfer_audio()
        except Exception as error:
            self._stop_input()
            self._emit_error(error)

    def _transfer_audio(self) -> None:
        if self._source_io is None or self._sink_io is None:
            return
        assert self._sink is not None and self._effect_processor is not None
        assert self._resampler is not None
        while True:
            free = self._sink.bytesFree()  # type: ignore[attr-defined]
            if self._pending_output:
                if free <= 0:
                    self._schedule_retry()
                    return
                written = self._sink_io.write(self._pending_output[:free])
                if written < 0:
                    raise RuntimeError("Ошибка записи звука в VB-CABLE")
                self._pending_output = self._pending_output[written:]
                if self._pending_output:
                    self._schedule_retry()
                    return
                continue

            available = self._source_io.bytesAvailable() + len(self._input_tail)
            if available < self._frame_bytes:
                return
            count = min(free, available, self._block_bytes)
            count -= count % self._frame_bytes
            if count <= 0:
                self._schedule_retry()
                return
            received = bytes(self._source_io.read(count - len(self._input_tail)))
            if not received:
                self._schedule_retry()
                return
            pcm = self._input_tail + received
            complete = len(pcm) - len(pcm) % self._frame_bytes
            self._input_tail = pcm[complete:]
            if complete:
                processed = self._effect_processor.process(pcm[:complete])
                # The sink keeps consuming while the effect processes this block.
                buffered = max(0, self._buffer_bytes - self._sink.bytesFree())  # type: ignore[attr-defined]
                self._pending_output = self._resampler.process(processed, buffered // self._frame_bytes)

    def _schedule_retry(self) -> None:
        if not self._retry.isActive():
            self._retry.start()

    @Slot(object)
    def set_voice_effect(self, effect: VoiceEffectSettings | None) -> None:
        self._voice_effect = effect
        if self._effect_processor is not None:
            self._effect_processor.effect = effect

    def _stop_input(self) -> None:
        self._retry.stop()
        self._source_io = None
        self._effect_processor = None
        self._resampler = None
        self._input_tail = b""
        self._pending_output = b""
        if self._source is not None:
            self._source.stop()  # type: ignore[attr-defined]

    @Slot()
    def stop(self) -> None:
        self._stop_input()
        self._audio_format = None
        self._sink_io = None
        self._sink_state = None
        if self._sink is not None:
            self._sink.stop()  # type: ignore[attr-defined]
        for audio_object in (self._source, self._sink):
            if audio_object is not None:
                audio_object.deleteLater()  # type: ignore[attr-defined]
        self._source = None
        self._sink = None

    @Slot()
    def shutdown(self) -> None:
        self.stop()
        QThread.currentThread().quit()

    @Slot()
    def _check_state(self) -> None:
        if self._configuring:
            return
        if self._sink_io is not None:
            self._record_sink_state()
        for audio_object in (self._source, self._sink):
            if audio_object is None or not hasattr(audio_object, "error"):
                continue
            if audio_object.error() != QtAudio.Error.NoError:  # type: ignore[attr-defined]
                self._emit_error(RuntimeError("Ошибка Qt Audio"))
                return

    def _record_sink_state(self) -> None:
        read_state = getattr(self._sink, "state", None)
        if read_state is None:
            return
        previous = self._sink_state
        self._sink_state = read_state()
        if previous != QtAudio.State.ActiveState or self._sink_state != QtAudio.State.IdleState:
            return
        self._sink_underruns += 1
        now = time.monotonic()
        if now - self._last_underrun_log >= 5:
            self._last_underrun_log = now
            step = self._resampler.step if self._resampler is not None else 1.0
            _LOGGER.warning(
                "Опустел буфер VB-CABLE: %d с запуска (эффект %s, поправка шага %+.2f%%)",
                self._sink_underruns, self._voice_effect or "выключен",
                (step - 1.0) * 100,
            )

    @staticmethod
    def _require_started(audio_object: object) -> None:
        error_reader = getattr(audio_object, "error", None)
        if error_reader is not None and error_reader() != QtAudio.Error.NoError:
            raise RuntimeError("Ошибка открытия Qt Audio")
        state_reader = getattr(audio_object, "state", None)
        if state_reader is None:
            return
        if state_reader() not in (
            QtAudio.State.ActiveState,
            QtAudio.State.IdleState,
        ):
            raise RuntimeError("Qt Audio не перешёл в рабочее состояние")

    def _connect_state_signal(self, audio_object: object) -> None:
        signal = getattr(audio_object, "stateChanged", None)
        if signal is not None:
            signal.connect(self._check_state)

    def _emit_error(self, error: Exception) -> None:
        self.error.emit(
            self._generation,
            str(error).strip() or type(error).__name__,
        )


class _RelayBridge(QObject):
    configure_requested = Signal(object, object, object, float, int)
    voice_effect_requested = Signal(object)
    stop_requested = Signal()
    shutdown_requested = Signal()


class _RelayEventReceiver(QObject):
    def __init__(
        self,
        on_event: Callable[[int, str | None], None],
        parent: QObject,
    ) -> None:
        super().__init__(parent)
        self._on_event = on_event

    @Slot(int)
    def handle_configured(self, generation: int) -> None:
        self._on_event(generation, None)

    @Slot(int, str)
    def handle_error(self, generation: int, message: str) -> None:
        self._on_event(generation, message)


class QtRelayRuntime(QObject):
    """Владеет рабочим потоком и создаёт Qt Audio объекты только в нём."""

    def __init__(
        self,
        on_event: Callable[[int, str | None], None],
        source_factory: Callable[[object, QAudioFormat], object] = QAudioSource,
        sink_factory: Callable[[object, QAudioFormat], object] = QAudioSink,
    ) -> None:
        super().__init__()
        self._thread = QThread(self)
        self._bridge = _RelayBridge(self)
        self._event_receiver = _RelayEventReceiver(on_event, self)
        self._worker = _RelayWorker(source_factory, sink_factory)
        self._worker.moveToThread(self._thread)
        self._bridge.configure_requested.connect(self._worker.configure)
        self._bridge.voice_effect_requested.connect(self._worker.set_voice_effect)
        self._bridge.stop_requested.connect(self._worker.stop)
        self._bridge.shutdown_requested.connect(self._worker.shutdown)
        self._worker.configured.connect(self._event_receiver.handle_configured)
        self._worker.error.connect(self._event_receiver.handle_error)
        self._thread.finished.connect(self._worker.deleteLater)
        self._closed = False
        self._voice_effect: VoiceEffectSettings | None = None

    @property
    def is_running(self) -> bool:
        return self._thread.isRunning()

    def apply(
        self,
        input_device: object,
        cable_device: object,
        audio_format: QAudioFormat,
        volume: float,
        generation: int,
    ) -> None:
        if self._closed:
            return
        if not self._thread.isRunning():
            self._thread.start()
            self._bridge.voice_effect_requested.emit(self._voice_effect)
        self._bridge.configure_requested.emit(
            input_device,
            cable_device,
            audio_format,
            volume,
            generation,
        )

    def stop(self) -> None:
        if not self._closed and self._thread.isRunning():
            self._bridge.stop_requested.emit()

    def set_voice_effect(self, effect: VoiceEffectSettings | None) -> None:
        if not self._closed:
            self._voice_effect = effect
            if self._thread.isRunning():
                self._bridge.voice_effect_requested.emit(effect)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._thread.isRunning():
            self._bridge.shutdown_requested.emit()
            self._thread.wait()


class VirtualMicrophoneCoordinator:
    """Валидирует конфигурацию relay и публикует его состояние."""

    def __init__(
        self,
        on_status: Callable[[AudioRoutingStatus], None],
        runtime_factory: Callable[
            [Callable[[int, str | None], None]],
            RelayRuntime,
        ] = QtRelayRuntime,
    ) -> None:
        self._on_status = on_status
        self._runtime = runtime_factory(self._handle_runtime_event)
        self._status: AudioRoutingStatus | None = None
        self._closed = False
        self._generation = 0

    def start(
        self,
        input_device: object | None,
        cable_device: object | None,
        volume: float,
    ) -> None:
        self.apply(input_device, cable_device, volume)

    def apply(
        self,
        input_device: object | None,
        cable_device: object | None,
        volume: float,
    ) -> None:
        if self._closed:
            return
        self._validate_volume(volume)
        self._generation += 1
        if input_device is None:
            self._runtime.stop()
            self._set_status("microphone_missing", "Микрофон недоступен")
            return
        if cable_device is None:
            self._runtime.stop()
            self._set_status("cable_missing", "VB-CABLE не найден")
            return
        audio_format = select_relay_format(input_device, cable_device)
        if audio_format is None:
            self._runtime.stop()
            self._set_status("pipeline_error", "Нет общего PCM-формата")
            return
        self._runtime.apply(
            input_device,
            cable_device,
            audio_format,
            volume,
            self._generation,
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._runtime.close()

    def set_voice_effect(self, effect: VoiceEffectSettings | None) -> None:
        if not self._closed:
            self._runtime.set_voice_effect(effect)

    def _handle_runtime_event(self, generation: int, message: str | None) -> None:
        if generation != self._generation or self._closed:
            return
        if message is None:
            self._set_status("active", "Виртуальный микрофон активен")
        else:
            self._set_status("pipeline_error", f"Ошибка аудиопотока: {message}")

    def _set_status(self, code: str, message: str) -> None:
        status = AudioRoutingStatus(code, message)  # type: ignore[arg-type]
        if status == self._status:
            return
        self._status = status
        self._on_status(status)

    @staticmethod
    def _validate_volume(volume: float) -> None:
        if (
            isinstance(volume, bool)
            or not isinstance(volume, (int, float))
            or not math.isfinite(volume)
            or not 0.0 <= volume <= 1.0
        ):
            raise ValueError("Громкость relay должна быть от 0 до 1")
