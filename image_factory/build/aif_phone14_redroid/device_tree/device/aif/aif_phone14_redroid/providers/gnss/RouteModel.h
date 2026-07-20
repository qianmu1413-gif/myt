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

#include <cstdint>
#include <istream>
#include <string>
#include <vector>

namespace aif::gnss {

struct RoutePoint {
    int64_t offsetMs;
    double latitudeDegrees;
    double longitudeDegrees;
    double altitudeMeters;
    double horizontalAccuracyMeters;
    double verticalAccuracyMeters;
};

struct Fix {
    int64_t monotonicTimestampNs;
    int64_t unixTimestampMs;
    double latitudeDegrees;
    double longitudeDegrees;
    double altitudeMeters;
    float speedMetersPerSecond;
    float bearingDegrees;
    float horizontalAccuracyMeters;
    float verticalAccuracyMeters;
    float speedAccuracyMetersPerSecond;
    float bearingAccuracyDegrees;
};

enum class Constellation : int32_t {
    GPS = 1,
    SBAS = 2,
    GLONASS = 3,
    QZSS = 4,
    BEIDOU = 5,
    GALILEO = 6,
};

struct Satellite {
    int32_t svid;
    Constellation constellation;
    float carrierToNoiseDbHz;
    float elevationDegrees;
    float azimuthDegrees;
    bool usedInFix;
};

class RouteModel {
  public:
    static RouteModel FromCsv(std::istream& input);

    explicit RouteModel(std::vector<RoutePoint> points);

    Fix sample(int64_t routeElapsedMs, int64_t monotonicTimestampNs,
               int64_t unixTimestampMs) const;
    std::vector<Satellite> satellites(int64_t monotonicTimestampNs) const;

    size_t pointCount() const { return mPoints.size(); }
    int64_t durationMs() const { return mPoints.back().offsetMs; }

  private:
    std::vector<RoutePoint> mPoints;
};

}  // namespace aif::gnss
