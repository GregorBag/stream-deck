#include "fader_position.h"

#include <cassert>
#include <cmath>

int position_percent(int position) {
  return static_cast<int>(std::lround(position * 100.0 / 1023));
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

  check_position_confirmation();
}
