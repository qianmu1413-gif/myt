#include "PowerThermalModel.h"

#include <cassert>
#include <fstream>
#include <iostream>
#include <stdexcept>

int main(int argc, char** argv) {
    assert(argc == 2);
    std::ifstream input(argv[1]);
    assert(input.good());
    const aif::power::ModelConfig config = aif::power::ModelConfig::FromKeyValue(input);

    aif::power::PowerThermalModel discharge(config);
    const auto initial = discharge.snapshot();
    const auto loaded = discharge.advance(600.0, 1.0,
                                          aif::power::ChargingScenario::UNPLUGGED,
                                          600'000'000'000LL);
    assert(loaded.capacityPercent < initial.capacityPercent);
    assert(loaded.currentMicroamps < 0);
    assert(loaded.cpuCelsius > initial.cpuCelsius + 10.0);
    assert(loaded.batteryCelsius > initial.batteryCelsius);
    assert(loaded.skinCelsius > initial.skinCelsius);
    assert(loaded.cpuSeverity != aif::power::ThermalSeverity::NONE);
    assert(loaded.cpuCoolingPowerLimitMw > 0);
    assert(loaded.cpuPowerMw >= 0);
    assert(loaded.cpuPowerMw <= loaded.cpuCoolingPowerLimitMw);
    assert(loaded.coolingTimeWindowMs == 1000);

    aif::power::PowerThermalModel charge(config);
    const auto beforeCharge = charge.snapshot();
    const auto charging = charge.advance(600.0, 0.1,
                                         aif::power::ChargingScenario::USB_FAST,
                                         600'000'000'000LL);
    assert(charging.capacityPercent > beforeCharge.capacityPercent);
    assert(charging.currentMicroamps > 0);
    assert(charging.chargingScenario == aif::power::ChargingScenario::USB_FAST);
    assert(charging.voltageMillivolts >= beforeCharge.voltageMillivolts);
    assert(charging.remainingEnergyNwh > beforeCharge.remainingEnergyNwh);

    const auto next = charge.advance(1.0, 0.5, aif::power::ChargingScenario::UNPLUGGED,
                                     601'000'000'000LL);
    assert(next.monotonicTimestampNs > charging.monotonicTimestampNs);
    assert(next.currentMicroamps != charging.currentMicroamps);

    bool rejected = false;
    try {
        charge.advance(1.0, 0.2, aif::power::ChargingScenario::UNPLUGGED,
                       600'000'000'000LL);
    } catch (const std::invalid_argument&) {
        rejected = true;
    }
    assert(rejected);

    std::cout << "POWER_THERMAL_MODEL_PASS\n";
    return 0;
}
