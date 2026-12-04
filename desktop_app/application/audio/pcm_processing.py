"""Обработка PCM между физическим и виртуальным микрофонами."""

from array import array
import math
import random

from PySide6.QtMultimedia import QAudioFormat

from application.configuration.models import VoiceEffectSettings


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


class _PitchShifter:
    """Меняет высоту тона, совмещая похожие участки соседних фрагментов."""

    def __init__(self, sample_rate: int, channels: int, semitones: int) -> None:
        self._channels = channels
        self._ratio = 2 ** (semitones / 12)
        self._hop = max(8, round(sample_rate * 0.020))
        self._search_step = max(1, round(sample_rate / 6000))
        self._search = max(self._search_step, round(sample_rate * 0.008))
        self._probe = range(-round(sample_rate * 0.006), 0, self._search_step)
        # A faster reader needs a head start, a slower one needs older samples.
        advance = math.ceil(max(0.0, self._ratio - 1.0) * 2 * self._hop)
        retreat = math.ceil(max(0.0, 1.0 - self._ratio) * self._hop)
        self._delay = advance + self._search + 2
        history = max(2 * retreat, retreat + len(self._probe) * self._search_step)
        self._buffer_frames = self._delay + self._search + history + 2
        self._buffer = [0.0] * (self._buffer_frames * channels)
        self._guide = [0.0] * self._buffer_frames
        self._heads = ((0, 0, 0.0), (0, 0, 0.0))
        self._weight = 1.0
        self._write_frame = 0
        self._age = -1
        self._position = 0.0
        self._previous_position = 0.0
        self._overlapping = False

    def push_frame(self, samples: memoryview, start: int, offset: int) -> bool:
        channels = self._channels
        write_frame = self._write_frame
        slot = write_frame % self._buffer_frames
        index = slot * channels
        mono = 0.0
        for channel in range(channels):
            sample = samples[start + channel] - offset
            self._buffer[index + channel] = sample
            mono += sample
        self._guide[slot] = mono / channels
        self._write_frame += 1
        if self._write_frame < self._buffer_frames:
            return False

        if self._age < 0:
            self._position = self._previous_position = float(write_frame - self._delay)
            self._age = 0
        elif self._age == self._hop:
            self._previous_position = self._position
            self._position = float(self._aligned_start(write_frame - self._delay))
            self._age = 0
            self._overlapping = True

        self._heads = (
            self._read_position(self._position),
            self._read_position(self._previous_position),
        )
        self._weight = 0.5 - 0.5 * math.cos(math.pi * self._age / self._hop) if self._overlapping else 1.0
        self._position += self._ratio
        self._previous_position += self._ratio
        self._age += 1
        return True

    def read_sample(self, channel: int) -> float:
        first, second = self._heads
        left, right, fraction = first
        a = self._buffer[left + channel]
        a += fraction * (self._buffer[right + channel] - a)
        left, right, fraction = second
        b = self._buffer[left + channel]
        b += fraction * (self._buffer[right + channel] - b)
        return b + self._weight * (a - b)

    def _read_position(self, position: float) -> tuple[int, int, float]:
        frame = math.floor(position)
        left = (frame % self._buffer_frames) * self._channels
        right = ((frame + 1) % self._buffer_frames) * self._channels
        return left, right, position - frame

    def _aligned_start(self, nominal: int) -> int:
        # Compare short, mean-free waveforms so a crossfade joins similar phases.
        frames = self._buffer_frames
        guide = self._guide
        reference = round(self._previous_position)
        probe = self._probe
        if len(probe) < 2:
            return nominal
        history = [guide[(reference + delta) % frames] for delta in probe]
        mean = sum(history) / len(history)
        centered = [sample - mean for sample in history]
        reference_energy = sum(sample * sample for sample in centered)
        if reference_energy <= 1e-12:
            return nominal

        best_score = 0.4
        best_start = nominal
        for offset in range(-self._search, self._search + 1, self._search_step):
            candidate = nominal + offset
            dot = total = squared = 0.0
            for delta, sample in zip(probe, centered):
                other = guide[(candidate + delta) % frames]
                dot += sample * other
                total += other
                squared += other * other
            energy = squared - total * total / len(probe)
            if energy > 1e-12:
                score = dot / math.sqrt(energy * reference_energy) - 0.04 * abs(offset) / self._search
                if score > best_score:
                    best_score = score
                    best_start = candidate
        return best_start


