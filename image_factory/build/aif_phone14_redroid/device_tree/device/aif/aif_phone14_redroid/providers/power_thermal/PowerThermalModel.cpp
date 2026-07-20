/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include "PowerThermalModel.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>

namespace aif::power {
namespace {

std::string Trim(std::string value) {
    const auto first = value.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) {
        return {};
    }
    const auto last = value.find_last_not_of(" \t\r\n");
    return value.substr(first, last - first + 1);
}

double ParseDouble(const std::string& raw, size_t lineNumber) {
    const std::string value = Trim(raw);
    size_t consumed = 0;
    double result = 0.0;
    try {
        result = std::stod(value, &consumed);
    } catch (const std::exception&) {
        throw std::invalid_argument("invalid power value on line " +
                                    std::to_string(lineNumber));
    }
    if (consumed != value.size() || !std::isfinite(result)) {
        throw std::invalid_argument("invalid power value on line " +
                                    std::to_string(lineNumber));
    }
    return result;
}

int32_t ParseInt(const std::string& raw, size_t lineNumber) {
    const std::string value = Trim(raw);
    size_t consumed = 0;
    long result = 0;
    try {
        result = std::stol(value, &consumed);
    } catch (const std::exception&) {
        throw std::invalid_argument("invalid power integer on line " +
                                    std::to_string(lineNumber));
    }
    if (consumed != value.size() || result < 0 ||
        result > std::numeric_limits<int32_t>::max()) {
        throw std::invalid_argument("invalid power integer on line " +
                                    std::to_string(lineNumber));
    }
    return static_cast<int32_t>(result);
}

double ChargeInputWatts(ChargingScenario scenario) {
    switch (scenario) {
        case ChargingScenario::UNPLUGGED:
            return 0.0;
        case ChargingScenario::USB_SLOW:
            return 4.5;
        case ChargingScenario::USB_FAST:
            return 16.0;
        case ChargingScenario::WIRELESS:
            return 8.0;
    }
    return 0.0;
}

double Approach(double current, double target, double elapsedSeconds,
                double timeConstantSeconds) {
    const double ratio = 1.0 - std::exp(-elapsedSeconds / timeConstantSeconds);
    return current + (target - current) * ratio;
}

ThermalSeverity SeverityFor(double temperature, double light, double moderate,
                            double severe, double critical, double emergency,
                            double shutdown) {
    if (temperature >= shutdown) {
        return ThermalSeverity::SHUTDOWN;
    }
    if (temperature >= emergency) {
        return ThermalSeverity::EMERGENCY;
    }
    if (temperature >= critical) {
        return ThermalSeverity::CRITICAL;
    }
    if (temperature >= severe) {
        return ThermalSeverity::SEVERE;
    }
    if (temperature >= moderate) {
        return ThermalSeverity::MODERATE;
    }
    if (temperature >= light) {
        return ThermalSeverity::LIGHT;
    }
    return ThermalSeverity::NONE;
}

double CpuThrottleFactor(ThermalSeverity severity) {
    switch (severity) {
        case ThermalSeverity::NONE:
            return 1.0;
        case ThermalSeverity::LIGHT:
            return 0.85;
        case ThermalSeverity::MODERATE:
            return 0.70;
        case ThermalSeverity::SEVERE:
            return 0.55;
        case ThermalSeverity::CRITICAL:
            return 0.40;
        case ThermalSeverity::EMERGENCY:
            return 0.25;
        case ThermalSeverity::SHUTDOWN:
            return 0.10;
    }
    return 1.0;
}

}  // namespace

