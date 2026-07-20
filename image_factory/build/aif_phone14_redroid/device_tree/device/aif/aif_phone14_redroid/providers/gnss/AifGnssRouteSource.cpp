/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include "AifGnssRouteSource.h"

#include <aidl/android/hardware/gnss/ElapsedRealtime.h>
#include <aidl/android/hardware/gnss/GnssConstellationType.h>
#include <utils/SystemClock.h>

#include <chrono>
#include <fstream>
#include <stdexcept>

namespace aif::gnss {
namespace {

using ::aidl::android::hardware::gnss::ElapsedRealtime;
using ::aidl::android::hardware::gnss::GnssConstellationType;
using ::aidl::android::hardware::gnss::GnssLocation;
using ::aidl::android::hardware::gnss::IGnssCallback;

constexpr int64_t kNanosecondsPerMillisecond = 1000000LL;

RouteModel LoadRoute(const std::string& path) {
    std::ifstream input(path);
    if (!input.good()) {
        throw std::runtime_error("missing AIF GNSS route: " + path);
    }
    return RouteModel::FromCsv(input);
}

int64_t CarrierFrequencyHz(Constellation constellation) {
    switch (constellation) {
        case Constellation::GPS:
        case Constellation::GALILEO:
        case Constellation::QZSS:
            return 1575420000LL;
        case Constellation::BEIDOU:
            return 1561098000LL;
        case Constellation::GLONASS:
            return 1602000000LL;
        case Constellation::SBAS:
            return 1575420000LL;
    }
    return 0;
}

}  // namespace

AifGnssRouteSource::AifGnssRouteSource(const std::string& routePath)
    : mRoute(LoadRoute(routePath)), mRouteStartNs(::android::elapsedRealtimeNano()) {}

void AifGnssRouteSource::reset() {
    std::lock_guard<std::mutex> lock(mMutex);
    mRouteStartNs = ::android::elapsedRealtimeNano();
}

GnssLocation AifGnssRouteSource::location() {
    std::lock_guard<std::mutex> lock(mMutex);
    const int64_t nowNs = ::android::elapsedRealtimeNano();
    const int64_t unixMs = std::chrono::duration_cast<std::chrono::milliseconds>(
                                   std::chrono::system_clock::now().time_since_epoch())
                                   .count();
    const Fix fix = mRoute.sample((nowNs - mRouteStartNs) / kNanosecondsPerMillisecond,
                                  nowNs, unixMs);
    GnssLocation location;
    location.gnssLocationFlags = GnssLocation::HAS_LAT_LONG | GnssLocation::HAS_ALTITUDE |
                                 GnssLocation::HAS_SPEED | GnssLocation::HAS_BEARING |
                                 GnssLocation::HAS_HORIZONTAL_ACCURACY |
                                 GnssLocation::HAS_VERTICAL_ACCURACY |
                                 GnssLocation::HAS_SPEED_ACCURACY |
                                 GnssLocation::HAS_BEARING_ACCURACY;
    location.latitudeDegrees = fix.latitudeDegrees;
    location.longitudeDegrees = fix.longitudeDegrees;
    location.altitudeMeters = fix.altitudeMeters;
    location.speedMetersPerSec = fix.speedMetersPerSecond;
    location.bearingDegrees = fix.bearingDegrees;
    location.horizontalAccuracyMeters = fix.horizontalAccuracyMeters;
    location.verticalAccuracyMeters = fix.verticalAccuracyMeters;
    location.speedAccuracyMetersPerSecond = fix.speedAccuracyMetersPerSecond;
    location.bearingAccuracyDegrees = fix.bearingAccuracyDegrees;
    location.timestampMillis = fix.unixTimestampMs;
    location.elapsedRealtime.flags = ElapsedRealtime::HAS_TIMESTAMP_NS |
                                     ElapsedRealtime::HAS_TIME_UNCERTAINTY_NS;
    location.elapsedRealtime.timestampNs = fix.monotonicTimestampNs;
    location.elapsedRealtime.timeUncertaintyNs = 1000000.0;
    return location;
}

std::vector<IGnssCallback::GnssSvInfo> AifGnssRouteSource::satellites() {
    std::lock_guard<std::mutex> lock(mMutex);
    const int64_t nowNs = ::android::elapsedRealtimeNano();
    const std::vector<Satellite> source = mRoute.satellites(nowNs);
    std::vector<IGnssCallback::GnssSvInfo> result;
    result.reserve(source.size());
    for (const Satellite& item : source) {
        IGnssCallback::GnssSvInfo satellite;
        satellite.svid = item.svid;
        satellite.constellation = static_cast<GnssConstellationType>(item.constellation);
        satellite.cN0Dbhz = item.carrierToNoiseDbHz;
        satellite.basebandCN0DbHz = item.carrierToNoiseDbHz - 1.5f;
        satellite.elevationDegrees = item.elevationDegrees;
        satellite.azimuthDegrees = item.azimuthDegrees;
        satellite.carrierFrequencyHz = CarrierFrequencyHz(item.constellation);
        satellite.svFlag =
                static_cast<int32_t>(IGnssCallback::GnssSvFlags::HAS_EPHEMERIS_DATA) |
                static_cast<int32_t>(IGnssCallback::GnssSvFlags::HAS_ALMANAC_DATA) |
                static_cast<int32_t>(IGnssCallback::GnssSvFlags::HAS_CARRIER_FREQUENCY) |
                (item.usedInFix
                         ? static_cast<int32_t>(IGnssCallback::GnssSvFlags::USED_IN_FIX)
                         : 0);
        result.push_back(satellite);
    }
    return result;
}

}  // namespace aif::gnss
