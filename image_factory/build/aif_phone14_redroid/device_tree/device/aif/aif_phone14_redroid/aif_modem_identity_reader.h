// Copyright 2026 Android Image Factory
// SPDX-License-Identifier: Apache-2.0

#pragma once

#include <cstdint>
#include <string>

namespace aif::modem {

// Reads modem 0 from the canonical restricted userdata identity file.
// The output is cleared and false is returned for every invalid input.
bool ReadImeiForModem(int32_t modem_id, std::string* imei);

namespace internal {

// Exposed only so the source test can exercise all structured-input failures.
bool ParseImeiDocument(const std::string& contents, int32_t modem_id,
                       std::string* imei);

}  // namespace internal
}  // namespace aif::modem
