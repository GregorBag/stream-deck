#include "fader_position.h"

#include <cassert>
#include <cmath>

int main() {
  int codes_by_percent[101] = {};
  int previous_position = 0;
  for (int adc = 0; adc <= 1023; ++adc) {
    const int position = fader_position(adc);
    assert(position >= previous_position && position <= 1023);
    previous_position = position;
    const int percent = static_cast<int>(std::lround(position * 100.0 / 1023));
    ++codes_by_percent[percent];
  }

  assert(fader_position(16) == 0);
  assert(fader_position(1007) == 1023);
  assert(codes_by_percent[0] == 17);
  assert(codes_by_percent[100] == 17);
  for (int percent = 1; percent < 100; ++percent) {
    assert(codes_by_percent[percent] == 10);
  }
}