class _DelayLine:
    """Хранит предыдущие кадры для эха."""

    def __init__(self, channels: int, maximum_delay: int) -> None:
        self._channels = channels
        self._capacity = maximum_delay + 1
        self._buffer = [0.0] * (self._capacity * channels)
        self.reset()

    def reset(self) -> None:
        self._frame = -1
        self._filled = 0

    def advance_frame(self) -> None:
        self._frame = (self._frame + 1) % self._capacity
        self._filled = min(self._filled + 1, self._capacity)

    def write_sample(self, value: float, channel: int) -> None:
        self._buffer[self._frame * self._channels + channel] = value

    def read_sample(self, delay: int, channel: int) -> float:
        if delay >= self._filled:
            return 0.0
        slot = (self._frame - delay) % self._capacity
        return self._buffer[slot * self._channels + channel]


class _Biquad:
    """Двухполюсный фильтр с общей настройкой и независимым состоянием каналов."""

    def __init__(
        self,
        channels: int,
        numerator: tuple[float, float, float],
        denominator: tuple[float, float, float],
    ) -> None:
        a0, a1, a2 = denominator
        self._b0, self._b1, self._b2 = (value / a0 for value in numerator)
        self._a1, self._a2 = a1 / a0, a2 / a0
        self._first = [0.0] * channels
        self._second = [0.0] * channels

    def reset(self) -> None:
        self._first = [0.0] * len(self._first)
        self._second = [0.0] * len(self._second)

    def process_sample(self, value: float, channel: int) -> float:
        output = self._b0 * value + self._first[channel]
        self._first[channel] = self._b1 * value - self._a1 * output + self._second[channel]
        self._second[channel] = self._b2 * value - self._a2 * output
        return output

    @classmethod
    def pass_filter(cls, rate: int, channels: int, cutoff: int, *, high_pass: bool) -> "_Biquad":
        angle = math.tau * min(cutoff / rate, 0.45)
        cosine = math.cos(angle)
        alpha = math.sin(angle) / math.sqrt(2)
        outer = (1 + cosine) / 2 if high_pass else (1 - cosine) / 2
        middle = -2 * outer if high_pass else 2 * outer
        return cls(channels, (outer, middle, outer), (1 + alpha, -2 * cosine, 1 - alpha))


