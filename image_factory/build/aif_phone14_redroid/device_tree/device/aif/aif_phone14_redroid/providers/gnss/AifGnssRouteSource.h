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

#include "RouteModel.h"

#include <aidl/android/hardware/gnss/GnssLocation.h>
#include <aidl/android/hardware/gnss/IGnssCallback.h>

#include <cstdint>
#include <mutex>
#include <string>
#include <vector>

namespace aif::gnss {

class AifGnssRouteSource {
  public:
    explicit AifGnssRouteSource(const std::string& routePath);

    void reset();
    ::aidl::android::hardware::gnss::GnssLocation location();
    std::vector<::aidl::android::hardware::gnss::IGnssCallback::GnssSvInfo>
    satellites();

  private:
    RouteModel mRoute;
    std::mutex mMutex;
    int64_t mRouteStartNs;
};

}  // namespace aif::gnss
