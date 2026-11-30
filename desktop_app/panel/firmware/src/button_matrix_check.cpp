#include "Arduino.h"
#include <Adafruit_NeoPixel.h>

#define I1 10
#define I2 9
#define I3 5
#define I4 4

#define O1 8
#define O2 7
#define O3 6
#define O4 3

#define LED_PIN 2
#define NUM_LEDS 4
#define LED_BRIGHTNESS 50

Adafruit_NeoPixel strip(NUM_LEDS, LED_PIN, NEO_GRB + NEO_KHZ800);

const byte ROWS = 4;
const byte COLS = 4;

const byte rowPins[ROWS] = {O1, O2, O3, O4};
const byte colPins[COLS] = {I1, I2, I3, I4};

void printMatrix();
void updateLeds();

bool keyStates[ROWS][COLS] = {false};

void setup() {
  Serial.begin(9600);

  strip.begin();
  strip.setBrightness(LED_BRIGHTNESS);
  updateLeds();

  for (byte r = 0; r < ROWS; r++) {
    pinMode(rowPins[r], OUTPUT);
    digitalWrite(rowPins[r], HIGH);
  }

  for (byte c = 0; c < COLS; c++) {
    pinMode(colPins[c], INPUT_PULLUP);
  }
}

void loop() {
  bool stateChanged = false;

  for (byte r = 0; r < ROWS; r++) {
    digitalWrite(rowPins[r], LOW);
    delayMicroseconds(10);

    for (byte c = 0; c < COLS; c++) {
      bool isPressed = (digitalRead(colPins[c]) == LOW);

      if (isPressed != keyStates[r][c]) {
        keyStates[r][c] = isPressed;
        stateChanged = true;
      }
    }

    digitalWrite(rowPins[r], HIGH);
  }

  if (stateChanged) {
    updateLeds();
    printMatrix();
    delay(30);
  }
}

void updateLeds() {
  const byte preset_row = ROWS - 1;

  uint32_t colorCyan = strip.Color(0, 180, 255);
  uint32_t colorGreen = strip.Color(255, 0, 0);

  for (byte column = 0; column < COLS; ++column) {
    const byte ledIndex = (COLS - 1) - column;

    if (keyStates[preset_row][column]) {
      strip.setPixelColor(ledIndex, colorGreen);
    } else {
      strip.setPixelColor(ledIndex, colorCyan);
    }
  }

  strip.show();
}

void printMatrix() {
  Serial.println("\n\n\n");

  for (byte r = 0; r < ROWS; r++) {
    for (byte c = 0; c < COLS; c++) {
      if (keyStates[r][c]) {
        Serial.print("[X] ");
      } else {
        Serial.print("[ ] ");
      }
    }
    Serial.println();
  }
}
