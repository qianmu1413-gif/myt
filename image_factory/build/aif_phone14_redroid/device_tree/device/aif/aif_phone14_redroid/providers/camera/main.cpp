/*
 * Copyright (C) 2023 The Android Open Source Project
 * Copyright (C) 2026 AIF Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include <vector>

#include "HwCamera.h"
#include "list_aif_cameras.h"
#include "service_entry.h"

int main() {
    using android::hardware::camera::provider::implementation::Span;
    using android::hardware::camera::provider::implementation::hw::HwCameraFactory;
    using android::hardware::camera::provider::implementation::hw::listAifCameras;

    std::vector<HwCameraFactory> cameras;
    listAifCameras([&cameras](HwCameraFactory camera) {
        cameras.push_back(std::move(camera));
    });

    return serviceEntry(0,
                        Span<const HwCameraFactory>(cameras.begin(), cameras.end()),
                        4);
}
