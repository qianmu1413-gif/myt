/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include "AifHealth.h"

#include <aidl/android/hardware/health/BatteryCapacityLevel.h>
#include <aidl/android/hardware/health/BatteryChargingPolicy.h>
#include <aidl/android/hardware/health/BatteryChargingState.h>
#include <aidl/android/hardware/health/BatteryHealth.h>
#include <aidl/android/hardware/health/BatteryHealthData.h>
#include <aidl/android/hardware/health/BatteryStatus.h>

#include <algorithm>
#include <cmath>
#include <utility>

namespace aif::power {
namespace {

using ::aidl::android::hardware::health::BatteryCapacityLevel;
using ::aidl::android::hardware::health::BatteryChargingPolicy;
using ::aidl::android::hardware::health::BatteryChargingState;
using ::aidl::android::hardware::health::BatteryHealth;
using ::aidl::android::hardware::health::BatteryHealthData;
using ::aidl::android::hardware::health::BatteryStatus;
using ::aidl::android::hardware::health::HealthInfo;
using ::aidl::android::hardware::health::IHealthInfoCallback;

bool IsCharging(ChargingScenario scenario) {
    return scenario != ChargingScenario::UNPLUGGED;
}

bool InterfacesEqual(const std::shared_ptr<::ndk::ICInterface>& left,
                     const std::shared_ptr<::ndk::ICInterface>& right) {
    if (!left || !right || !left->isRemote() || !right->isRemote()) {
        return left == right;
    }
    return left->asBinder() == right->asBinder();
}

BatteryStatus ToBatteryStatus(const EnvironmentSnapshot& snapshot) {
    if (snapshot.capacityPercent >= 99.9 && IsCharging(snapshot.chargingScenario)) {
        return BatteryStatus::FULL;
    }
    if (!IsCharging(snapshot.chargingScenario)) {
        return BatteryStatus::DISCHARGING;
    }
    return snapshot.currentMicroamps > 0 ? BatteryStatus::CHARGING
                                        : BatteryStatus::NOT_CHARGING;
}

bool IsBatteryOverheated(const EnvironmentSnapshot& snapshot) {
    return snapshot.batterySeverity == ThermalSeverity::SEVERE ||
           snapshot.batterySeverity == ThermalSeverity::CRITICAL ||
           snapshot.batterySeverity == ThermalSeverity::EMERGENCY ||
           snapshot.batterySeverity == ThermalSeverity::SHUTDOWN;
}

int32_t MaxChargingCurrentMicroamps(ChargingScenario scenario) {
    switch (scenario) {
        case ChargingScenario::UNPLUGGED:
            return 0;
        case ChargingScenario::USB_SLOW:
            return 900000;
        case ChargingScenario::USB_FAST:
            return 3200000;
        case ChargingScenario::WIRELESS:
            return 1600000;
    }
    return 0;
}

BatteryCapacityLevel ToCapacityLevel(double capacityPercent) {
    if (capacityPercent >= 99.9) {
        return BatteryCapacityLevel::FULL;
    }
    if (capacityPercent <= 3.0) {
        return BatteryCapacityLevel::CRITICAL;
    }
    if (capacityPercent <= 15.0) {
        return BatteryCapacityLevel::LOW;
    }
    return BatteryCapacityLevel::NORMAL;
}

}  // namespace

AifHealth::AifHealth(std::shared_ptr<EnvironmentRuntime> runtime)
    : mRuntime(std::move(runtime)), mObserverId(0) {
    mObserverId = mRuntime->addObserver(
            [this](const EnvironmentSnapshot& snapshot) { notifyCallbacks(snapshot); });
}

AifHealth::~AifHealth() {
    mRuntime->removeObserver(mObserverId);
}

ndk::ScopedAStatus AifHealth::registerCallback(
        const std::shared_ptr<IHealthInfoCallback>& callback) {
    if (!callback) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "health callback must not be null");
    }
    {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        if (std::none_of(mCallbacks.begin(), mCallbacks.end(),
                         [&callback](const auto& existing) {
                             return InterfacesEqual(existing, callback);
                         })) {
            mCallbacks.push_back(callback);
        }
    }
    const ndk::ScopedAStatus result =
            callback->healthInfoChanged(ToHealthInfo(mRuntime->snapshot()));
    if (!result.isOk()) {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        mCallbacks.erase(
                std::remove_if(mCallbacks.begin(), mCallbacks.end(),
                               [&callback](const auto& existing) {
                                   return InterfacesEqual(existing, callback);
                               }),
                mCallbacks.end());
        return ndk::ScopedAStatus::fromServiceSpecificErrorWithMessage(
                ::aidl::android::hardware::health::IHealth::STATUS_UNKNOWN,
                "initial health callback transaction failed");
    }
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::unregisterCallback(
        const std::shared_ptr<IHealthInfoCallback>& callback) {
    std::lock_guard<std::mutex> lock(mCallbackMutex);
    const auto oldSize = mCallbacks.size();
    mCallbacks.erase(
            std::remove_if(mCallbacks.begin(), mCallbacks.end(),
                           [&callback](const auto& existing) {
                               return InterfacesEqual(existing, callback);
                           }),
            mCallbacks.end());
    if (mCallbacks.size() == oldSize) {
        return ndk::ScopedAStatus::fromExceptionCodeWithMessage(
                EX_ILLEGAL_ARGUMENT, "health callback was not registered");
    }
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::update() {
    mCallbackFailure.store(false);
    mRuntime->publishNow();
    if (mCallbackFailure.exchange(false)) {
        return ndk::ScopedAStatus::fromServiceSpecificErrorWithMessage(
                ::aidl::android::hardware::health::IHealth::STATUS_CALLBACK_DIED,
                "a registered health callback transaction failed");
    }
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::getChargeCounterUah(int32_t* value) {
    *value = mRuntime->snapshot().chargeCounterUah;
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::getCurrentNowMicroamps(int32_t* value) {
    *value = mRuntime->snapshot().currentMicroamps;
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::getCurrentAverageMicroamps(int32_t* value) {
    *value = mRuntime->snapshot().averageCurrentMicroamps;
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::getCapacity(int32_t* value) {
    *value = static_cast<int32_t>(std::lround(mRuntime->snapshot().capacityPercent));
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::getEnergyCounterNwh(int64_t* value) {
    *value = mRuntime->snapshot().remainingEnergyNwh;
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::getChargeStatus(BatteryStatus* status) {
    *status = ToBatteryStatus(mRuntime->snapshot());
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::getStorageInfo(
        std::vector<::aidl::android::hardware::health::StorageInfo>* storageInfo) {
    storageInfo->clear();
    return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
}

ndk::ScopedAStatus AifHealth::getDiskStats(
        std::vector<::aidl::android::hardware::health::DiskStats>* diskStats) {
    diskStats->clear();
    return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
}

ndk::ScopedAStatus AifHealth::getHealthInfo(HealthInfo* healthInfo) {
    *healthInfo = ToHealthInfo(mRuntime->snapshot());
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::setChargingPolicy(BatteryChargingPolicy policy) {
    if (policy != BatteryChargingPolicy::DEFAULT) {
        return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
    }
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::getChargingPolicy(BatteryChargingPolicy* policy) {
    *policy = BatteryChargingPolicy::DEFAULT;
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifHealth::getBatteryHealthData(BatteryHealthData* data) {
    *data = {};
    data->batteryManufacturingDateSeconds = 0;
    data->batteryFirstUsageSeconds = 0;
    data->batteryStateOfHealth = 0;
    return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
}

HealthInfo AifHealth::ToHealthInfo(const EnvironmentSnapshot& snapshot) {
    HealthInfo info;
    const bool charging = IsCharging(snapshot.chargingScenario);
    info.chargerAcOnline = false;
    info.chargerUsbOnline = snapshot.chargingScenario == ChargingScenario::USB_SLOW ||
                            snapshot.chargingScenario == ChargingScenario::USB_FAST;
    info.chargerWirelessOnline = snapshot.chargingScenario == ChargingScenario::WIRELESS;
    info.chargerDockOnline = false;
    info.maxChargingCurrentMicroamps = MaxChargingCurrentMicroamps(snapshot.chargingScenario);
    info.maxChargingVoltageMicrovolts = charging ? 5000000 : 0;
    info.batteryStatus = ToBatteryStatus(snapshot);
    info.batteryHealth = IsBatteryOverheated(snapshot) ? BatteryHealth::OVERHEAT
                                                       : BatteryHealth::GOOD;
    info.batteryPresent = true;
    info.batteryLevel = static_cast<int32_t>(std::lround(snapshot.capacityPercent));
    info.batteryVoltageMillivolts = snapshot.voltageMillivolts;
    info.batteryTemperatureTenthsCelsius =
            static_cast<int32_t>(std::lround(snapshot.batteryCelsius * 10.0));
    info.batteryCurrentMicroamps = snapshot.currentMicroamps;
    info.batteryCycleCount = snapshot.cycleCount;
    info.batteryFullChargeUah = snapshot.fullChargeUah;
    info.batteryChargeCounterUah = snapshot.chargeCounterUah;
    info.batteryTechnology = "Li-ion";
    info.batteryCurrentAverageMicroamps = snapshot.averageCurrentMicroamps;
    info.batteryCapacityLevel = ToCapacityLevel(snapshot.capacityPercent);
    info.batteryChargeTimeToFullNowSeconds = -1;
    info.batteryFullChargeDesignCapacityUah = snapshot.fullChargeUah;
    info.chargingState = IsBatteryOverheated(snapshot) ? BatteryChargingState::TOO_HOT
                                                       : BatteryChargingState::NORMAL;
    info.chargingPolicy = BatteryChargingPolicy::DEFAULT;
    info.batteryHealthData.reset();
    return info;
}

void AifHealth::notifyCallbacks(const EnvironmentSnapshot& snapshot) {
    std::vector<std::shared_ptr<IHealthInfoCallback>> callbacks;
    {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        callbacks = mCallbacks;
    }
    const HealthInfo info = ToHealthInfo(snapshot);
    std::vector<std::shared_ptr<IHealthInfoCallback>> deadCallbacks;
    for (const auto& callback : callbacks) {
        if (!callback->healthInfoChanged(info).isOk()) {
            deadCallbacks.push_back(callback);
        }
    }
    if (!deadCallbacks.empty()) {
        mCallbackFailure.store(true);
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        mCallbacks.erase(
                std::remove_if(mCallbacks.begin(), mCallbacks.end(),
                               [&deadCallbacks](const auto& existing) {
                                   return std::any_of(
                                           deadCallbacks.begin(), deadCallbacks.end(),
                                           [&existing](const auto& dead) {
                                               return InterfacesEqual(existing, dead);
                                           });
                               }),
                mCallbacks.end());
    }
}

}  // namespace aif::power
