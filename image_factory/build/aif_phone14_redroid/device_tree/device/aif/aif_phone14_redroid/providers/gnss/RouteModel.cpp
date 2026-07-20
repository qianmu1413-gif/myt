/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include "RouteModel.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <sstream>
#include <stdexcept>

namespace aif::gnss {
namespace {

constexpr double kEarthRadiusMeters = 6371008.8;
constexpr double kPi = 3.14159265358979323846;

double ToRadians(double degrees) {
    return degrees * kPi / 180.0;
}

double ToDegrees(double radians) {
    return radians * 180.0 / kPi;
}

double DistanceMeters(const RoutePoint& from, const RoutePoint& to) {
    const double lat1 = ToRadians(from.latitudeDegrees);
    const double lat2 = ToRadians(to.latitudeDegrees);
    const double dLat = lat2 - lat1;
    const double dLon = ToRadians(to.longitudeDegrees - from.longitudeDegrees);
    const double a = std::sin(dLat / 2.0) * std::sin(dLat / 2.0) +
                     std::cos(lat1) * std::cos(lat2) *
                             std::sin(dLon / 2.0) * std::sin(dLon / 2.0);
    return 2.0 * kEarthRadiusMeters * std::atan2(std::sqrt(a), std::sqrt(1.0 - a));
}

double BearingDegrees(const RoutePoint& from, const RoutePoint& to) {
    const double lat1 = ToRadians(from.latitudeDegrees);
    const double lat2 = ToRadians(to.latitudeDegrees);
    const double dLon = ToRadians(to.longitudeDegrees - from.longitudeDegrees);
    const double y = std::sin(dLon) * std::cos(lat2);
    const double x = std::cos(lat1) * std::sin(lat2) -
                     std::sin(lat1) * std::cos(lat2) * std::cos(dLon);
    double bearing = ToDegrees(std::atan2(y, x));
    if (bearing < 0.0) {
        bearing += 360.0;
    }
    return bearing;
}

std::string Trim(std::string value) {
    const auto first = value.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) {
        return {};
    }
    const auto last = value.find_last_not_of(" \t\r\n");
    return value.substr(first, last - first + 1);
}

double ParseDouble(const std::string& raw, size_t lineNumber) {
    size_t consumed = 0;
    const std::string value = Trim(raw);
    double parsed = 0.0;
    try {
        parsed = std::stod(value, &consumed);
    } catch (const std::exception&) {
        throw std::invalid_argument("invalid route number on line " +
                                    std::to_string(lineNumber));
    }
    if (consumed != value.size() || !std::isfinite(parsed)) {
        throw std::invalid_argument("invalid route number on line " +
                                    std::to_string(lineNumber));
    }
    return parsed;
}

int64_t ParseOffset(const std::string& raw, size_t lineNumber) {
    size_t consumed = 0;
    const std::string value = Trim(raw);
    int64_t parsed = 0;
    try {
        parsed = std::stoll(value, &consumed);
    } catch (const std::exception&) {
        throw std::invalid_argument("invalid route offset on line " +
                                    std::to_string(lineNumber));
    }
    if (consumed != value.size()) {
        throw std::invalid_argument("invalid route offset on line " +
                                    std::to_string(lineNumber));
    }
    return parsed;
}

std::vector<std::string> SplitCsv(const std::string& line) {
    std::vector<std::string> fields;
    std::istringstream stream(line);
    std::string field;
    while (std::getline(stream, field, ',')) {
        fields.push_back(field);
    }
    return fields;
}

double Interpolate(double from, double to, double ratio) {
    return from + (to - from) * ratio;
}

}  // namespace

RouteModel RouteModel::FromCsv(std::istream& input) {
    std::vector<RoutePoint> points;
    std::string line;
    size_t lineNumber = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        const std::string cleaned = Trim(line);
        if (cleaned.empty() || cleaned[0] == '#') {
            continue;
        }
        const std::vector<std::string> fields = SplitCsv(cleaned);
        if (fields.size() != 6) {
            throw std::invalid_argument("route line must contain 6 fields on line " +
                                        std::to_string(lineNumber));
        }
        RoutePoint point = {
                .offsetMs = ParseOffset(fields[0], lineNumber),
                .latitudeDegrees = ParseDouble(fields[1], lineNumber),
                .longitudeDegrees = ParseDouble(fields[2], lineNumber),
                .altitudeMeters = ParseDouble(fields[3], lineNumber),
                .horizontalAccuracyMeters = ParseDouble(fields[4], lineNumber),
                .verticalAccuracyMeters = ParseDouble(fields[5], lineNumber),
        };
        points.push_back(point);
    }
    return RouteModel(std::move(points));
}

