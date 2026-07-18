/*
 * Copyright (C) 2026 AIF Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include "list_aif_cameras.h"

#include <memory>

#include "AifVirtualCamera.h"

namespace android::hardware::camera::provider::implementation::hw {

void listAifCameras(const std::function<void(HwCameraFactory)>& cameraSink) {
    // Ordering is stable: logical camera 0 is BACK and camera 1 is FRONT.
    cameraSink([]() { return std::make_unique<AifVirtualCamera>(true); });
    cameraSink([]() { return std::make_unique<AifVirtualCamera>(false); });
}

}  // namespace android::hardware::camera::provider::implementation::hw
