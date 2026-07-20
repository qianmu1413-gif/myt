/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include "AifThermal.h"

#include <aidl/android/hardware/thermal/CoolingType.h>
#include <aidl/android/hardware/thermal/TemperatureType.h>
#include <aidl/android/hardware/thermal/ThrottlingSeverity.h>

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace aif::power {
namespace {

using ::aidl::android::hardware::thermal::CoolingDevice;
using ::aidl::android::hardware::thermal::CoolingType;
using ::aidl::android::hardware::thermal::ICoolingDeviceChangedCallback;
using ::aidl::android::hardware::thermal::IThermalChangedCallback;
using ::aidl::android::hardware::thermal::Temperature;
using ::aidl::android::hardware::thermal::TemperatureThreshold;
using ::aidl::android::hardware::thermal::TemperatureType;
using ::aidl::android::hardware::thermal::ThrottlingSeverity;

ThrottlingSeverity ToAidlSeverity(ThermalSeverity severity) {
    return static_cast<ThrottlingSeverity>(severity);
}

bool InterfacesEqual(const std::shared_ptr<::ndk::ICInterface>& left,
                     const std::shared_ptr<::ndk::ICInterface>& right) {
    if (!left || !right || !left->isRemote() || !right->isRemote()) {
        return left == right;
    }
    return left->asBinder() == right->asBinder();
}

std::vector<float> HotThresholds(float light, float moderate, float severe,
                                 float critical, float emergency, float shutdown) {
    return {std::numeric_limits<float>::quiet_NaN(), light, moderate, severe,
            critical, emergency, shutdown};
}

Temperature MakeTemperature(TemperatureType type, const char* name, double value,
                            ThermalSeverity severity) {
    Temperature temperature;
    temperature.type = type;
    temperature.name = name;
    temperature.value = static_cast<float>(value);
    temperature.throttlingStatus = ToAidlSeverity(severity);
    return temperature;
}

TemperatureThreshold MakeThreshold(TemperatureType type, const char* name,
                                   std::vector<float> hot) {
    TemperatureThreshold threshold;
    threshold.type = type;
    threshold.name = name;
    threshold.hotThrottlingThresholds = std::move(hot);
    threshold.coldThrottlingThresholds.assign(
            7, std::numeric_limits<float>::quiet_NaN());
    return threshold;
}

template <typename T, typename Type>
void FilterByType(std::vector<T>* values, Type type) {
    values->erase(std::remove_if(values->begin(), values->end(),
                                 [type](const T& value) { return value.type != type; }),
                  values->end());
}

bool CoolingDeviceChanged(const CoolingDevice& left, const CoolingDevice& right) {
    return left.type != right.type || left.name != right.name || left.value != right.value ||
           left.powerLimitMw != right.powerLimitMw || left.powerMw != right.powerMw ||
           left.timeWindowMs != right.timeWindowMs;
}

}  // namespace

AifThermal::AifThermal(std::shared_ptr<EnvironmentRuntime> runtime)
    : mRuntime(std::move(runtime)), mObserverId(0) {
    mObserverId = mRuntime->addObserver(
            [this](const EnvironmentSnapshot& snapshot) { notifyCallbacks(snapshot); });
}

AifThermal::~AifThermal() {
    mRuntime->removeObserver(mObserverId);
}

ndk::ScopedAStatus AifThermal::getTemperatures(std::vector<Temperature>* temperatures) {
    *temperatures = ToTemperatures(mRuntime->snapshot());
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::getTemperaturesWithType(
        TemperatureType type, std::vector<Temperature>* temperatures) {
    *temperatures = ToTemperatures(mRuntime->snapshot());
    FilterByType(temperatures, type);
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::getCoolingDevices(std::vector<CoolingDevice>* devices) {
    *devices = ToCoolingDevices(mRuntime->snapshot());
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::getCoolingDevicesWithType(
        CoolingType type, std::vector<CoolingDevice>* devices) {
    *devices = ToCoolingDevices(mRuntime->snapshot());
    FilterByType(devices, type);
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::getTemperatureThresholds(
        std::vector<TemperatureThreshold>* thresholds) {
    *thresholds = MakeThresholds();
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::getTemperatureThresholdsWithType(
        TemperatureType type, std::vector<TemperatureThreshold>* thresholds) {
    *thresholds = MakeThresholds();
    FilterByType(thresholds, type);
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::registerThermalChangedCallback(
        const std::shared_ptr<IThermalChangedCallback>& callback) {
    if (!callback) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "thermal callback must not be null");
    }
    std::lock_guard<std::mutex> lock(mCallbackMutex);
    if (std::any_of(mCallbacks.begin(), mCallbacks.end(),
                    [&callback](const CallbackRegistration& registration) {
                        return InterfacesEqual(registration.callback, callback);
                    })) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "thermal callback is already registered");
    }
    mCallbacks.push_back({.callback = callback, .type = std::nullopt});
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::registerThermalChangedCallbackWithType(
        const std::shared_ptr<IThermalChangedCallback>& callback, TemperatureType type) {
    if (!callback) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "thermal callback must not be null");
    }
    std::lock_guard<std::mutex> lock(mCallbackMutex);
    if (std::any_of(mCallbacks.begin(), mCallbacks.end(),
                    [&callback](const CallbackRegistration& registration) {
                        return InterfacesEqual(registration.callback, callback);
                    })) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "thermal callback is already registered");
    }
    mCallbacks.push_back({.callback = callback, .type = type});
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::unregisterThermalChangedCallback(
        const std::shared_ptr<IThermalChangedCallback>& callback) {
    std::lock_guard<std::mutex> lock(mCallbackMutex);
    const auto oldSize = mCallbacks.size();
    mCallbacks.erase(
            std::remove_if(mCallbacks.begin(), mCallbacks.end(),
                           [&callback](const CallbackRegistration& registration) {
                               return InterfacesEqual(registration.callback, callback);
                           }),
            mCallbacks.end());
    if (mCallbacks.size() == oldSize) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "thermal callback was not registered");
    }
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::registerCoolingDeviceChangedCallbackWithType(
        const std::shared_ptr<ICoolingDeviceChangedCallback>& callback, CoolingType type) {
    if (!callback) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "cooling callback must not be null");
    }
    std::lock_guard<std::mutex> lock(mCallbackMutex);
    if (std::any_of(mCoolingCallbacks.begin(), mCoolingCallbacks.end(),
                    [&callback](const CoolingCallbackRegistration& registration) {
                        return InterfacesEqual(registration.callback, callback);
                    })) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "cooling callback is already registered");
    }
    mCoolingCallbacks.push_back({.callback = callback, .type = type});
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifThermal::unregisterCoolingDeviceChangedCallback(
        const std::shared_ptr<ICoolingDeviceChangedCallback>& callback) {
    std::lock_guard<std::mutex> lock(mCallbackMutex);
    const auto oldSize = mCoolingCallbacks.size();
    mCoolingCallbacks.erase(
            std::remove_if(mCoolingCallbacks.begin(), mCoolingCallbacks.end(),
                           [&callback](const CoolingCallbackRegistration& registration) {
                               return InterfacesEqual(registration.callback, callback);
                           }),
            mCoolingCallbacks.end());
    if (mCoolingCallbacks.size() == oldSize) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "cooling callback was not registered");
    }
    return ndk::ScopedAStatus::ok();
}

