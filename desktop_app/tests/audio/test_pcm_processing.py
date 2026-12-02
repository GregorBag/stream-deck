from array import array
import math

import pytest
from PySide6.QtMultimedia import QAudioFormat

from application.audio.pcm_processing import VoiceEffectProcessor
from application.configuration.models import VoiceEffect


_RATE = 48_000


def _float_format(channels: int = 1) -> QAudioFormat:
    audio_format = QAudioFormat()
    audio_format.setSampleRate(_RATE)
    audio_format.setChannelCount(channels)
    audio_format.setSampleFormat(QAudioFormat.SampleFormat.Float)
    return audio_format


def _tone(frequency: int, amplitude: float = 0.1) -> array:
    return array("f", (amplitude * math.sin(math.tau * frequency * i / _RATE) for i in range(_RATE // 4)))


def _steady_rms(effect: VoiceEffect | None, frequency: int, amplitude: float = 0.1) -> float:
    processor = VoiceEffectProcessor(_float_format(), effect)
    output = array("f")
    output.frombytes(processor.process(_tone(frequency, amplitude).tobytes()))
    steady = output[_RATE // 10:]
    return math.sqrt(sum(sample * sample for sample in steady) / len(steady))


def test_radio_emphasizes_the_middle_of_the_voice_band() -> None:
    mid = _steady_rms("radio", 1200)
    assert mid > 2 * _steady_rms("radio", 130)
    assert mid > 2 * _steady_rms("radio", 7500)


def test_radio_hiss_starts_after_speech_and_dies_away() -> None:
    processor = VoiceEffectProcessor(_float_format(), "radio")
    processor.process(_tone(1200).tobytes())
    output = array("f")
    output.frombytes(processor.process(bytes(_RATE)))
    assert max(map(abs, output[round(0.08 * _RATE):round(0.10 * _RATE)])) < 1e-5
    assert max(map(abs, output[round(0.14 * _RATE):round(0.17 * _RATE)])) > 0.005
    assert max(map(abs, output[round(0.22 * _RATE):])) < 1e-5


def _frequency_amplitude(samples: array, frequency: float) -> float:
    angle = math.tau * frequency / _RATE
    sine = sum(sample * math.sin(angle * i) for i, sample in enumerate(samples))
    cosine = sum(sample * math.cos(angle * i) for i, sample in enumerate(samples))
    return 2 * math.hypot(sine, cosine) / len(samples)


def test_monster_combines_a_lower_voice_and_an_octave_layer() -> None:
    processor = VoiceEffectProcessor(_float_format(), "monster")
    output = array("f")
    output.frombytes(processor.process(_tone(360).tobytes()))
    steady = output[_RATE // 10:]
    main_voice = _frequency_amplitude(steady, 360 * 2 ** (-6 / 12))
    octave = _frequency_amplitude(steady, 180)
    original = _frequency_amplitude(steady, 360)
    assert main_voice > 0.06
    assert octave > 0.018
    assert original < 0.012


def test_echo_repeats_three_times_across_audio_blocks() -> None:
    processor = VoiceEffectProcessor(_float_format(), "echo")
    impulse = _RATE // 100
    interval = round(0.180 * _RATE)
    pcm = array("f", [0.0]) * (impulse + 4 * interval)
    pcm[impulse] = 0.5
    data = pcm.tobytes()
    block_size = _float_format().bytesForDuration(10_000)
    output = array("f")
    for start in range(0, len(data), block_size):
        output.frombytes(processor.process(data[start:start + block_size]))
    nonzero = [(i, sample) for i, sample in enumerate(output) if sample]
    assert [i for i, sample in nonzero] == [impulse + tap * interval for tap in range(4)]
    assert [sample for i, sample in nonzero] == pytest.approx([0.425, 0.20, 0.11, 0.06])
