#include "RouteModel.h"

#include <cassert>
#include <cmath>
#include <fstream>
#include <iostream>
#include <stdexcept>

int main(int argc, char** argv) {
    assert(argc == 2);
    std::ifstream input(argv[1]);
    assert(input.good());
    const aif::gnss::RouteModel route = aif::gnss::RouteModel::FromCsv(input);
    assert(route.pointCount() == 7);
    assert(route.durationMs() == 90000);

    const auto first = route.sample(0, 1'000'000'000LL, 1'700'000'000'000LL);
    const auto moved = route.sample(20'000, 21'000'000'000LL, 1'700'000'020'000LL);
    assert(first.monotonicTimestampNs == 1'000'000'000LL);
    assert(moved.monotonicTimestampNs > first.monotonicTimestampNs);
    assert(std::abs(first.latitudeDegrees - moved.latitudeDegrees) > 0.00001);
    assert(moved.speedMetersPerSecond > 0.2f);
    assert(moved.speedMetersPerSecond < 12.0f);
    assert(moved.bearingDegrees >= 0.0f && moved.bearingDegrees < 360.0f);
    assert(moved.horizontalAccuracyMeters >= 2.0f);

    const auto looped = route.sample(90'000, 91'000'000'000LL,
                                     1'700'000'090'000LL);
    assert(std::abs(looped.latitudeDegrees - first.latitudeDegrees) < 1.0e-9);
    assert(std::abs(looped.longitudeDegrees - first.longitudeDegrees) < 1.0e-9);

    const auto satellitesA = route.satellites(1'000'000'000LL);
    const auto satellitesB = route.satellites(31'000'000'000LL);
    assert(satellitesA.size() == 12);
    assert(satellitesB.size() == satellitesA.size());
    size_t used = 0;
    bool changed = false;
    for (size_t i = 0; i < satellitesA.size(); ++i) {
        used += satellitesA[i].usedInFix ? 1 : 0;
        changed = changed ||
                  std::abs(satellitesA[i].carrierToNoiseDbHz -
                           satellitesB[i].carrierToNoiseDbHz) > 0.01f;
    }
    assert(used >= 6);
    assert(changed);

    bool rejected = false;
    try {
        route.sample(-1, 0, 0);
    } catch (const std::invalid_argument&) {
        rejected = true;
    }
    assert(rejected);

    std::cout << "GNSS_ROUTE_MODEL_PASS\n";
    return 0;
}
