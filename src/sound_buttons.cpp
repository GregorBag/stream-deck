#include <Arduino.h>
#include <string.h>

namespace {

constexpr uint8_t row_pins[] = {8, 7, 6, 3};
constexpr uint8_t column_pins[] = {10, 9};
constexpr uint8_t row_count = sizeof(row_pins);
constexpr uint8_t column_count = sizeof(column_pins);
constexpr uint8_t button_count = row_count * column_count;
constexpr unsigned long debounce_ms = 25;
constexpr char hello[] = "HELLO DJ_POLTORASHKA 1";
constexpr uint8_t max_line_length = 192;

uint8_t raw_buttons = 0;
uint8_t stable_buttons = 0;
unsigned long changed_at[button_count] = {};
bool session_started = false;
char serial_line[max_line_length + 1];
uint8_t serial_length = 0;
bool discard_line = false;

uint8_t scan_buttons() {
  uint8_t buttons = 0;
  for (uint8_t row = 0; row < row_count; ++row) {
    pinMode(row_pins[row], OUTPUT);
    delayMicroseconds(10);
    for (uint8_t column = 0; column < column_count; ++column) {
      if (digitalRead(column_pins[column]) == LOW) {
        buttons |= 1u << (row * column_count + column);
      }
    }
    pinMode(row_pins[row], INPUT);
  }
  return buttons;
}

void send_state() {
  // Version 1 requires four fader fields. Fixed positions do not move the faders.
  Serial.print(F("STATE 0 0 0 0 00"));
  if (stable_buttons < 0x10) {
    Serial.print('0');
  }
  Serial.println(stable_buttons, HEX);
}

void update_buttons() {
  const uint8_t sampled_buttons = scan_buttons();
  const unsigned long now = millis();
  const uint8_t previous_buttons = stable_buttons;

  for (uint8_t index = 0; index < button_count; ++index) {
    const uint8_t bit = 1u << index;
    if ((sampled_buttons ^ raw_buttons) & bit) {
      changed_at[index] = now;
    } else if (((sampled_buttons ^ stable_buttons) & bit)
               && now - changed_at[index] >= debounce_ms) {
      stable_buttons ^= bit;
    }
  }
  raw_buttons = sampled_buttons;

  if (stable_buttons != previous_buttons && session_started) {
    send_state();
  }
}

void handle_line(const char* line) {
  if (strcmp(line, hello) == 0) {
    session_started = true;
    Serial.println(hello);
    send_state();
    return;
  }

  if (!session_started || strncmp(line, "PING ", 5) != 0 || line[5] == '\0') {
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
  for (const uint8_t pin : column_pins) {
    pinMode(pin, INPUT_PULLUP);
  }
  raw_buttons = stable_buttons = scan_buttons();
  Serial.begin(115200);
  Serial.println(hello);
}

void loop() {
  update_buttons();
  receive_serial();
}
