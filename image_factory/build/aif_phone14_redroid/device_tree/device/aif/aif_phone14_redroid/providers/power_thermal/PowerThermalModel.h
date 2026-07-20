/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#pragma once

#include <cstdint>
#include <istream>

namespace aif::power {

enum class ChargingScenario {
    UNPLUGGED,
    USB_SLOW,
    USB_FAST,
    WIRELESS,
};

enum class ThermalSeverity : int32_t {
    NONE = 0,
    LIGHT = 1,
    MODERATE = 2,
    SEVERE = 3,
    CRITICAL = 4,
    EMERGENCY = 5,
    SHUTDOWN = 6,
};

struct ModelConfig {
    double initialCapacityPercent = 82.0;
    double designCapacityMah = 5000.0;
    double nominalVoltageVolts = 3.85;
    double ambientCelsius = 25.0;
    double idlePowerWatts = 0.65;
    double maxLoadPowerWatts = 5.5;
    int32_t initialCycleCount = 37;
    ChargingScenario initialScenario = ChargingScenario::UNPLUGGED;

    static ModelConfig FromKeyValue(std::istream& input);
};

struct EnvironmentSnapshot {
    double capacityPercent;
    int32_t chargeCounterUah;
    int32_t fullChargeUah;
    int32_t voltageMillivolts;
    int32_t currentMicroamps;
    int32_t averageCurrentMicroamps;
    int32_t cycleCount;
    int64_t remainingEnergyNwh;
    double batteryCelsius;
    double cpuCelsius;
    double skinCelsius;
    double normalizedLoad;
    ChargingScenario chargingScenario;
    ThermalSeverity cpuSeverity;
    ThermalSeverity batterySeverity;
    ThermalSeverity skinSeverity;
    int64_t cpuCoolingPowerLimitMw;
    int64_t cpuPowerMw;
    int64_t coolingTimeWindowMs;
    int64_t monotonicTimestampNs;
};

class PowerThermalModel {
  public:
    explicit PowerThermalModel(ModelConfig config);

    EnvironmentSnapshot advance(double elapsedSeconds, double normalizedLoad,
                                ChargingScenario scenario, int64_t monotonicTimestampNs);
    EnvironmentSnapshot snapshot() const;

  private:
    EnvironmentSnapshot makeSnapshot() const;

    ModelConfig mConfig;
    double mCapacityPercent;
    double mBatteryCelsius;
    double mCpuCelsius;
    double mSkinCelsius;
    double mAverageCurrentMicroamps = 0.0;
    double mDischargedMah = 0.0;
    double mNormalizedLoad = 0.0;
    ChargingScenario mScenario;
    int32_t mCurrentMicroamps = 0;
    int32_t mVoltageMillivolts = 0;
    int64_t mMonotonicTimestampNs = 0;
};

ChargingScenario ParseChargingScenario(const char* value,
                                       ChargingScenario fallback);
const char* ChargingScenarioName(ChargingScenario scenario);

}  // namespace aif::power