std::vector<Temperature> AifThermal::ToTemperatures(
        const EnvironmentSnapshot& snapshot) {
    return {
            MakeTemperature(TemperatureType::CPU, "cpu0", snapshot.cpuCelsius,
                            snapshot.cpuSeverity),
            MakeTemperature(TemperatureType::BATTERY, "battery", snapshot.batteryCelsius,
                            snapshot.batterySeverity),
            MakeTemperature(TemperatureType::SKIN, "skin", snapshot.skinCelsius,
                            snapshot.skinSeverity),
    };
}

std::vector<CoolingDevice> AifThermal::ToCoolingDevices(
        const EnvironmentSnapshot& snapshot) {
    CoolingDevice cpu;
    cpu.type = CoolingType::CPU;
    cpu.name = "cpu-performance-limit";
    cpu.value = static_cast<int64_t>(snapshot.cpuSeverity);
    cpu.powerLimitMw = snapshot.cpuCoolingPowerLimitMw;
    cpu.powerMw = snapshot.cpuPowerMw;
    cpu.timeWindowMs = snapshot.coolingTimeWindowMs;
    return {cpu};
}

std::vector<TemperatureThreshold> AifThermal::MakeThresholds() {
    return {
            MakeThreshold(TemperatureType::CPU, "cpu0",
                          HotThresholds(55.0f, 65.0f, 75.0f, 85.0f, 95.0f, 105.0f)),
            MakeThreshold(TemperatureType::BATTERY, "battery",
                          HotThresholds(42.0f, 46.0f, 50.0f, 54.0f, 58.0f, 62.0f)),
            MakeThreshold(TemperatureType::SKIN, "skin",
                          HotThresholds(40.0f, 44.0f, 48.0f, 52.0f, 56.0f, 60.0f)),
    };
}