RouteModel::RouteModel(std::vector<RoutePoint> points) : mPoints(std::move(points)) {
    if (mPoints.size() < 2 || mPoints.front().offsetMs != 0 ||
        mPoints.back().offsetMs <= 0) {
        throw std::invalid_argument("route requires at least two points starting at 0 ms");
    }
    for (size_t i = 0; i < mPoints.size(); ++i) {
        const RoutePoint& point = mPoints[i];
        if (point.latitudeDegrees < -90.0 || point.latitudeDegrees > 90.0 ||
            point.longitudeDegrees < -180.0 || point.longitudeDegrees > 180.0 ||
            point.horizontalAccuracyMeters <= 0.0 || point.verticalAccuracyMeters <= 0.0) {
            throw std::invalid_argument("route point is outside GNSS bounds");
        }
        if (i > 0 && point.offsetMs <= mPoints[i - 1].offsetMs) {
            throw std::invalid_argument("route offsets must be strictly increasing");
        }
    }
}

Fix RouteModel::sample(int64_t routeElapsedMs, int64_t monotonicTimestampNs,
                       int64_t unixTimestampMs) const {
    if (routeElapsedMs < 0 || monotonicTimestampNs < 0 || unixTimestampMs < 0) {
        throw std::invalid_argument("GNSS sample time must be non-negative");
    }
    const int64_t wrappedMs = routeElapsedMs % durationMs();
    const auto next = std::upper_bound(
            mPoints.begin(), mPoints.end(), wrappedMs,
            [](int64_t offset, const RoutePoint& point) { return offset < point.offsetMs; });
    const RoutePoint& to = *next;
    const RoutePoint& from = *(next - 1);
    const double segmentMs = static_cast<double>(to.offsetMs - from.offsetMs);
    const double ratio = static_cast<double>(wrappedMs - from.offsetMs) / segmentMs;
    const double distanceMeters = DistanceMeters(from, to);

    return {
            .monotonicTimestampNs = monotonicTimestampNs,
            .unixTimestampMs = unixTimestampMs,
            .latitudeDegrees = Interpolate(from.latitudeDegrees, to.latitudeDegrees, ratio),
            .longitudeDegrees = Interpolate(from.longitudeDegrees, to.longitudeDegrees, ratio),
            .altitudeMeters = Interpolate(from.altitudeMeters, to.altitudeMeters, ratio),
            .speedMetersPerSecond =
                    static_cast<float>(distanceMeters / (segmentMs / 1000.0)),
            .bearingDegrees = static_cast<float>(BearingDegrees(from, to)),
            .horizontalAccuracyMeters = static_cast<float>(Interpolate(
                    from.horizontalAccuracyMeters, to.horizontalAccuracyMeters, ratio)),
            .verticalAccuracyMeters = static_cast<float>(Interpolate(
                    from.verticalAccuracyMeters, to.verticalAccuracyMeters, ratio)),
            .speedAccuracyMetersPerSecond = 0.35f,
            .bearingAccuracyDegrees = 2.0f,
    };
}

std::vector<Satellite> RouteModel::satellites(int64_t monotonicTimestampNs) const {
    if (monotonicTimestampNs < 0) {
        throw std::invalid_argument("GNSS monotonic time must be non-negative");
    }
    const double seconds = static_cast<double>(monotonicTimestampNs) / 1.0e9;
    const std::array<std::pair<int32_t, Constellation>, 12> identities = {{
            {3, Constellation::GPS},       {7, Constellation::GPS},
            {11, Constellation::GPS},      {19, Constellation::GPS},
            {24, Constellation::GPS},      {6, Constellation::BEIDOU},
            {12, Constellation::BEIDOU},   {22, Constellation::BEIDOU},
            {5, Constellation::GALILEO},   {15, Constellation::GALILEO},
            {4, Constellation::GLONASS},   {14, Constellation::GLONASS},
    }};
    std::vector<Satellite> result;
    result.reserve(identities.size());
    for (size_t i = 0; i < identities.size(); ++i) {
        const double phase = seconds * 0.013 + static_cast<double>(i) * 0.71;
        result.push_back({
                .svid = identities[i].first,
                .constellation = identities[i].second,
                .carrierToNoiseDbHz = static_cast<float>(35.0 + 7.0 * std::sin(phase)),
                .elevationDegrees = static_cast<float>(28.0 + 48.0 *
                                                        (0.5 + 0.5 * std::sin(phase * 0.53))),
                .azimuthDegrees = static_cast<float>(std::fmod(
                        31.0 * static_cast<double>(i) + seconds * 0.18, 360.0)),
                .usedInFix = i < 8,
        });
    }
    return result;
}

}  // namespace aif::gnss
