#include <Arduino.h>
#include <Adafruit_NeoPixel.h>
#include <string.h>

namespace {

constexpr uint8_t row_pins[] = {8, 7, 6, 3};
constexpr uint8_t sound_column_pins[] = {10, 9};
constexpr uint8_t mute_column_pin = 5;
constexpr uint8_t preset_column_pin = 4;
constexpr uint8_t row_count = sizeof(row_pins);
constexpr uint8_t sound_column_count = sizeof(sound_column_pins);
constexpr uint8_t sound_button_count = row_count * sound_column_count;
constexpr uint8_t preset_button_offset = sound_button_count + row_count;
constexpr uint8_t button_count = preset_button_offset + row_count;
constexpr unsigned long debounce_ms = 25;
constexpr uint8_t fader_pins[] = {A0, A1, A2, A3};
constexpr unsigned long fader_interval_ms = 5;
constexpr uint8_t fader_sample_count = 5;
constexpr int fader_threshold = 10;
constexpr char hello[] = "HELLO DJ_POLTORASHKA 1";
constexpr uint8_t max_line_length = 192;
constexpr uint8_t led_data_pin = 2;
constexpr uint8_t perimeter_led_count = 8;
constexpr uint8_t rgb_components = 3;
constexpr uint8_t frame_component_count = (perimeter_led_count + button_count) * rgb_components;
constexpr unsigned long serial_idle_us = 2000;

// SW numbers in physical order from DIN.
constexpr uint8_t button_led_order[button_count] = {
  13, 14, 15, 16,
  12, 11, 10, 9,
   8,  6,  4, 2,
   7,  5,  3, 1,
};
Adafruit_NeoPixel button_leds(button_count, led_data_pin, NEO_GRB + NEO_KHZ800);

uint16_t raw_buttons = 0;
uint16_t stable_buttons = 0;
int fader_values[sizeof(fader_pins)] = {};
int fader_samples[sizeof(fader_pins)][fader_sample_count] = {};
uint8_t fader_sample_index = 0;
unsigned long last_fader_scan = 0;
unsigned long changed_at[button_count] = {};
bool session_started = false;
char serial_line[max_line_length + 1];
uint8_t serial_length = 0;
bool discard_line = false;
bool led_update_pending = false;
unsigned long last_serial_byte_at = 0;

uint16_t scan_buttons() {
  uint16_t buttons = 0;
  for (uint8_t row = 0; row < row_count; ++row) {
    pinMode(row_pins[row], OUTPUT);
    delayMicroseconds(10);
    for (uint8_t column = 0; column < sound_column_count; ++column) {
      if (digitalRead(sound_column_pins[column]) == LOW) {
        buttons |= 1u << (row * sound_column_count + column);
      }
    }
    if (digitalRead(mute_column_pin) == LOW) {
      buttons |= 1u << (sound_button_count + row);
    }
    if (digitalRead(preset_column_pin) == LOW) {
      // The top preset button is on the last scanned row.
      const uint8_t preset_index = row_count - 1 - row;
      buttons |= 1u << (preset_button_offset + preset_index);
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
  for (const int value : fader_values) {
    Serial.print(value);
    Serial.print(' ');
  }
  Serial.println(mask);
}

bool scan_faders(bool initial) {
  bool changed = false;
  for (uint8_t index = 0; index < sizeof(fader_pins); ++index) {
    const int sample = analogRead(fader_pins[index]);
    auto& samples = fader_samples[index];
    if (initial) {
      for (int& reading : samples) {
        reading = sample;
      }
    }
    samples[fader_sample_index] = sample;
    int sum = 0;
    for (const int reading : samples) {
      sum += reading;
    }
    const int value = sum / fader_sample_count;
    const int previous = fader_values[index];
    if (initial || abs(value - previous) >= fader_threshold
        || (value != previous && (value == 0 || value == 1023))) {
      fader_values[index] = value;
      changed = true;
    }
  }
  fader_sample_index = (fader_sample_index + 1) % fader_sample_count;
  return changed;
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

void receive_led_frame(const char* field) {
  const char* colors = field;
  uint8_t brightness = 0;
  while (*colors >= '0' && *colors <= '9') {
    const uint16_t value = brightness * 10u + (*colors - '0');
    if (value > 50) {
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

  for (uint8_t pixel = 0; pixel < button_count; ++pixel) {
    const uint8_t component = (perimeter_led_count + button_led_order[pixel] - 1) * rgb_components;
    button_leds.setPixelColor(pixel, rgb[component], rgb[component + 1], rgb[component + 2]);
  }
  led_update_pending = true;
}

void handle_line(const char* line) {
  if (strcmp(line, hello) == 0) {
    session_started = true;
    scan_faders(true);
    last_fader_scan = millis();
    Serial.println(hello);
    send_state();
    return;
  }

  if (!session_started) {
    return;
  }
  if (strncmp(line, "LEDS ", 5) == 0) {
    receive_led_frame(line + 5);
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
  for (const uint8_t pin : row_pins) {
    pinMode(pin, INPUT);
    digitalWrite(pin, LOW);
  }
  for (const uint8_t pin : sound_column_pins) {
    pinMode(pin, INPUT_PULLUP);
  }
  pinMode(mute_column_pin, INPUT_PULLUP);
  pinMode(preset_column_pin, INPUT_PULLUP);
  raw_buttons = stable_buttons = scan_buttons();
  button_leds.begin();
  button_leds.show();
  Serial.begin(115200);
  Serial.println(hello);
}

void loop() {
  const bool buttons_changed = update_buttons();
  bool faders_changed = false;
  const unsigned long now = millis();
  if (now - last_fader_scan >= fader_interval_ms) {
    last_fader_scan = now;
    faders_changed = scan_faders(false);
  }
  if (session_started && (buttons_changed || faders_changed)) {
    send_state();
  }
  receive_serial();
  // Pixel updates temporarily disable interrupts, so wait for a gap in serial traffic.
  if (led_update_pending && micros() - last_serial_byte_at >= serial_idle_us) {
    button_leds.show();
    led_update_pending = false;
  }
}