void AifThermal::notifyCallbacks(const EnvironmentSnapshot& snapshot) {
    std::vector<CallbackRegistration> callbacks;
    std::vector<CoolingCallbackRegistration> coolingCallbacks;
    std::vector<Temperature> changedTemperatures;
    const std::vector<Temperature> temperatures = ToTemperatures(snapshot);
    const std::vector<CoolingDevice> coolingDevices = ToCoolingDevices(snapshot);
    std::vector<CoolingDevice> changedCoolingDevices;
    {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        callbacks = mCallbacks;
        coolingCallbacks = mCoolingCallbacks;
        for (const Temperature& temperature : temperatures) {
            const auto previous = mLastNotifiedSeverity.find(temperature.type);
            if (previous == mLastNotifiedSeverity.end() ||
                previous->second != temperature.throttlingStatus) {
                changedTemperatures.push_back(temperature);
                mLastNotifiedSeverity[temperature.type] = temperature.throttlingStatus;
            }
        }
        for (const CoolingDevice& device : coolingDevices) {
            if (!mLastNotifiedCoolingDevice ||
                CoolingDeviceChanged(*mLastNotifiedCoolingDevice, device)) {
                changedCoolingDevices.push_back(device);
                mLastNotifiedCoolingDevice = device;
            }
        }
    }
    std::vector<std::shared_ptr<IThermalChangedCallback>> deadCallbacks;
    for (const CallbackRegistration& registration : callbacks) {
        for (const Temperature& temperature : changedTemperatures) {
            if (!registration.type || *registration.type == temperature.type) {
                if (!registration.callback->notifyThrottling(temperature).isOk()) {
                    deadCallbacks.push_back(registration.callback);
                }
            }
        }
    }
    if (!deadCallbacks.empty()) {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        mCallbacks.erase(
                std::remove_if(mCallbacks.begin(), mCallbacks.end(),
                               [&deadCallbacks](const CallbackRegistration& registration) {
                                   return std::any_of(
                                           deadCallbacks.begin(), deadCallbacks.end(),
                                           [&registration](const auto& dead) {
                                               return InterfacesEqual(registration.callback, dead);
                                           });
                               }),
                mCallbacks.end());
    }

    std::vector<std::shared_ptr<ICoolingDeviceChangedCallback>> deadCoolingCallbacks;
    for (const CoolingCallbackRegistration& registration : coolingCallbacks) {
        for (const CoolingDevice& device : changedCoolingDevices) {
            if (registration.type == device.type &&
                !registration.callback->notifyCoolingDeviceChanged(device).isOk()) {
                deadCoolingCallbacks.push_back(registration.callback);
            }
        }
    }
    if (!deadCoolingCallbacks.empty()) {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        mCoolingCallbacks.erase(
                std::remove_if(
                        mCoolingCallbacks.begin(), mCoolingCallbacks.end(),
                        [&deadCoolingCallbacks](const CoolingCallbackRegistration& registration) {
                            return std::any_of(
                                    deadCoolingCallbacks.begin(), deadCoolingCallbacks.end(),
                                    [&registration](const auto& dead) {
                                        return InterfacesEqual(registration.callback, dead);
                                    });
                        }),
                mCoolingCallbacks.end());
    }
}

}  // namespace aif::power
