#pragma once

inline int fader_position(int adc_value) {
  constexpr int adc_max = 1023;
  constexpr int endpoint_codes = 17;
  constexpr int codes_per_percent = 10;

  if (adc_value < endpoint_codes) {
    return 0;
  }
  if (adc_value > adc_max - endpoint_codes) {
    return adc_max;
  }

  const int percent = 1 + (adc_value - endpoint_codes) / codes_per_percent;
  return static_cast<int>((static_cast<long>(percent) * adc_max + 50) / 100);
}
