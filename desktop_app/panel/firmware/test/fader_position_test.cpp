#include "fader_position.h"

#include <cassert>
#include <cmath>

int position_percent(int position) {
  return static_cast<int>(std::lround(position * 100.0 / 1023));
}

void check_slow_sweep(FaderRange range) {
  int position = 0;
  for (int adc = range.minimum; adc <= range.maximum; ++adc) {
    const int previous_percent = position_percent(position);
    position = fader_position_with_hysteresis(normalize_fader(adc, range), position);
    const int step = position_percent(position) - previous_percent;
    assert(step == 0 || step == 1);
  }
  assert(position == 1023);

  for (int adc = range.maximum; adc >= range.minimum; --adc) {
    const int previous_percent = position_percent(position);
    position = fader_position_with_hysteresis(normalize_fader(adc, range), position);
    const int step = previous_percent - position_percent(position);
    assert(step == 0 || step == 1);
  }
  assert(position == 0);
}

void check_position_confirmation() {
  constexpr int scans_before_confirmation = 3;
  FaderPositionFilter fader;
  fader.reset(1005);
  assert(position_percent(fader.position()) == 99);

  for (int attempt = 0; attempt < 4; ++attempt) {
    for (int scan = 0; scan < scans_before_confirmation; ++scan) {
      assert(!fader.update(1011));
    }
    assert(!fader.update(1006));
  }
  assert(position_percent(fader.position()) == 99);

  for (int scan = 0; scan < scans_before_confirmation; ++scan) {
    assert(!fader.update(1011));
  }
  assert(fader.update(1011));
  assert(fader.position() == 1023);

  for (int scan = 0; scan < scans_before_confirmation; ++scan) {
    assert(!fader.update(1002));
  }
  fader.reset(1023);
  for (int scan = 0; scan < scans_before_confirmation; ++scan) {
    assert(!fader.update(1002));
  }
  assert(fader.update(1002));
  assert(position_percent(fader.position()) == 99);

  for (int scan = 0; scan < scans_before_confirmation; ++scan) {
    assert(!fader.update(1011));
  }
  for (int scan = 0; scan < scans_before_confirmation; ++scan) {
    assert(!fader.update(990));
  }
  assert(fader.update(990));
  assert(position_percent(fader.position()) == 98);
}

int main() {
  int codes_by_percent[101] = {};
  int previous_position = 0;
  for (int adc = 0; adc <= 1023; ++adc) {
    const int position = fader_position(adc);
    assert(position >= previous_position && position <= 1023);
    previous_position = position;
    const int percent = position_percent(position);
    ++codes_by_percent[percent];
  }

  assert(fader_position(16) == 0);
  assert(fader_position(1007) == 1023);
  assert(codes_by_percent[0] == 17);
  assert(codes_by_percent[100] == 17);
  for (int percent = 1; percent < 100; ++percent) {
    assert(codes_by_percent[percent] == 10);
  }

  const FaderRange calibrated = {132, 900};
  assert(valid_fader_range(calibrated));
  assert(valid_fader_range({0, 128}));
  assert(!valid_fader_range({0, 127}));
  assert(!valid_fader_range({900, 132}));
  assert(!valid_fader_range({-1, 900}));
  assert(!valid_fader_range({132, 1024}));
  assert(normalize_fader(0, calibrated) == 0);
  assert(normalize_fader(132, calibrated) == 0);
  assert(normalize_fader(516, calibrated) == 512);
  assert(normalize_fader(900, calibrated) == 1023);
  assert(normalize_fader(1023, calibrated) == 1023);
  for (int adc = 0; adc <= 1023; ++adc) {
    assert(normalize_fader(adc, {0, 1023}) == adc);
  }

  const int below_boundary = fader_position(506);
  const int above_boundary = fader_position(507);
  assert(below_boundary != above_boundary);
  for (int sample = 503; sample <= 510; ++sample) {
    assert(fader_position_with_hysteresis(sample, below_boundary) == below_boundary);
    assert(fader_position_with_hysteresis(sample, above_boundary) == above_boundary);
  }
  assert(fader_position_with_hysteresis(511, below_boundary) == above_boundary);
  assert(fader_position_with_hysteresis(502, above_boundary) == below_boundary);
  assert(fader_position_with_hysteresis(17, 0) == 0);
  assert(fader_position_with_hysteresis(1006, 1023) == 1023);

  check_slow_sweep({0, 1023});
  check_slow_sweep(calibrated);
  check_slow_sweep({800, 928});
  check_position_confirmation();
}
