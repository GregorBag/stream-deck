#pragma once

struct FaderRange {
  int minimum;
  int maximum;
};

inline bool valid_fader_range(FaderRange range) {
  constexpr int minimum_span = 128;
  return range.minimum >= 0 && range.maximum <= 1023 && range.maximum >= range.minimum
      && range.maximum - range.minimum >= minimum_span;
}

inline int normalize_fader(int adc_value, FaderRange range) {
  if (adc_value <= range.minimum) {
    return 0;
  }
  if (adc_value >= range.maximum) {
    return 1023;
  }
  const int span = range.maximum - range.minimum;
  return static_cast<int>(((adc_value - range.minimum) * 1023L + span / 2) / span);
}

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

inline int fader_position_with_hysteresis(int adc_value, int previous) {
  constexpr int margin = 4;
  const int position = fader_position(adc_value);
  if (position > previous) {
    const int rising = fader_position(adc_value - margin);
    return rising > previous ? rising : previous;
  }
  if (position < previous) {
    const int falling = fader_position(adc_value + margin);
    return falling < previous ? falling : previous;
  }
  return previous;
}

class FaderPositionFilter {
public:
  void reset(int normalized) {
    position_ = fader_position(normalized);
    pending_scans_ = 0;
  }

  bool update(int normalized) {
    constexpr int confirmation_scans = 4;
    const int candidate = fader_position_with_hysteresis(normalized, position_);
    if (candidate > position_) {
      pending_scans_ = pending_scans_ > 0 ? pending_scans_ + 1 : 1;
    } else if (candidate < position_) {
      pending_scans_ = pending_scans_ < 0 ? pending_scans_ - 1 : -1;
    } else {
      pending_scans_ = 0;
    }

    if (pending_scans_ > -confirmation_scans && pending_scans_ < confirmation_scans) {
      return false;
    }
    position_ = candidate;
    pending_scans_ = 0;
    return true;
  }

  int position() const {
    return position_;
  }

private:
  int position_ = 0;
  int pending_scans_ = 0;
};
