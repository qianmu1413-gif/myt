/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include "AifHealth.h"
#include "AifThermal.h"
#include "EnvironmentRuntime.h"
#include "PowerThermalModel.h"

#include <android-base/logging.h>
#include <android/binder_manager.h>
#include <android/binder_process.h>

#include <cstdlib>
#include <fstream>
#include <memory>
#include <string>

namespace {
constexpr char kConfigPath[] = "/vendor/etc/aif/power_thermal.conf";

template <typename Service>
void Register(const std::shared_ptr<Service>& service) {
    const std::string instance = std::string(Service::descriptor) + "/default";
    CHECK_EQ(AServiceManager_addService(service->asBinder().get(), instance.c_str()), STATUS_OK);
}
}  // namespace

int main() {
    ABinderProcess_setThreadPoolMaxThreadCount(2);
    ABinderProcess_startThreadPool();

    std::ifstream configInput(kConfigPath);
    CHECK(configInput.good()) << "Missing power/thermal configuration: " << kConfigPath;
    auto runtime = std::make_shared<aif::power::EnvironmentRuntime>(
            aif::power::ModelConfig::FromKeyValue(configInput));
    auto health = ndk::SharedRefBase::make<aif::power::AifHealth>(runtime);
    auto thermal = ndk::SharedRefBase::make<aif::power::AifThermal>(runtime);
    Register(health);
    Register(thermal);

    ABinderProcess_joinThreadPool();
    return EXIT_FAILURE;
}