class VoiceEffectProcessor:
    def __init__(self, audio_format: QAudioFormat, effect: VoiceEffectSettings | None = None) -> None:
        self.effect = effect
        self._sample_code, self._offset, self._min, self._max = _PCM_LAYOUTS[
            audio_format.sampleFormat()
        ]
        self._channels = audio_format.channelCount()
        self._full_scale = self._max - self._offset
        rate = audio_format.sampleRate()
        self._rate = rate
        self._radio_highpass = _Biquad.pass_filter(rate, self._channels, 430, high_pass=True)
        self._radio_lowpass = _Biquad.pass_filter(rate, self._channels, 2800, high_pass=False)
        self._radio_clip = 0.24 * self._full_scale
        self._radio_threshold = 0.009 * self._full_scale
        self._radio_hold_frames = max(1, round(0.13 * rate))
        self._radio_tail_frames = max(1, round(0.055 * rate))
        self._radio_hold = 0
        self._radio_tail = 0
        self._noise = random.Random(0)
        self._monster_tone_step = self._filter_step(4300, rate)
        self._echo_interval = max(1, round(0.180 * rate))
        self._delay = _DelayLine(self._channels, 3 * self._echo_interval)
        self._robot_step = math.tau * 45 / rate
        self._robot_phase = 0.0
        self._mix_step = 1 / max(1, round(rate * 0.005))
        self._mix = 0.0
        self._band = [0.0] * self._channels
        self._reset_for_effect(self._audible_effect())

    def process(self, pcm: bytes) -> bytes:
        requested = self._audible_effect()
        if self._active_effect is None and requested is None:
            return pcm

        output = bytearray(pcm)
        samples = memoryview(output).cast(self._sample_code)
        mix = self._mix
        channels = self._channels
        for frame in range(0, len(samples), channels):
            if self._active_effect != requested:
                mix = max(0.0, mix - self._mix_step)
                if not mix:
                    self._reset_for_effect(requested)
                    if self._active_effect is None:
                        break
                    continue
            assert self._active_effect is not None
            active = self._active_effect.kind
            pitch, octave = self._pitch, self._octave
            pitch_ready = pitch is None or pitch.push_frame(samples, frame, self._offset)
            octave_ready = octave is None or octave.push_frame(samples, frame, self._offset)
            if not (pitch_ready and octave_ready):
                continue
            if active == "echo":
                self._delay.advance_frame()
            if self._active_effect == requested:
                mix = min(1.0, mix + self._mix_step)

            if active == "robot":
                modulation = 0.25 + 0.75 * math.sin(self._robot_phase)
                self._robot_phase = (self._robot_phase + self._robot_step) % math.tau
            elif active == "radio":
                peak = max(abs(samples[frame + channel] - self._offset) for channel in range(channels))
                hiss = self._radio_hiss(peak)
            for channel in range(channels):
                index = frame + channel
                dry = samples[index] - self._offset
                voice = pitch.read_sample(channel) if pitch is not None else dry
                if active == "robot":
                    wet = voice * modulation
                elif active == "radio":
                    driven = 6 * self._radio_highpass.process_sample(voice, channel)
                    limited = min(self._radio_clip, max(-self._radio_clip, driven))
                    wet = 2.3 * self._radio_lowpass.process_sample(limited + hiss, channel)
                elif active == "monster":
                    lower_voice = octave.read_sample(channel) if octave is not None else dry
                    layered = 0.82 * voice + 0.28 * lower_voice
                    self._band[channel] += self._monster_tone_step * (layered - self._band[channel])
                    wet = self._band[channel]
                elif active == "echo":
                    self._delay.write_sample(voice, channel)
                    wet = (
                        0.85 * voice
                        + 0.40 * self._delay.read_sample(self._echo_interval, channel)
                        + 0.22 * self._delay.read_sample(2 * self._echo_interval, channel)
                        + 0.12 * self._delay.read_sample(3 * self._echo_interval, channel)
                    )
                else:
                    wet = voice
                sample = dry + mix * (wet - dry) + self._offset
                sample = min(self._max, max(self._min, sample))
                samples[index] = sample if self._sample_code == "f" else round(sample)
        self._mix = mix
        return bytes(output)

    def _audible_effect(self) -> VoiceEffectSettings | None:
        effect = self.effect
        if effect is not None and effect.kind == "pitch" and effect.pitch_semitones == 0:
            return None
        return effect

    def _reset_for_effect(self, effect: VoiceEffectSettings | None) -> None:
        self._active_effect = effect
        self._band = [0.0] * self._channels
        self._robot_phase = 0.0
        self._pitch: _PitchShifter | None = None
        self._octave: _PitchShifter | None = None
        if effect is None:
            return
        pitch = effect.pitch_semitones
        if effect.kind == "monster":
            lead_pitch = pitch - 6
            lower_pitch = pitch - 12
            if lead_pitch:
                self._pitch = _PitchShifter(self._rate, self._channels, lead_pitch)
            if lower_pitch:
                self._octave = _PitchShifter(self._rate, self._channels, lower_pitch)
        elif pitch:
            self._pitch = _PitchShifter(self._rate, self._channels, pitch)

        if effect.kind == "radio":
            self._radio_highpass.reset()
            self._radio_lowpass.reset()
            self._radio_hold = self._radio_tail = 0
        elif effect.kind == "echo":
            self._delay.reset()

    def _radio_hiss(self, peak: float) -> float:
        if peak >= self._radio_threshold:
            self._radio_hold = self._radio_hold_frames
            self._radio_tail = 0
        elif self._radio_hold:
            self._radio_hold -= 1
            if not self._radio_hold:
                self._radio_tail = self._radio_tail_frames
        if not self._radio_tail:
            return 0.0
        decay = self._radio_tail / self._radio_tail_frames
        self._radio_tail -= 1
        return (2 * self._noise.random() - 1) * decay * 0.13 * self._full_scale

    @staticmethod
    def _filter_step(cutoff: int, rate: int) -> float:
        return 1 - math.exp(-math.tau * min(cutoff, rate * 0.45) / rate)
