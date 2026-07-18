/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

#pragma once

#include "aif/sensors/Sensor.h"

#include <aidl/android/hardware/common/fmq/SynchronizedReadWrite.h>
#include <aidl/android/hardware/sensors/BnSensors.h>
#include <fmq/AidlMessageQueue.h>
#include <hardware_legacy/power.h>

#include <atomic>
#include <map>
#include <memory>
#include <mutex>
#include <thread>

namespace aif::sensors {

using ISensors = ::aidl::android::hardware::sensors::ISensors;
using RateLevel = ISensors::RateLevel;
using SharedMemInfo = ISensors::SharedMemInfo;

class Sensors final : public ::aidl::android::hardware::sensors::BnSensors,
                      public EventCallback {
  public:
    Sensors();
    ~Sensors() override;

    ndk::ScopedAStatus activate(int32_t sensorHandle, bool enabled) override;
    ndk::ScopedAStatus batch(int32_t sensorHandle, int64_t samplingPeriodNs,
                             int64_t maxReportLatencyNs) override;
    ndk::ScopedAStatus configDirectReport(int32_t sensorHandle, int32_t channelHandle,
                                          RateLevel rate, int32_t* result) override;
    ndk::ScopedAStatus flush(int32_t sensorHandle) override;
    ndk::ScopedAStatus getSensorsList(std::vector<SensorInfo>* result) override;
    ndk::ScopedAStatus initialize(
            const ::aidl::android::hardware::common::fmq::MQDescriptor<
                    Event,
                    ::aidl::android::hardware::common::fmq::SynchronizedReadWrite>&
                    eventQueueDescriptor,
            const ::aidl::android::hardware::common::fmq::MQDescriptor<
                    int32_t,
                    ::aidl::android::hardware::common::fmq::SynchronizedReadWrite>&
                    wakeLockDescriptor,
            const std::shared_ptr<
                    ::aidl::android::hardware::sensors::ISensorsCallback>& callback) override;
    ndk::ScopedAStatus injectSensorData(const Event& event) override;
    ndk::ScopedAStatus registerDirectChannel(const SharedMemInfo& mem, int32_t* result) override;
    ndk::ScopedAStatus setOperationMode(OperationMode mode) override;
    ndk::ScopedAStatus unregisterDirectChannel(int32_t channelHandle) override;

    void postEvents(const std::vector<Event>& events, bool wakeup) override;

  private:
    using SynchronizedReadWrite =
            ::aidl::android::hardware::common::fmq::SynchronizedReadWrite;
    template <typename SensorClass>
    void addSensor() {
        auto sensor = std::make_shared<SensorClass>(mNextHandle++, this);
        mSensors.emplace(sensor->getSensorInfo().sensorHandle, std::move(sensor));
    }

    void deleteEventFlag();
    void readWakeLockFmq();
    void updateWakeLock(int32_t eventsWritten, int32_t eventsHandled);

    std::unique_ptr<::android::AidlMessageQueue<Event, SynchronizedReadWrite>> mEventQueue;
    std::unique_ptr<::android::AidlMessageQueue<int32_t, SynchronizedReadWrite>> mWakeLockQueue;
    ::android::hardware::EventFlag* mEventQueueFlag;
    std::shared_ptr<::aidl::android::hardware::sensors::ISensorsCallback> mCallback;
    std::map<int32_t, std::shared_ptr<Sensor>> mSensors;
    int32_t mNextHandle;
    std::mutex mOperationMutex;
    std::mutex mWriteMutex;
    std::mutex mWakeLockMutex;
    uint32_t mOutstandingWakeUpEvents;
    std::thread mWakeLockThread;
    std::atomic_bool mReadWakeLockQueue;
    int64_t mAutoReleaseWakeLockTimeMs;
    bool mHasWakeLock;
};

}  // namespace aif::sensors
