"""Обработка PCM между физическим и виртуальным микрофонами."""

from array import array
import math

from PySide6.QtMultimedia import QAudioFormat

from application.configuration.models import VoiceEffect


_PCM_LAYOUTS = {
    QAudioFormat.SampleFormat.UInt8: ("B", 128, 0, 255),
    QAudioFormat.SampleFormat.Int16: ("h", 0, -32768, 32767),
    QAudioFormat.SampleFormat.Int32: ("i", 0, -2147483648, 2147483647),
    QAudioFormat.SampleFormat.Float: ("f", 0, -1.0, 1.0),
}


class ClockResampler:
    """Сглаживает разницу темпа захвата и вывода по заполнению буфера."""

    def __init__(self, audio_format: QAudioFormat, target_frames: int) -> None:
        self._sample_code = _PCM_LAYOUTS[audio_format.sampleFormat()][0]
        self._channels = audio_format.channelCount()
        self._rate = audio_format.sampleRate()
        self._target_frames = target_frames
        self._buffer_error = 0.0
        self._phase = 0.0
        self._tail = array(self._sample_code)
        self.step = 1.0

    def process(self, pcm: bytes, buffered_frames: int) -> bytes:
        if not pcm:
            return pcm
        samples = self._tail
        samples.frombytes(pcm)
        channels = self._channels
        last_frame = len(samples) // channels - 1
        elapsed = (len(pcm) // (samples.itemsize * channels)) / self._rate
        weight = -math.expm1(-elapsed / 0.25)
        error = (buffered_frames - self._target_frames) / self._rate
        self._buffer_error += weight * (error - self._buffer_error)
        # A low buffer needs more output frames from the next input block.
        self.step = 1.0 + max(-0.02, min(0.02, self._buffer_error / 3.0))

        position = self._phase
        output = array(self._sample_code)
        convert = float if self._sample_code == "f" else round
        while position < last_frame:
            frame = int(position)
            fraction = position - frame
            start = frame * channels
            for index in range(start, start + channels):
                left = samples[index]
                right = samples[index + channels]
                output.append(convert(left + fraction * (right - left)))
            position += self.step
        # Keep the last frame for interpolation across input block boundaries.
        self._phase = position - last_frame
        self._tail = samples[-channels:]
        return output.tobytes()


class VoiceEffectProcessor:
    def __init__(self, audio_format: QAudioFormat, effect: VoiceEffect | None = None) -> None:
        self.effect = effect
        self._active_effect: VoiceEffect | None = effect
        self._sample_code, self._offset, self._min, self._max = _PCM_LAYOUTS[
            audio_format.sampleFormat()
        ]
        self._channels = audio_format.channelCount()
        rate = audio_format.sampleRate()
        self._low_step = 1 - math.exp(-math.tau * 300 / rate)
        self._high_step = 1 - math.exp(-math.tau * min(3400, rate * 0.45) / rate)
        self._robot_step = math.tau * 45 / rate
        self._robot_phase = 0.0
        self._mix_step = 1 / max(1, round(rate * 0.005))
        self._mix = 0.0
        self._low = [0.0] * self._channels
        self._band = [0.0] * self._channels

    def process(self, pcm: bytes) -> bytes:
        if self._active_effect is None and self.effect is None:
            return pcm

        output = bytearray(pcm)
        samples = memoryview(output).cast(self._sample_code)
        mix = self._mix
        channels = self._channels
        for frame in range(0, len(samples), channels):
            if self._active_effect != self.effect:
                mix = max(0.0, mix - self._mix_step)
                if not mix:
                    self._active_effect = self.effect
                    self._low = [0.0] * channels
                    self._band = [0.0] * channels
                    self._robot_phase = 0.0
                    if self._active_effect is None:
                        break
                    continue
            else:
                mix = min(1.0, mix + self._mix_step)

            robot = self._active_effect == "robot"
            if robot:
                modulation = 0.25 + 0.75 * math.sin(self._robot_phase)
                self._robot_phase = (self._robot_phase + self._robot_step) % math.tau
            for channel in range(channels):
                index = frame + channel
                dry = samples[index] - self._offset
                if robot:
                    wet = dry * modulation
                else:
                    self._low[channel] += self._low_step * (dry - self._low[channel])
                    high_passed = dry - self._low[channel]
                    self._band[channel] += self._high_step * (high_passed - self._band[channel])
                    wet = self._band[channel]
                sample = dry + mix * (wet - dry) + self._offset
                sample = min(self._max, max(self._min, sample))
                samples[index] = sample if self._sample_code == "f" else round(sample)
        self._mix = mix
        return bytes(output)
