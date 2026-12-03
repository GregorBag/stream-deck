#include <Arduino.h>
#include <math.h>
#include <Adafruit_NeoPixel.h>
#include <string.h>

#include "fader_calibration_store.h"
#include "fader_position.h"

namespace {

constexpr uint8_t row_pins[] = {10, 9, 5, 4}; // {8, 7, 6, 3};
constexpr uint8_t column_pins[] = {8, 7, 6, 3}; // {10, 9, 5, 4};
constexpr uint8_t row_count = sizeof(row_pins);
constexpr uint8_t column_count = sizeof(column_pins);
constexpr uint8_t button_count = row_count * column_count;
constexpr uint8_t button_numbers[row_count][column_count] = {
  {1, 3, 5, 7},      // O1: sound
  {2, 4, 6, 8},      // O2: sound
  {9, 10, 11, 12},   // O3: mute
  {16, 15, 14, 13},  // O4: preset
};
constexpr unsigned long debounce_ms = 25;
constexpr uint8_t fader_pins[] = {A0, A1, A2, A3};
constexpr uint8_t fader_count = sizeof(fader_pins);
static_assert(fader_count == FaderCalibrationStore::fader_count, "Calibration must cover all faders");
constexpr unsigned long fader_interval_ms = 5;
constexpr uint8_t fader_sample_count = 8;
constexpr int calibration_max_sample_spread = 16;
constexpr char hello[] = "HELLO DJ_POLTORASHKA 1";
constexpr uint8_t max_line_length = 192;
constexpr uint8_t led_data_pin = 2;
constexpr uint8_t perimeter_led_count = 8;
constexpr uint8_t led_count = button_count + perimeter_led_count;
constexpr uint8_t rgb_components = 3;
constexpr uint8_t frame_component_count = led_count * rgb_components;
constexpr unsigned long serial_idle_us = 2000;
constexpr unsigned long connection_timeout_ms = 2000;
constexpr unsigned long standby_period_ms = 1000;
constexpr unsigned long standby_frame_ms = 10;
constexpr uint8_t fade_steps = 90;
constexpr unsigned long fade_step_ms = 10;

// SW numbers in physical order from DIN.
constexpr uint8_t button_led_order[button_count] = {
  13, 14, 15, 16,
  12, 11, 10, 9,
   8,  6,  4, 2,
   7,  5,  3, 1,
};
Adafruit_NeoPixel panel_leds(led_count, led_data_pin, NEO_GRB + NEO_KHZ800);

uint16_t raw_buttons = 0;
uint16_t stable_buttons = 0;
FaderPositionFilter fader_positions[fader_count];
int fader_samples[fader_count][fader_sample_count] = {};
FaderCalibrationStore fader_calibration;
enum class CalibrationStage { Idle, Low, High };
CalibrationStage calibration_stage = CalibrationStage::Idle;
enum class FaderScan { Initial, AfterCalibration, Regular };
int calibration_minimums[fader_count] = {};
uint8_t fader_sample_index = 0;
unsigned long last_fader_scan = 0;
unsigned long changed_at[button_count] = {};
bool session_started = false;
char serial_line[max_line_length + 1];
uint8_t serial_length = 0;
bool discard_line = false;
bool led_update_pending = false;
unsigned long last_serial_byte_at = 0;
unsigned long last_ping_at = 0;
unsigned long standby_started_at = 0;
uint8_t white_level = 128;  // Default brightness is 50%.
uint8_t standby_frame = 0;
uint8_t standby_level = 0;
uint8_t target_rgb[frame_component_count] = {};
bool awaiting_led_frame = true;
unsigned long fade_started_at = 0;
uint8_t fade_step = fade_steps;

void set_standby_perimeter(uint8_t level) {
  standby_level = level;
  panel_leds.fill(panel_leds.Color(level, level, level), button_count, perimeter_led_count);
  led_update_pending = true;
}

void enter_standby(unsigned long now) {
  session_started = false;
  calibration_stage = CalibrationStage::Idle;
  standby_started_at = now;
  standby_frame = 0;
  set_standby_perimeter(white_level);
}

void update_standby_perimeter(unsigned long now) {
  const unsigned long phase_ms = (now - standby_started_at) % standby_period_ms;
  const uint8_t frame = phase_ms / standby_frame_ms;
  if (frame == standby_frame) {
    return;
  }
  standby_frame = frame;
  const float angle = TWO_PI * (frame * standby_frame_ms) / standby_period_ms;
  const uint8_t level = static_cast<uint8_t>(white_level * (1.0f + cosf(angle)) * 0.5f + 0.5f);
  if (level != standby_level) {
    set_standby_perimeter(level);
  }
}

uint16_t scan_buttons() {
  uint16_t buttons = 0;
  for (uint8_t row = 0; row < row_count; ++row) {
    pinMode(row_pins[row], OUTPUT);
    delayMicroseconds(10);
    for (uint8_t column = 0; column < column_count; ++column) {
      if (digitalRead(column_pins[column]) == LOW) {
        buttons |= 1u << (button_numbers[row][column] - 1);
      }
    }
    pinMode(row_pins[row], INPUT);
  }
  return buttons;
}

void send_state() {
  constexpr char hex_digits[] = "0123456789ABCDEF";
  char mask[] = "0000";
  uint16_t buttons = stable_buttons;
  for (uint8_t remaining = 4; remaining > 0; --remaining) {
    mask[remaining - 1] = hex_digits[buttons & 0x0F];
    buttons >>= 4;
  }

  Serial.print(F("STATE "));
  for (const FaderPositionFilter& fader : fader_positions) {
    Serial.print(fader.position());
    Serial.print(' ');
  }
  Serial.println(mask);
}

bool scan_faders(FaderScan scan) {
  bool changed = false;
  for (uint8_t index = 0; index < fader_count; ++index) {
    const int sample = analogRead(fader_pins[index]);
    auto& samples = fader_samples[index];
    if (scan == FaderScan::Initial) {
      for (int& reading : samples) {
        reading = sample;
      }
    }
    samples[fader_sample_index] = sample;
    if (calibration_stage != CalibrationStage::Idle) {
      continue;
    }
    int sum = 0;
    for (const int reading : samples) {
      sum += reading;
    }
    const int normalized = normalize_fader(sum / fader_sample_count, fader_calibration.range(index));
    auto& fader = fader_positions[index];
    if (scan == FaderScan::Regular) {
      changed = fader.update(normalized) || changed;
    } else {
      fader.reset(normalized);
    }
  }
  fader_sample_index = (fader_sample_index + 1) % fader_sample_count;
  return changed;
}

bool capture_faders(int (&positions)[fader_count]) {
  for (uint8_t index = 0; index < fader_count; ++index) {
    int smallest = 1023;
    int largest = 0;
    int sum = 0;
    for (const int sample : fader_samples[index]) {
      smallest = min(smallest, sample);
      largest = max(largest, sample);
      sum += sample;
    }
    if (largest - smallest > calibration_max_sample_spread) {
      return false;
    }
    positions[index] = sum / fader_sample_count;
  }
  return true;
}

void finish_calibration(const __FlashStringHelper* reply) {
  calibration_stage = CalibrationStage::Idle;
  scan_faders(FaderScan::AfterCalibration);
  Serial.println(reply);
  send_state();
}

void handle_calibration(const char* command) {
  if (strcmp(command, "START") == 0) {
    calibration_stage = CalibrationStage::Low;
    Serial.println(F("CAL READY"));
    return;
  }
  if (strcmp(command, "CANCEL") == 0) {
    finish_calibration(F("CAL CANCELLED"));
    return;
  }

  const bool low = strcmp(command, "LOW") == 0;
  const bool high = strcmp(command, "HIGH") == 0;
  if ((low && calibration_stage != CalibrationStage::Low)
      || (high && calibration_stage != CalibrationStage::High) || (!low && !high)) {
    Serial.println(F("CAL BAD_STATE"));
    return;
  }
  int positions[fader_count];
  if (!capture_faders(positions)) {
    Serial.println(F("CAL UNSTABLE"));
    return;
  }
  if (low) {
    memcpy(calibration_minimums, positions, sizeof(calibration_minimums));
    calibration_stage = CalibrationStage::High;
    Serial.println(F("CAL LOW_OK"));
    return;
  }

  FaderRange ranges[fader_count];
  for (uint8_t index = 0; index < fader_count; ++index) {
    ranges[index] = {calibration_minimums[index], positions[index]};
    if (!valid_fader_range(ranges[index])) {
      calibration_stage = CalibrationStage::Low;
      Serial.println(F("CAL RANGE_ERROR"));
      return;
    }
  }
  if (!fader_calibration.save(ranges)) {
    Serial.println(F("CAL STORAGE_ERROR"));
    return;
  }
  finish_calibration(F("CAL SAVED"));
}

bool update_buttons() {
  const uint16_t sampled_buttons = scan_buttons();
  const unsigned long now = millis();
  const uint16_t previous_buttons = stable_buttons;

  for (uint8_t index = 0; index < button_count; ++index) {
    const uint16_t bit = 1u << index;
    if ((sampled_buttons ^ raw_buttons) & bit) {
      changed_at[index] = now;
    } else if (((sampled_buttons ^ stable_buttons) & bit)
               && now - changed_at[index] >= debounce_ms) {
      stable_buttons ^= bit;
    }
  }
  raw_buttons = sampled_buttons;

  return stable_buttons != previous_buttons;
}

int8_t hex_value(char digit) {
  if (digit >= '0' && digit <= '9') {
    return digit - '0';
  }
  if (digit >= 'A' && digit <= 'F') {
    return digit - 'A' + 10;
  }
  if (digit >= 'a' && digit <= 'f') {
    return digit - 'a' + 10;
  }
  return -1;
}

void render_connected_lighting(uint8_t step) {
  for (uint8_t pixel = 0; pixel < led_count; ++pixel) {
    const uint8_t logical_pixel = pixel < button_count
        ? perimeter_led_count + button_led_order[pixel] - 1 : pixel - button_count;
    const uint8_t* rgb = &target_rgb[logical_pixel * rgb_components];
    panel_leds.setPixelColor(pixel, rgb[0] * step / fade_steps,
                            rgb[1] * step / fade_steps, rgb[2] * step / fade_steps);
  }
  fade_step = step;
  led_update_pending = true;
}

void receive_led_frame(const char* field) {
  const char* colors = field;
  uint8_t brightness = 0;
  while (*colors >= '0' && *colors <= '9') {
    const uint16_t value = brightness * 10u + (*colors - '0');
    if (value > 100) {
      return;
    }
    brightness = value;
    ++colors;
  }
  if (colors == field || *colors != ' ' || strlen(colors + 1) != 2u * frame_component_count) {
    return;
  }
  ++colors;

  // Match Python's round() for exact half values in the protocol.
  const uint16_t scaled = 255u * brightness;
  uint8_t limit = scaled / 100u;
  const uint8_t remainder = scaled % 100u;
  if (remainder > 50 || (remainder == 50 && limit % 2u != 0)) {
    ++limit;
  }

  uint8_t rgb[frame_component_count];
  for (uint8_t component = 0; component < frame_component_count; ++component) {
    const int8_t high = hex_value(colors[2u * component]);
    const int8_t low = hex_value(colors[2u * component + 1]);
    if (high < 0 || low < 0) {
      return;
    }
    const uint8_t value = high * 16 + low;
    if (value > limit) {
      return;
    }
    rgb[component] = value;
  }

  memcpy(target_rgb, rgb, sizeof(target_rgb));
  white_level = limit;
  if (awaiting_led_frame) {
    fade_started_at = millis();
    fade_step = 0;
    awaiting_led_frame = false;
  }
  render_connected_lighting(fade_step);
}

void handle_line(const char* line) {
  if (strcmp(line, hello) == 0) {
    session_started = true;
    calibration_stage = CalibrationStage::Idle;
    awaiting_led_frame = true;
    panel_leds.clear();
    led_update_pending = true;
    last_ping_at = millis();
    scan_faders(FaderScan::Initial);
    last_fader_scan = millis();
    Serial.println(hello);
    send_state();
    return;
  }

  if (!session_started) {
    return;
  }
  if (strcmp(line, "BYE") == 0) {
    panel_leds.clear();
    enter_standby(millis());
    return;
  }
  if (strncmp(line, "LEDS ", 5) == 0) {
    receive_led_frame(line + 5);
    return;
  }
  if (strncmp(line, "CAL ", 4) == 0) {
    handle_calibration(line + 4);
    return;
  }
  if (strncmp(line, "PING ", 5) != 0 || line[5] == '\0') {
    return;
  }

  uint32_t sequence = 0;
  for (const char* digit = line + 5; *digit != '\0'; ++digit) {
    if (*digit < '0' || *digit > '9') {
      return;
    }
    sequence = sequence * 10u + (*digit - '0');
    if (sequence > 65535u) {
      return;
    }
  }
  last_ping_at = millis();
  Serial.print(F("PONG "));
  Serial.println(sequence);
}

void receive_serial() {
  while (Serial.available() > 0) {
    const char value = static_cast<char>(Serial.read());
    last_serial_byte_at = micros();
    if (value == '\n') {
      if (!discard_line) {
        if (serial_length > 0 && serial_line[serial_length - 1] == '\r') {
          --serial_length;
        }
        serial_line[serial_length] = '\0';
        handle_line(serial_line);
      }
      serial_length = 0;
      discard_line = false;
    } else if (serial_length == max_line_length || value == '\0') {
      discard_line = true;
    } else if (!discard_line) {
      serial_line[serial_length++] = value;
    }
  }
}

} // namespace

