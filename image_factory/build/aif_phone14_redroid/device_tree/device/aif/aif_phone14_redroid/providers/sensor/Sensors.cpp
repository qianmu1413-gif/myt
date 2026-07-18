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

#include "aif/sensors/Sensors.h"

#include <android-base/logging.h>
#include <utils/SystemClock.h>

#include <algorithm>

namespace aif::sensors {
namespace {

using ::aidl::android::hardware::common::fmq::MQDescriptor;
using ::aidl::android::hardware::common::fmq::SynchronizedReadWrite;
using ::aidl::android::hardware::sensors::BnSensors;
using ::aidl::android::hardware::sensors::ISensorsCallback;
using ::android::AidlMessageQueue;
using ::android::hardware::EventFlag;

constexpr char kWakeLockName[] = "SensorsHAL_WAKEUP_AIF";

}  // namespace

Sensors::Sensors()
    : mEventQueueFlag(nullptr),
      mNextHandle(1),
      mOutstandingWakeUpEvents(0),
      mReadWakeLockQueue(false),
      mAutoReleaseWakeLockTimeMs(0),
      mHasWakeLock(false) {
    addSensor<AccelerometerSensor>();
    addSensor<MagneticFieldSensor>();
    addSensor<LightSensor>();
    addSensor<ProximitySensor>();
}

Sensors::~Sensors() {
    mSensors.clear();
    deleteEventFlag();
    mReadWakeLockQueue = false;
    if (mWakeLockThread.joinable()) {
        mWakeLockThread.join();
    }
    if (mHasWakeLock) {
        release_wake_lock(kWakeLockName);
    }
}

ndk::ScopedAStatus Sensors::activate(int32_t sensorHandle, bool enabled) {
    std::lock_guard<std::mutex> operationLock(mOperationMutex);
    const auto it = mSensors.find(sensorHandle);
    if (it == mSensors.end()) {
        return ndk::ScopedAStatus::fromExceptionCode(EX_ILLEGAL_ARGUMENT);
    }
    it->second->activate(enabled);
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus Sensors::batch(int32_t sensorHandle, int64_t samplingPeriodNs,
                                  int64_t maxReportLatencyNs) {
    std::lock_guard<std::mutex> operationLock(mOperationMutex);
    const auto it = mSensors.find(sensorHandle);
    if (it == mSensors.end() || samplingPeriodNs < 0 || maxReportLatencyNs < 0) {
        return ndk::ScopedAStatus::fromExceptionCode(EX_ILLEGAL_ARGUMENT);
    }
    it->second->batch(samplingPeriodNs);
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus Sensors::configDirectReport(int32_t /* sensorHandle */,
                                               int32_t /* channelHandle */,
                                               RateLevel /* rate */, int32_t* result) {
    *result = EX_UNSUPPORTED_OPERATION;
    return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
}

ndk::ScopedAStatus Sensors::flush(int32_t sensorHandle) {
    std::lock_guard<std::mutex> operationLock(mOperationMutex);
    const auto it = mSensors.find(sensorHandle);
    if (it == mSensors.end()) {
        return ndk::ScopedAStatus::fromExceptionCode(EX_ILLEGAL_ARGUMENT);
    }
    return it->second->flush();
}

ndk::ScopedAStatus Sensors::getSensorsList(std::vector<SensorInfo>* result) {
    std::lock_guard<std::mutex> operationLock(mOperationMutex);
    result->clear();
    for (const auto& entry : mSensors) {
        result->push_back(entry.second->getSensorInfo());
    }
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus Sensors::initialize(
        const MQDescriptor<Event, SynchronizedReadWrite>& eventQueueDescriptor,
        const MQDescriptor<int32_t, SynchronizedReadWrite>& wakeLockDescriptor,
        const std::shared_ptr<ISensorsCallback>& callback) {
    std::lock_guard<std::mutex> operationLock(mOperationMutex);
    for (const auto& entry : mSensors) {
        entry.second->activate(false);
    }

    mReadWakeLockQueue = false;
    if (mWakeLockThread.joinable()) {
        mWakeLockThread.join();
    }

    {
        std::lock_guard<std::mutex> wakeLock(mWakeLockMutex);
        if (mHasWakeLock) {
            release_wake_lock(kWakeLockName);
        }
        mOutstandingWakeUpEvents = 0;
        mAutoReleaseWakeLockTimeMs = 0;
        mHasWakeLock = false;
    }

    {
        std::lock_guard<std::mutex> writeLock(mWriteMutex);
        mEventQueue = std::make_unique<AidlMessageQueue<Event, SynchronizedReadWrite>>(
                eventQueueDescriptor, true);
        mWakeLockQueue = std::make_unique<AidlMessageQueue<int32_t, SynchronizedReadWrite>>(
                wakeLockDescriptor, true);
        mCallback = callback;

        deleteEventFlag();
        if (!mCallback || !mEventQueue || !mWakeLockQueue ||
            EventFlag::createEventFlag(mEventQueue->getEventFlagWord(), &mEventQueueFlag) !=
                    ::android::OK ||
            mEventQueueFlag == nullptr) {
            return ndk::ScopedAStatus::fromExceptionCode(EX_ILLEGAL_ARGUMENT);
        }
    }

    mReadWakeLockQueue = true;
    mWakeLockThread = std::thread(&Sensors::readWakeLockFmq, this);
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus Sensors::injectSensorData(const Event& event) {
    std::lock_guard<std::mutex> operationLock(mOperationMutex);
    const auto it = mSensors.find(event.sensorHandle);
    if (it == mSensors.end()) {
        return ndk::ScopedAStatus::fromServiceSpecificError(
                static_cast<int32_t>(BnSensors::ERROR_BAD_VALUE));
    }
    return it->second->injectEvent(event);
}

ndk::ScopedAStatus Sensors::registerDirectChannel(const SharedMemInfo& /* mem */,
                                                  int32_t* result) {
    *result = EX_UNSUPPORTED_OPERATION;
    return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
}

ndk::ScopedAStatus Sensors::setOperationMode(OperationMode mode) {
    std::lock_guard<std::mutex> operationLock(mOperationMutex);
    for (const auto& entry : mSensors) {
        entry.second->setOperationMode(mode);
    }
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus Sensors::unregisterDirectChannel(int32_t /* channelHandle */) {
    return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
}

void Sensors::postEvents(const std::vector<Event>& events, bool wakeup) {
    if (events.empty()) {
        return;
    }
    std::lock_guard<std::mutex> lock(mWriteMutex);
    if (!mEventQueue || !mEventQueueFlag) {
        return;
    }
    if (wakeup) {
        updateWakeLock(static_cast<int32_t>(events.size()), 0);
    }
    if (mEventQueue->write(events.data(), events.size())) {
        mEventQueueFlag->wake(
                static_cast<uint32_t>(EVENT_QUEUE_FLAG_BITS_READ_AND_PROCESS));
    } else if (wakeup) {
        updateWakeLock(0, static_cast<int32_t>(events.size()));
    }
}

void Sensors::deleteEventFlag() {
    if (mEventQueueFlag != nullptr) {
        if (EventFlag::deleteEventFlag(&mEventQueueFlag) != ::android::OK) {
            LOG(WARNING) << "Unable to delete the sensor event flag";
        }
        mEventQueueFlag = nullptr;
    }
}

void Sensors::readWakeLockFmq() {
    while (mReadWakeLockQueue) {
        constexpr int64_t kReadTimeoutNs = 500LL * 1000LL * 1000LL;
        int32_t eventsHandled = 0;
        if (mWakeLockQueue) {
            mWakeLockQueue->readBlocking(
                    &eventsHandled, 1, 0,
                    static_cast<uint32_t>(WAKE_LOCK_QUEUE_FLAG_BITS_DATA_WRITTEN),
                    kReadTimeoutNs);
            updateWakeLock(0, eventsHandled);
        }
    }
}

void Sensors::updateWakeLock(int32_t eventsWritten, int32_t eventsHandled) {
    std::lock_guard<std::mutex> lock(mWakeLockMutex);
    const int64_t outstanding = static_cast<int64_t>(mOutstandingWakeUpEvents) +
                                eventsWritten - eventsHandled;
    mOutstandingWakeUpEvents = static_cast<uint32_t>(std::max<int64_t>(0, outstanding));

    if (eventsWritten > 0) {
        mAutoReleaseWakeLockTimeMs =
                ::android::uptimeMillis() +
                static_cast<int64_t>(WAKE_LOCK_TIMEOUT_SECONDS) * 1000LL;
    }

    if (!mHasWakeLock && mOutstandingWakeUpEvents > 0 &&
        acquire_wake_lock(PARTIAL_WAKE_LOCK, kWakeLockName) == 0) {
        mHasWakeLock = true;
    } else if (mHasWakeLock) {
        if (::android::uptimeMillis() > mAutoReleaseWakeLockTimeMs) {
            mOutstandingWakeUpEvents = 0;
        }
        if (mOutstandingWakeUpEvents == 0 && release_wake_lock(kWakeLockName) == 0) {
            mHasWakeLock = false;
        }
    }
}

}  // namespace aif::sensors
