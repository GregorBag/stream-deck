#pragma once

#include <EEPROM.h>
#include <stddef.h>
#include <string.h>
#include <util/crc16.h>

#include "fader_position.h"

class FaderCalibrationStore {
public:
  static constexpr uint8_t fader_count = 4;

  void load() {
    Record first;
    Record second;
    const bool first_valid = read(0, first);
    const bool second_valid = read(1, second);
    if (second_valid && (!first_valid || static_cast<uint16_t>(second.generation - first.generation) < 0x8000u)) {
      active_ = second;
      slot_ = 1;
    } else if (first_valid) {
      active_ = first;
      slot_ = 0;
    }
  }

  FaderRange range(uint8_t index) const {
    return active_.ranges[index];
  }

  bool save(const FaderRange (&ranges)[fader_count]) {
    for (const FaderRange range : ranges) {
      if (!valid_fader_range(range)) {
        return false;
      }
    }
    if (memcmp(active_.ranges, ranges, sizeof(active_.ranges)) == 0) {
      return true;
    }
    Record record = active_;
    memcpy(record.ranges, ranges, sizeof(record.ranges));
    ++record.generation;
    record.checksum = checksum(record);

    // Keep the previous slot valid until the replacement has been verified.
    const uint8_t slot = 1 - slot_;
    const int address = slot_address(slot);
    EEPROM.update(address, 0);
    if (EEPROM.read(address) != 0) {
      return false;
    }
    EEPROM.put(address + 1, record);
    Record written;
    EEPROM.get(address + 1, written);
    if (memcmp(&written, &record, sizeof(record)) != 0) {
      return false;
    }
    EEPROM.update(address, record_marker);
    if (EEPROM.read(address) != record_marker) {
      return false;
    }
    active_ = record;
    slot_ = slot;
    return true;
  }

private:
  struct Record {
    FaderRange ranges[fader_count];
    uint16_t generation;
    uint16_t checksum;
  };

  static constexpr uint8_t record_marker = 0xa1;

  static int slot_address(uint8_t slot) {
    return slot * (1 + sizeof(Record));
  }

  static uint16_t checksum(const Record& record) {
    const auto* bytes = reinterpret_cast<const uint8_t*>(&record);
    uint16_t crc = 0xffff;
    for (size_t index = 0; index < offsetof(Record, checksum); ++index) {
      crc = _crc16_update(crc, bytes[index]);
    }
    return crc;
  }

  static bool read(uint8_t slot, Record& record) {
    const int address = slot_address(slot);
    if (EEPROM.read(address) != record_marker) {
      return false;
    }
    EEPROM.get(address + 1, record);
    if (record.checksum != checksum(record)) {
      return false;
    }
    for (const FaderRange range : record.ranges) {
      if (!valid_fader_range(range)) {
        return false;
      }
    }
    return true;
  }

  Record active_ = {{{0, 1023}, {0, 1023}, {0, 1023}, {0, 1023}}, 0, 0};
  uint8_t slot_ = 1;
};
