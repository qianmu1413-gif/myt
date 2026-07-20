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

#include "PowerThermalModel.h"

#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <thread>
#include <utility>
#include <vector>

namespace aif::power {

class EnvironmentRuntime {
  public:
    using Observer = std::function<void(const EnvironmentSnapshot&)>;

    explicit EnvironmentRuntime(ModelConfig config);
    ~EnvironmentRuntime();

    uint64_t addObserver(Observer observer);
    void removeObserver(uint64_t observerId);
    EnvironmentSnapshot snapshot() const;
    void publishNow();

  private:
    struct ObserverState {
        explicit ObserverState(Observer value) : observer(std::move(value)) {}

        Observer observer;
        std::size_t inFlight = 0;
        bool active = true;
    };

    void run();
    std::vector<std::shared_ptr<ObserverState>> collectObserversLocked();
    void dispatch(const EnvironmentSnapshot& snapshot,
                  const std::vector<std::shared_ptr<ObserverState>>& observers);
    static double readNormalizedLoad();
    ChargingScenario readChargingScenario() const;

    mutable std::mutex mMutex;
    std::condition_variable mWake;
    std::condition_variable mObserverIdle;
    PowerThermalModel mModel;
    std::map<uint64_t, std::shared_ptr<ObserverState>> mObservers;
    uint64_t mNextObserverId = 1;
    bool mExit = false;
    std::thread mThread;
};

}  // namespace aif::power
