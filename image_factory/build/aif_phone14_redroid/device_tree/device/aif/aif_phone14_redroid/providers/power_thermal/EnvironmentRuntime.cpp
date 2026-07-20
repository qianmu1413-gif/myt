/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include "EnvironmentRuntime.h"

#include <android-base/properties.h>
#include <utils/SystemClock.h>

#include <algorithm>
#include <chrono>
#include <fstream>
#include <string>
#include <unistd.h>
#include <utility>
#include <vector>

namespace aif::power {
namespace {

constexpr int64_t kNanosecondsPerSecond = 1000000000LL;
constexpr char kScenarioProperty[] = "persist.vendor.aif.power.scenario";

}  // namespace

EnvironmentRuntime::EnvironmentRuntime(ModelConfig config) : mModel(config) {
    const int64_t nowNs = ::android::elapsedRealtimeNano();
    mModel.advance(0.0, readNormalizedLoad(), readChargingScenario(), nowNs);
    mThread = std::thread(&EnvironmentRuntime::run, this);
}

EnvironmentRuntime::~EnvironmentRuntime() {
    {
        std::lock_guard<std::mutex> lock(mMutex);
        mExit = true;
    }
    mWake.notify_all();
    if (mThread.joinable()) {
        mThread.join();
    }
}

uint64_t EnvironmentRuntime::addObserver(Observer observer) {
    std::lock_guard<std::mutex> lock(mMutex);
    const uint64_t id = mNextObserverId++;
    mObservers.emplace(id, std::make_shared<ObserverState>(std::move(observer)));
    return id;
}

void EnvironmentRuntime::removeObserver(uint64_t observerId) {
    std::unique_lock<std::mutex> lock(mMutex);
    const auto found = mObservers.find(observerId);
    if (found == mObservers.end()) {
        return;
    }
    const std::shared_ptr<ObserverState> state = found->second;
    state->active = false;
    mObservers.erase(found);
    mObserverIdle.wait(lock, [&state] { return state->inFlight == 0; });
}

EnvironmentSnapshot EnvironmentRuntime::snapshot() const {
    std::lock_guard<std::mutex> lock(mMutex);
    return mModel.snapshot();
}

void EnvironmentRuntime::publishNow() {
    std::vector<std::shared_ptr<ObserverState>> observers;
    EnvironmentSnapshot current;
    {
        std::lock_guard<std::mutex> lock(mMutex);
        current = mModel.snapshot();
        observers = collectObserversLocked();
    }
    dispatch(current, observers);
}

void EnvironmentRuntime::run() {
    int64_t previousNs = ::android::elapsedRealtimeNano();
    std::unique_lock<std::mutex> lock(mMutex);
    while (!mExit) {
        mWake.wait_for(lock, std::chrono::seconds(1), [this] { return mExit; });
        if (mExit) {
            break;
        }
        const int64_t nowNs = ::android::elapsedRealtimeNano();
        const double elapsedSeconds =
                static_cast<double>(nowNs - previousNs) / kNanosecondsPerSecond;
        previousNs = nowNs;
        const double load = readNormalizedLoad();
        const ChargingScenario scenario = readChargingScenario();
        const EnvironmentSnapshot current =
                mModel.advance(elapsedSeconds, load, scenario, nowNs);
        const std::vector<std::shared_ptr<ObserverState>> observers =
                collectObserversLocked();
        lock.unlock();
        dispatch(current, observers);
        lock.lock();
    }
}

std::vector<std::shared_ptr<EnvironmentRuntime::ObserverState>>
EnvironmentRuntime::collectObserversLocked() {
    std::vector<std::shared_ptr<ObserverState>> observers;
    observers.reserve(mObservers.size());
    for (const auto& [id, state] : mObservers) {
        (void)id;
        if (state->active) {
            ++state->inFlight;
            observers.push_back(state);
        }
    }
    return observers;
}

void EnvironmentRuntime::dispatch(
        const EnvironmentSnapshot& snapshot,
        const std::vector<std::shared_ptr<ObserverState>>& observers) {
    for (const std::shared_ptr<ObserverState>& state : observers) {
        const auto finish = [this, &state] {
            {
                std::lock_guard<std::mutex> lock(mMutex);
                --state->inFlight;
            }
            mObserverIdle.notify_all();
        };
        try {
            state->observer(snapshot);
        } catch (...) {
            finish();
            throw;
        }
        finish();
    }
}

double EnvironmentRuntime::readNormalizedLoad() {
    std::ifstream loadAverage("/proc/loadavg");
    double oneMinuteLoad = 0.0;
    if (!(loadAverage >> oneMinuteLoad)) {
        return 0.0;
    }
    const long onlineCpus = std::max<long>(1, sysconf(_SC_NPROCESSORS_ONLN));
    return std::clamp(oneMinuteLoad / static_cast<double>(onlineCpus), 0.0, 1.0);
}

ChargingScenario EnvironmentRuntime::readChargingScenario() const {
    const ChargingScenario fallback = mModel.snapshot().chargingScenario;
    const std::string scenario =
            ::android::base::GetProperty(kScenarioProperty, ChargingScenarioName(fallback));
    return ParseChargingScenario(scenario.c_str(), fallback);
}

}  // namespace aif::power