ModelConfig ModelConfig::FromKeyValue(std::istream& input) {
    ModelConfig config;
    std::string line;
    size_t lineNumber = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        const std::string cleaned = Trim(line);
        if (cleaned.empty() || cleaned[0] == '#') {
            continue;
        }
        const auto separator = cleaned.find('=');
        if (separator == std::string::npos) {
            throw std::invalid_argument("power config requires key=value on line " +
                                        std::to_string(lineNumber));
        }
        const std::string key = Trim(cleaned.substr(0, separator));
        const std::string value = Trim(cleaned.substr(separator + 1));
        if (key == "initial_capacity_percent") {
            config.initialCapacityPercent = ParseDouble(value, lineNumber);
        } else if (key == "design_capacity_mah") {
            config.designCapacityMah = ParseDouble(value, lineNumber);
        } else if (key == "nominal_voltage_volts") {
            config.nominalVoltageVolts = ParseDouble(value, lineNumber);
        } else if (key == "ambient_celsius") {
            config.ambientCelsius = ParseDouble(value, lineNumber);
        } else if (key == "idle_power_watts") {
            config.idlePowerWatts = ParseDouble(value, lineNumber);
        } else if (key == "max_load_power_watts") {
            config.maxLoadPowerWatts = ParseDouble(value, lineNumber);
        } else if (key == "initial_cycle_count") {
            config.initialCycleCount = ParseInt(value, lineNumber);
        } else if (key == "initial_scenario") {
            config.initialScenario = ParseChargingScenario(value.c_str(),
                                                           ChargingScenario::UNPLUGGED);
            if (std::string(ChargingScenarioName(config.initialScenario)) != value) {
                throw std::invalid_argument("invalid initial_scenario on line " +
                                            std::to_string(lineNumber));
            }
        } else {
            throw std::invalid_argument("unknown power config key on line " +
                                        std::to_string(lineNumber));
        }
    }
    if (config.initialCapacityPercent <= 0.0 || config.initialCapacityPercent > 100.0 ||
        config.designCapacityMah < 500.0 || config.designCapacityMah > 20000.0 ||
        config.nominalVoltageVolts < 3.0 || config.nominalVoltageVolts > 5.0 ||
        config.ambientCelsius < -20.0 || config.ambientCelsius > 60.0 ||
        config.idlePowerWatts <= 0.0 || config.maxLoadPowerWatts <= 0.0) {
        throw std::invalid_argument("power config value is outside supported bounds");
    }
    return config;
}

PowerThermalModel::PowerThermalModel(ModelConfig config)
    : mConfig(config),
      mCapacityPercent(config.initialCapacityPercent),
      mBatteryCelsius(config.ambientCelsius + 3.0),
      mCpuCelsius(config.ambientCelsius + 8.0),
      mSkinCelsius(config.ambientCelsius + 2.0),
      mScenario(config.initialScenario),
      mVoltageMillivolts(static_cast<int32_t>(
              std::lround(3500.0 + 750.0 * config.initialCapacityPercent / 100.0))) {}

EnvironmentSnapshot PowerThermalModel::advance(double elapsedSeconds,
                                                double normalizedLoad,
                                                ChargingScenario scenario,
                                                int64_t monotonicTimestampNs) {
    if (!std::isfinite(elapsedSeconds) || elapsedSeconds < 0.0 ||
        !std::isfinite(normalizedLoad) || monotonicTimestampNs < mMonotonicTimestampNs) {
        throw std::invalid_argument("power model input is invalid or non-monotonic");
    }
    const double requestedLoad = std::clamp(normalizedLoad, 0.0, 1.0);
    const ThermalSeverity previousCpuSeverity =
            SeverityFor(mCpuCelsius, 55.0, 65.0, 75.0, 85.0, 95.0, 105.0);
    const double load = requestedLoad * CpuThrottleFactor(previousCpuSeverity);
    const double devicePowerWatts = mConfig.idlePowerWatts +
                                    mConfig.maxLoadPowerWatts * load;
    const bool chargingInhibitedByTemperature = mBatteryCelsius >= 50.0;
    const double chargingInputWatts = chargingInhibitedByTemperature
                                              ? 0.0
                                              : ChargeInputWatts(scenario) * 0.88;
    double netBatteryWatts = chargingInputWatts - devicePowerWatts;
    if (mCapacityPercent >= 100.0 && netBatteryWatts > 0.0) {
        netBatteryWatts = 0.0;
    }
    const double voltageVolts = std::max(3.4, mVoltageMillivolts / 1000.0);
    const double currentMicroamps = netBatteryWatts / voltageVolts * 1000000.0;
    const double deltaMah = currentMicroamps / 1000.0 * elapsedSeconds / 3600.0;
    mCapacityPercent = std::clamp(
            mCapacityPercent + deltaMah / mConfig.designCapacityMah * 100.0, 0.0, 100.0);
    if (deltaMah < 0.0) {
        mDischargedMah += -deltaMah;
    }

    mVoltageMillivolts = static_cast<int32_t>(
            std::lround(3500.0 + 750.0 * mCapacityPercent / 100.0));
    mCurrentMicroamps = static_cast<int32_t>(std::lround(currentMicroamps));
    const double averageRatio = 1.0 - std::exp(-elapsedSeconds / 30.0);
    mAverageCurrentMicroamps +=
            (currentMicroamps - mAverageCurrentMicroamps) * averageRatio;

    const double chargeHeat = scenario == ChargingScenario::UNPLUGGED ? 0.0 :
                              (scenario == ChargingScenario::USB_FAST ? 7.0 : 3.5);
    const double cpuTarget = mConfig.ambientCelsius + 8.0 + 48.0 * load + chargeHeat;
    const double batteryTarget = mConfig.ambientCelsius + 3.0 + 10.0 * load + chargeHeat * 0.7;
    const double skinTarget = mConfig.ambientCelsius + 2.0 + 16.0 * load + chargeHeat * 0.5;
    mCpuCelsius = Approach(mCpuCelsius, cpuTarget, elapsedSeconds, 35.0);
    mBatteryCelsius = Approach(mBatteryCelsius, batteryTarget, elapsedSeconds, 120.0);
    mSkinCelsius = Approach(mSkinCelsius, skinTarget, elapsedSeconds, 75.0);
    mNormalizedLoad = load;
    mScenario = scenario;
    mMonotonicTimestampNs = monotonicTimestampNs;
    return makeSnapshot();
}