void setup() {
  fader_calibration.load();
  for (const uint8_t pin : row_pins) {
    pinMode(pin, INPUT);
    digitalWrite(pin, LOW);
  }
  for (const uint8_t pin : column_pins) {
    pinMode(pin, INPUT_PULLUP);
  }
  raw_buttons = stable_buttons = scan_buttons();
  panel_leds.begin();
  // Start at the dark point of the standby cycle when power is first applied.
  standby_started_at = millis() - standby_period_ms / 2;
  set_standby_perimeter(0);
  Serial.begin(115200);
  Serial.println(hello);
}

void loop() {
  const bool buttons_changed = update_buttons();
  bool faders_changed = false;
  const unsigned long now = millis();
  if (now - last_fader_scan >= fader_interval_ms) {
    last_fader_scan = now;
    faders_changed = scan_faders(FaderScan::Regular);
  }
  if (session_started && (buttons_changed || faders_changed)) {
    send_state();
  }
  receive_serial();
  const unsigned long lighting_time = millis();
  if (session_started && lighting_time - last_ping_at >= connection_timeout_ms) {
    enter_standby(lighting_time);
  }
  if (!session_started) {
    update_standby_perimeter(lighting_time);
  } else if (!awaiting_led_frame && fade_step < fade_steps) {
    const unsigned long elapsed_steps = (lighting_time - fade_started_at) / fade_step_ms;
    const uint8_t step = elapsed_steps < fade_steps ? elapsed_steps : fade_steps;
    if (step != fade_step) {
      render_connected_lighting(step);
    }
  }
  // Pixel updates temporarily disable interrupts, so wait for a gap in serial traffic.
  if (led_update_pending && micros() - last_serial_byte_at >= serial_idle_us) {
    panel_leds.show();
    led_update_pending = false;
  }
}
