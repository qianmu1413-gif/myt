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

#include <aidl/android/hardware/health/BnHealth.h>

#include <atomic>
#include <memory>
#include <mutex>
#include <vector>

namespace aif::power {

class AifHealth final : public ::aidl::android::hardware::health::BnHealth {
  public:
    explicit AifHealth(std::shared_ptr<EnvironmentRuntime> runtime);
    ~AifHealth() override;

    ndk::ScopedAStatus registerCallback(
            const std::shared_ptr<
                    ::aidl::android::hardware::health::IHealthInfoCallback>& callback) override;
    ndk::ScopedAStatus unregisterCallback(
            const std::shared_ptr<
                    ::aidl::android::hardware::health::IHealthInfoCallback>& callback) override;
    ndk::ScopedAStatus update() override;
    ndk::ScopedAStatus getChargeCounterUah(int32_t* value) override;
    ndk::ScopedAStatus getCurrentNowMicroamps(int32_t* value) override;
    ndk::ScopedAStatus getCurrentAverageMicroamps(int32_t* value) override;
    ndk::ScopedAStatus getCapacity(int32_t* value) override;
    ndk::ScopedAStatus getEnergyCounterNwh(int64_t* value) override;
    ndk::ScopedAStatus getChargeStatus(
            ::aidl::android::hardware::health::BatteryStatus* status) override;
    ndk::ScopedAStatus getStorageInfo(
            std::vector<::aidl::android::hardware::health::StorageInfo>* storageInfo) override;
    ndk::ScopedAStatus getDiskStats(
            std::vector<::aidl::android::hardware::health::DiskStats>* diskStats) override;
    ndk::ScopedAStatus getHealthInfo(
            ::aidl::android::hardware::health::HealthInfo* healthInfo) override;
    ndk::ScopedAStatus setChargingPolicy(
            ::aidl::android::hardware::health::BatteryChargingPolicy policy) override;
    ndk::ScopedAStatus getChargingPolicy(
            ::aidl::android::hardware::health::BatteryChargingPolicy* policy) override;
    ndk::ScopedAStatus getBatteryHealthData(
            ::aidl::android::hardware::health::BatteryHealthData* data) override;

  private:
    static ::aidl::android::hardware::health::HealthInfo ToHealthInfo(
            const EnvironmentSnapshot& snapshot);
    void notifyCallbacks(const EnvironmentSnapshot& snapshot);

    std::shared_ptr<EnvironmentRuntime> mRuntime;
    uint64_t mObserverId;
    std::mutex mCallbackMutex;
    std::vector<std::shared_ptr<::aidl::android::hardware::health::IHealthInfoCallback>>
            mCallbacks;
    std::atomic<bool> mCallbackFailure = false;
};

}  // namespace aif::power