EnvironmentSnapshot PowerThermalModel::snapshot() const {
    return makeSnapshot();
}

EnvironmentSnapshot PowerThermalModel::makeSnapshot() const {
    const int32_t fullChargeUah =
            static_cast<int32_t>(std::lround(mConfig.designCapacityMah * 1000.0));
    const ThermalSeverity cpuSeverity =
            SeverityFor(mCpuCelsius, 55.0, 65.0, 75.0, 85.0, 95.0, 105.0);
    const int64_t cpuCoolingPowerLimitMw = static_cast<int64_t>(std::llround(
            mConfig.maxLoadPowerWatts * CpuThrottleFactor(cpuSeverity) * 1000.0));
    const int64_t requestedCpuPowerMw = static_cast<int64_t>(
            std::llround(mConfig.maxLoadPowerWatts * mNormalizedLoad * 1000.0));
    return {
            .capacityPercent = mCapacityPercent,
            .chargeCounterUah = static_cast<int32_t>(
                    std::lround(fullChargeUah * mCapacityPercent / 100.0)),
            .fullChargeUah = fullChargeUah,
            .voltageMillivolts = mVoltageMillivolts,
            .currentMicroamps = mCurrentMicroamps,
            .averageCurrentMicroamps =
                    static_cast<int32_t>(std::lround(mAverageCurrentMicroamps)),
            .cycleCount = mConfig.initialCycleCount +
                          static_cast<int32_t>(mDischargedMah / mConfig.designCapacityMah),
            .remainingEnergyNwh = static_cast<int64_t>(std::llround(
                    mConfig.designCapacityMah / 1000.0 * mConfig.nominalVoltageVolts *
                    mCapacityPercent / 100.0 * 1.0e9)),
            .batteryCelsius = mBatteryCelsius,
            .cpuCelsius = mCpuCelsius,
            .skinCelsius = mSkinCelsius,
            .normalizedLoad = mNormalizedLoad,
            .chargingScenario = mScenario,
            .cpuSeverity = cpuSeverity,
            .batterySeverity =
                    SeverityFor(mBatteryCelsius, 42.0, 46.0, 50.0, 54.0, 58.0, 62.0),
            .skinSeverity = SeverityFor(mSkinCelsius, 40.0, 44.0, 48.0, 52.0, 56.0, 60.0),
            .cpuCoolingPowerLimitMw = cpuCoolingPowerLimitMw,
            .cpuPowerMw = std::min(requestedCpuPowerMw, cpuCoolingPowerLimitMw),
            .coolingTimeWindowMs = 1000,
            .monotonicTimestampNs = mMonotonicTimestampNs,
    };
}

ChargingScenario ParseChargingScenario(const char* value, ChargingScenario fallback) {
    if (value == nullptr) {
        return fallback;
    }
    const std::string scenario(value);
    if (scenario == "unplugged") {
        return ChargingScenario::UNPLUGGED;
    }
    if (scenario == "usb_slow") {
        return ChargingScenario::USB_SLOW;
    }
    if (scenario == "usb_fast") {
        return ChargingScenario::USB_FAST;
    }
    if (scenario == "wireless") {
        return ChargingScenario::WIRELESS;
    }
    return fallback;
}

const char* ChargingScenarioName(ChargingScenario scenario) {
    switch (scenario) {
        case ChargingScenario::UNPLUGGED:
            return "unplugged";
        case ChargingScenario::USB_SLOW:
            return "usb_slow";
        case ChargingScenario::USB_FAST:
            return "usb_fast";
        case ChargingScenario::WIRELESS:
            return "wireless";
    }
    return "unplugged";
}

}  // namespace aif::power
