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

#include "aif/sensors/Sensor.h"

#include <utils/SystemClock.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <iterator>

namespace aif::sensors {
namespace {

using BnSensors = ::aidl::android::hardware::sensors::BnSensors;
using MetaDataEventType = EventPayload::MetaData::MetaDataEventType;
using SensorStatus = ::aidl::android::hardware::sensors::SensorStatus;

constexpr int64_t kNanosecondsPerSecond = 1000LL * 1000LL * 1000LL;
constexpr int64_t kOnChangePollPeriodNs = 200LL * 1000LL * 1000LL;
constexpr int32_t kDefaultMaxDelayUs = 10 * 1000 * 1000;
constexpr float kGravity = 9.80665f;

double SecondsFromBoot(int64_t timestampNs) {
    return static_cast<double>(timestampNs) / static_cast<double>(kNanosecondsPerSecond);
}

}  // namespace

Sensor::Sensor(EventCallback* callback)
    : mIsEnabled(false),
      mSamplingPeriodNs(kOnChangePollPeriodNs),
      mLastSampleTimeNs(0),
      mStopThread(false),
      mCallback(callback),
      mMode(OperationMode::NORMAL),
      mRunThread(&Sensor::run, this) {}

Sensor::~Sensor() {
    {
        std::lock_guard<std::mutex> lock(mRunMutex);
        mStopThread = true;
        mIsEnabled = false;
        mWaitCv.notify_all();
    }
    if (mRunThread.joinable()) {
        mRunThread.join();
    }
}

const SensorInfo& Sensor::getSensorInfo() const {
    return mSensorInfo;
}

void Sensor::batch(int64_t samplingPeriodNs) {
    std::lock_guard<std::mutex> lock(mRunMutex);
    const int64_t minPeriodNs = mSensorInfo.minDelayUs * 1000LL;
    const int64_t maxPeriodNs = mSensorInfo.maxDelayUs * 1000LL;
    const int64_t effectiveMinPeriodNs =
            minPeriodNs == 0 ? kOnChangePollPeriodNs : minPeriodNs;
    mSamplingPeriodNs =
            std::clamp(samplingPeriodNs, effectiveMinPeriodNs, maxPeriodNs);
    mWaitCv.notify_all();
}

void Sensor::activate(bool enable) {
    std::lock_guard<std::mutex> lock(mRunMutex);
    if (mIsEnabled != enable) {
        mIsEnabled = enable;
        mWaitCv.notify_all();
    }
}

ndk::ScopedAStatus Sensor::flush() {
    std::lock_guard<std::mutex> lock(mRunMutex);
    if (!mIsEnabled ||
        (mSensorInfo.flags & static_cast<uint32_t>(SensorInfo::SENSOR_FLAG_BITS_ONE_SHOT_MODE))) {
        return ndk::ScopedAStatus::fromServiceSpecificError(
                static_cast<int32_t>(BnSensors::ERROR_BAD_VALUE));
    }

    Event event;
    event.sensorHandle = mSensorInfo.sensorHandle;
    event.sensorType = SensorType::META_DATA;
    EventPayload::MetaData metadata = {
            .what = MetaDataEventType::META_DATA_FLUSH_COMPLETE,
    };
    event.payload.set<EventPayload::Tag::meta>(metadata);
    mCallback->postEvents({event}, isWakeUpSensor());
    return ndk::ScopedAStatus::ok();
}

void Sensor::setOperationMode(OperationMode mode) {
    std::lock_guard<std::mutex> lock(mRunMutex);
    if (mMode != mode) {
        mMode = mode;
        mWaitCv.notify_all();
    }
}

bool Sensor::supportsDataInjection() const {
    return mSensorInfo.flags &
           static_cast<uint32_t>(SensorInfo::SENSOR_FLAG_BITS_DATA_INJECTION);
}

ndk::ScopedAStatus Sensor::injectEvent(const Event& event) {
    std::lock_guard<std::mutex> lock(mRunMutex);
    if (event.sensorType == SensorType::ADDITIONAL_INFO) {
        return ndk::ScopedAStatus::ok();
    }
    if (!supportsDataInjection()) {
        return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
    }
    if (mMode != OperationMode::DATA_INJECTION) {
        return ndk::ScopedAStatus::fromServiceSpecificError(
                static_cast<int32_t>(BnSensors::ERROR_BAD_VALUE));
    }
    mCallback->postEvents({event}, isWakeUpSensor());
    return ndk::ScopedAStatus::ok();
}

void Sensor::run() {
    std::unique_lock<std::mutex> lock(mRunMutex);
    while (!mStopThread) {
        if (!mIsEnabled || mMode == OperationMode::DATA_INJECTION) {
            mWaitCv.wait(lock, [this] {
                return mStopThread || (mIsEnabled && mMode == OperationMode::NORMAL);
            });
            continue;
        }

        const int64_t now = ::android::elapsedRealtimeNano();
        const int64_t nextSampleTime = mLastSampleTimeNs + mSamplingPeriodNs;
        if (now >= nextSampleTime) {
            mLastSampleTimeNs = now;
            mCallback->postEvents(readEvents(), isWakeUpSensor());
            continue;
        }
        mWaitCv.wait_for(lock, std::chrono::nanoseconds(nextSampleTime - now));
    }
}

bool Sensor::isWakeUpSensor() const {
    return mSensorInfo.flags & static_cast<uint32_t>(SensorInfo::SENSOR_FLAG_BITS_WAKE_UP);
}

std::vector<Event> Sensor::readEvents() {
    Event event;
    event.sensorHandle = mSensorInfo.sensorHandle;
    event.sensorType = mSensorInfo.type;
    event.timestamp = ::android::elapsedRealtimeNano();
    std::memset(&event.payload, 0, sizeof(event.payload));
    readEventPayload(event.payload, event.timestamp);
    return {event};
}

OnChangeSensor::OnChangeSensor(EventCallback* callback)
    : Sensor(callback), mPreviousEventSet(false) {}

void OnChangeSensor::activate(bool enable) {
    std::lock_guard<std::mutex> lock(mRunMutex);
    if (mIsEnabled != enable) {
        mIsEnabled = enable;
        if (!enable) {
            mPreviousEventSet = false;
        }
        mWaitCv.notify_all();
    }
}

std::vector<Event> OnChangeSensor::readEvents() {
    std::vector<Event> events = Sensor::readEvents();
    if (events.empty()) {
        return {};
    }
    const Event& event = events.front();
    if (mPreviousEventSet &&
        std::memcmp(&mPreviousEvent.payload, &event.payload, sizeof(event.payload)) == 0) {
        return {};
    }
    mPreviousEvent = event;
    mPreviousEventSet = true;
    return events;
}

AccelerometerSensor::AccelerometerSensor(int32_t sensorHandle, EventCallback* callback)
    : Sensor(callback) {
    mSensorInfo.sensorHandle = sensorHandle;
    mSensorInfo.name = "AIF Accelerometer";
    mSensorInfo.vendor = "AIF Project";
    mSensorInfo.version = 1;
    mSensorInfo.type = SensorType::ACCELEROMETER;
    mSensorInfo.typeAsString = "";
    mSensorInfo.maxRange = 78.4532f;
    mSensorInfo.resolution = 0.001f;
    mSensorInfo.power = 0.15f;
    mSensorInfo.minDelayUs = 10 * 1000;
    mSensorInfo.maxDelayUs = kDefaultMaxDelayUs;
    mSensorInfo.fifoReservedEventCount = 0;
    mSensorInfo.fifoMaxEventCount = 0;
    mSensorInfo.requiredPermission = "";
    mSensorInfo.flags =
            static_cast<uint32_t>(SensorInfo::SENSOR_FLAG_BITS_DATA_INJECTION);
}

void AccelerometerSensor::readEventPayload(EventPayload& payload, int64_t timestampNs) {
    const double seconds = SecondsFromBoot(timestampNs);
    const float x = 0.18f * std::sin(seconds * 1.7);
    const float y = 0.14f * std::cos(seconds * 1.1);
    const float horizontalSquared = x * x + y * y;
    const float z = std::sqrt(kGravity * kGravity - horizontalSquared);
    EventPayload::Vec3 value = {
            .x = x,
            .y = y,
            .z = z,
            .status = SensorStatus::ACCURACY_HIGH,
    };
    payload.set<EventPayload::Tag::vec3>(value);
}

MagneticFieldSensor::MagneticFieldSensor(int32_t sensorHandle, EventCallback* callback)
    : Sensor(callback) {
    mSensorInfo.sensorHandle = sensorHandle;
    mSensorInfo.name = "AIF Magnetic Field";
    mSensorInfo.vendor = "AIF Project";
    mSensorInfo.version = 1;
    mSensorInfo.type = SensorType::MAGNETIC_FIELD;
    mSensorInfo.typeAsString = "";
    mSensorInfo.maxRange = 1300.0f;
    mSensorInfo.resolution = 0.01f;
    mSensorInfo.power = 0.20f;
    mSensorInfo.minDelayUs = 20 * 1000;
    mSensorInfo.maxDelayUs = kDefaultMaxDelayUs;
    mSensorInfo.fifoReservedEventCount = 0;
    mSensorInfo.fifoMaxEventCount = 0;
    mSensorInfo.requiredPermission = "";
    mSensorInfo.flags =
            static_cast<uint32_t>(SensorInfo::SENSOR_FLAG_BITS_DATA_INJECTION);
}

void MagneticFieldSensor::readEventPayload(EventPayload& payload, int64_t timestampNs) {
    const double seconds = SecondsFromBoot(timestampNs);
    EventPayload::Vec3 value = {
            .x = static_cast<float>(24.0 + 1.8 * std::sin(seconds * 0.37)),
            .y = static_cast<float>(-4.0 + 1.2 * std::cos(seconds * 0.29)),
            .z = static_cast<float>(41.0 + 0.9 * std::sin(seconds * 0.23)),
            .status = SensorStatus::ACCURACY_HIGH,
    };
    payload.set<EventPayload::Tag::vec3>(value);
}

LightSensor::LightSensor(int32_t sensorHandle, EventCallback* callback)
    : OnChangeSensor(callback) {
    mSensorInfo.sensorHandle = sensorHandle;
    mSensorInfo.name = "AIF Ambient Light";
    mSensorInfo.vendor = "AIF Project";
    mSensorInfo.version = 1;
    mSensorInfo.type = SensorType::LIGHT;
    mSensorInfo.typeAsString = "";
    mSensorInfo.maxRange = 43000.0f;
    mSensorInfo.resolution = 0.1f;
    mSensorInfo.power = 0.10f;
    mSensorInfo.minDelayUs = 0;
    mSensorInfo.maxDelayUs = kDefaultMaxDelayUs;
    mSensorInfo.fifoReservedEventCount = 0;
    mSensorInfo.fifoMaxEventCount = 0;
    mSensorInfo.requiredPermission = "";
    mSensorInfo.flags = static_cast<uint32_t>(SensorInfo::SENSOR_FLAG_BITS_ON_CHANGE_MODE);
}

void LightSensor::readEventPayload(EventPayload& payload, int64_t timestampNs) {
    const double seconds = SecondsFromBoot(timestampNs);
    const float lux = 180.0f + 120.0f * std::sin(seconds * 0.41);
    payload.set<EventPayload::Tag::scalar>(std::max(0.0f, lux));
}

ProximitySensor::ProximitySensor(int32_t sensorHandle, EventCallback* callback)
    : OnChangeSensor(callback) {
    mSensorInfo.sensorHandle = sensorHandle;
    mSensorInfo.name = "AIF Proximity";
    mSensorInfo.vendor = "AIF Project";
    mSensorInfo.version = 1;
    mSensorInfo.type = SensorType::PROXIMITY;
    mSensorInfo.typeAsString = "";
    mSensorInfo.maxRange = 5.0f;
    mSensorInfo.resolution = 0.1f;
    mSensorInfo.power = 0.12f;
    mSensorInfo.minDelayUs = 0;
    mSensorInfo.maxDelayUs = kDefaultMaxDelayUs;
    mSensorInfo.fifoReservedEventCount = 0;
    mSensorInfo.fifoMaxEventCount = 0;
    mSensorInfo.requiredPermission = "";
    mSensorInfo.flags = static_cast<uint32_t>(SensorInfo::SENSOR_FLAG_BITS_ON_CHANGE_MODE |
                                              SensorInfo::SENSOR_FLAG_BITS_WAKE_UP);
}

void ProximitySensor::readEventPayload(EventPayload& payload, int64_t timestampNs) {
    static constexpr float kDistanceCycleCm[] = {5.0f, 2.5f, 0.0f, 2.5f};
    const int64_t halfSecondTicks = timestampNs / (500LL * 1000LL * 1000LL);
    const size_t index = static_cast<size_t>(halfSecondTicks) % std::size(kDistanceCycleCm);
    payload.set<EventPayload::Tag::scalar>(kDistanceCycleCm[index]);
}

}  // namespace aif::sensors
