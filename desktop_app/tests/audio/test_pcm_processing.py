from array import array
import math

import pytest
from PySide6.QtMultimedia import QAudioFormat

from application.audio.pcm_processing import VoiceEffectProcessor
from application.configuration.models import VoiceEffect, VoiceEffectSettings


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
    settings = VoiceEffectSettings(effect) if effect else None
    processor = VoiceEffectProcessor(_float_format(), settings)
    output = array("f")
    output.frombytes(processor.process(_tone(frequency, amplitude).tobytes()))
    steady = output[_RATE // 10:]
    return math.sqrt(sum(sample * sample for sample in steady) / len(steady))


def test_radio_emphasizes_the_middle_of_the_voice_band() -> None:
    mid = _steady_rms("radio", 1200)
    assert mid > 2 * _steady_rms("radio", 130)
    assert mid > 2 * _steady_rms("radio", 7500)


def test_radio_hiss_starts_after_speech_and_dies_away() -> None:
    processor = VoiceEffectProcessor(_float_format(), VoiceEffectSettings("radio"))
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
    processor = VoiceEffectProcessor(_float_format(), VoiceEffectSettings("monster"))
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
    processor = VoiceEffectProcessor(_float_format(), VoiceEffectSettings("echo"))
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


def test_zero_pitch_without_an_effect_passes_pcm_through() -> None:
    processor = VoiceEffectProcessor(_float_format(), VoiceEffectSettings("pitch"))
    data = _tone(360).tobytes()
    assert processor.process(data) == data


@pytest.mark.parametrize("semitones", (-12, 12))
def test_pitch_only_shifts_voice_without_changing_frame_count(semitones: int) -> None:
    processor = VoiceEffectProcessor(_float_format(), VoiceEffectSettings("pitch", semitones))
    data = _tone(360).tobytes()
    output = array("f")
    block_size = _float_format().bytesForDuration(10_000)
    for start in range(0, len(data), block_size):
        output.frombytes(processor.process(data[start:start + block_size]))
    steady = output[_RATE // 8:]
    assert len(output) == len(data) // output.itemsize
    assert _frequency_amplitude(steady, 360 * 2 ** (semitones / 12)) > 0.08
    assert _frequency_amplitude(steady, 360) < 0.015


@pytest.mark.parametrize("pitch", (-2, 6, 12))
def test_monster_preserves_layer_spacing_at_adjusted_pitch(pitch: int) -> None:
    processor = VoiceEffectProcessor(_float_format(), VoiceEffectSettings("monster", pitch))
    output = array("f")
    output.frombytes(processor.process(_tone(360).tobytes()))
    steady = output[_RATE // 8:]
    assert _frequency_amplitude(steady, 360 * 2 ** ((pitch - 6) / 12)) > 0.06
    assert _frequency_amplitude(steady, 360 * 2 ** ((pitch - 12) / 12)) > 0.018


def test_echo_repeats_shifted_voice() -> None:
    processor = VoiceEffectProcessor(_float_format(), VoiceEffectSettings("echo", 12))
    data = _tone(360).tobytes() + bytes(_RATE * 2)
    output = array("f")
    output.frombytes(processor.process(data))
    echo_only = output[round(_RATE * 0.30):round(_RATE * 0.35)]
    assert _frequency_amplitude(echo_only, 720) > 0.02
    assert _frequency_amplitude(echo_only, 360) < 0.005


@pytest.mark.parametrize(("effect", "expected_frequency"), (("radio", 720), ("robot", 765)))
def test_radio_and_robot_color_the_shifted_voice(effect: VoiceEffect, expected_frequency: int) -> None:
    processor = VoiceEffectProcessor(_float_format(), VoiceEffectSettings(effect, 12))
    output = array("f")
    output.frombytes(processor.process(_tone(360).tobytes()))
    steady = output[_RATE // 8:]
    assert _frequency_amplitude(steady, expected_frequency) > 0.025
    assert _frequency_amplitude(steady, 360) < 0.01
