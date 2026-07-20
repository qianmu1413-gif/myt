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

#include "EnvironmentRuntime.h"

#include <aidl/android/hardware/thermal/BnThermal.h>

#include <memory>
#include <map>
#include <mutex>
#include <optional>
#include <vector>

namespace aif::power {

class AifThermal final : public ::aidl::android::hardware::thermal::BnThermal {
  public:
    explicit AifThermal(std::shared_ptr<EnvironmentRuntime> runtime);
    ~AifThermal() override;

    ndk::ScopedAStatus getTemperatures(
            std::vector<::aidl::android::hardware::thermal::Temperature>* temperatures) override;
    ndk::ScopedAStatus getTemperaturesWithType(
            ::aidl::android::hardware::thermal::TemperatureType type,
            std::vector<::aidl::android::hardware::thermal::Temperature>* temperatures) override;
    ndk::ScopedAStatus getCoolingDevices(
            std::vector<::aidl::android::hardware::thermal::CoolingDevice>* devices) override;
    ndk::ScopedAStatus getCoolingDevicesWithType(
            ::aidl::android::hardware::thermal::CoolingType type,
            std::vector<::aidl::android::hardware::thermal::CoolingDevice>* devices) override;
    ndk::ScopedAStatus getTemperatureThresholds(
            std::vector<
                    ::aidl::android::hardware::thermal::TemperatureThreshold>* thresholds) override;
    ndk::ScopedAStatus getTemperatureThresholdsWithType(
            ::aidl::android::hardware::thermal::TemperatureType type,
            std::vector<
                    ::aidl::android::hardware::thermal::TemperatureThreshold>* thresholds) override;
    ndk::ScopedAStatus registerThermalChangedCallback(
            const std::shared_ptr<
                    ::aidl::android::hardware::thermal::IThermalChangedCallback>& callback)
            override;
    ndk::ScopedAStatus registerThermalChangedCallbackWithType(
            const std::shared_ptr<
                    ::aidl::android::hardware::thermal::IThermalChangedCallback>& callback,
            ::aidl::android::hardware::thermal::TemperatureType type) override;
    ndk::ScopedAStatus unregisterThermalChangedCallback(
            const std::shared_ptr<
                    ::aidl::android::hardware::thermal::IThermalChangedCallback>& callback)
            override;
    ndk::ScopedAStatus registerCoolingDeviceChangedCallbackWithType(
            const std::shared_ptr<
                    ::aidl::android::hardware::thermal::ICoolingDeviceChangedCallback>& callback,
            ::aidl::android::hardware::thermal::CoolingType type) override;
    ndk::ScopedAStatus unregisterCoolingDeviceChangedCallback(
            const std::shared_ptr<
                    ::aidl::android::hardware::thermal::ICoolingDeviceChangedCallback>& callback)
            override;

  private:
    struct CallbackRegistration {
        std::shared_ptr<::aidl::android::hardware::thermal::IThermalChangedCallback> callback;
        std::optional<::aidl::android::hardware::thermal::TemperatureType> type;
    };

    struct CoolingCallbackRegistration {
        std::shared_ptr<::aidl::android::hardware::thermal::ICoolingDeviceChangedCallback>
                callback;
        ::aidl::android::hardware::thermal::CoolingType type;
    };

    static std::vector<::aidl::android::hardware::thermal::Temperature> ToTemperatures(
            const EnvironmentSnapshot& snapshot);
    static std::vector<::aidl::android::hardware::thermal::CoolingDevice> ToCoolingDevices(
            const EnvironmentSnapshot& snapshot);
    static std::vector<::aidl::android::hardware::thermal::TemperatureThreshold>
    MakeThresholds();
    void notifyCallbacks(const EnvironmentSnapshot& snapshot);

    std::shared_ptr<EnvironmentRuntime> mRuntime;
    uint64_t mObserverId;
    std::mutex mCallbackMutex;
    std::vector<CallbackRegistration> mCallbacks;
    std::vector<CoolingCallbackRegistration> mCoolingCallbacks;
    std::map<::aidl::android::hardware::thermal::TemperatureType,
             ::aidl::android::hardware::thermal::ThrottlingSeverity>
            mLastNotifiedSeverity;
    std::optional<::aidl::android::hardware::thermal::CoolingDevice>
            mLastNotifiedCoolingDevice;
};

}  // namespace aif::power
