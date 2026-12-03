#include <Arduino.h>

void setup() {
  Serial.begin(115200);
}

void loop() {
  const int a0 = analogRead(A0);
  const int a3 = analogRead(A3);

  Serial.print(F("A0="));
  Serial.print(a0);
  Serial.print(F(" A3="));
  Serial.println(a3);

  delay(20);
}
