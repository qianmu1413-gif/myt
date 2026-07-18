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

#include <aidl/android/hardware/sensors/BnSensors.h>

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <mutex>
#include <thread>
#include <vector>

namespace aif::sensors {

using Event = ::aidl::android::hardware::sensors::Event;
using EventPayload = Event::EventPayload;
using SensorInfo = ::aidl::android::hardware::sensors::SensorInfo;
using SensorType = ::aidl::android::hardware::sensors::SensorType;
using OperationMode = ::aidl::android::hardware::sensors::ISensors::OperationMode;

class EventCallback {
  public:
    virtual ~EventCallback() = default;
    virtual void postEvents(const std::vector<Event>& events, bool wakeup) = 0;
};

class Sensor {
  public:
    explicit Sensor(EventCallback* callback);
    virtual ~Sensor();

    const SensorInfo& getSensorInfo() const;
    void batch(int64_t samplingPeriodNs);
    virtual void activate(bool enable);
    ndk::ScopedAStatus flush();
    void setOperationMode(OperationMode mode);
    ndk::ScopedAStatus injectEvent(const Event& event);

  protected:
    virtual void readEventPayload(EventPayload& payload, int64_t timestampNs) = 0;
    virtual std::vector<Event> readEvents();
    bool isWakeUpSensor() const;

    bool mIsEnabled;
    int64_t mSamplingPeriodNs;
    int64_t mLastSampleTimeNs;
    SensorInfo mSensorInfo;
    std::mutex mRunMutex;
    std::condition_variable mWaitCv;

  private:
    void run();
    bool supportsDataInjection() const;

    std::atomic_bool mStopThread;
    EventCallback* const mCallback;
    OperationMode mMode;
    std::thread mRunThread;
};

class OnChangeSensor : public Sensor {
  public:
    explicit OnChangeSensor(EventCallback* callback);
    void activate(bool enable) override;

  protected:
    std::vector<Event> readEvents() override;

  private:
    Event mPreviousEvent;
    bool mPreviousEventSet;
};

class AccelerometerSensor final : public Sensor {
  public:
    AccelerometerSensor(int32_t sensorHandle, EventCallback* callback);

  private:
    void readEventPayload(EventPayload& payload, int64_t timestampNs) override;
};

class MagneticFieldSensor final : public Sensor {
  public:
    MagneticFieldSensor(int32_t sensorHandle, EventCallback* callback);

  private:
    void readEventPayload(EventPayload& payload, int64_t timestampNs) override;
};

class LightSensor final : public OnChangeSensor {
  public:
    LightSensor(int32_t sensorHandle, EventCallback* callback);

  private:
    void readEventPayload(EventPayload& payload, int64_t timestampNs) override;
};

class ProximitySensor final : public OnChangeSensor {
  public:
    ProximitySensor(int32_t sensorHandle, EventCallback* callback);

  private:
    void readEventPayload(EventPayload& payload, int64_t timestampNs) override;
};

}  // namespace aif::sensors
