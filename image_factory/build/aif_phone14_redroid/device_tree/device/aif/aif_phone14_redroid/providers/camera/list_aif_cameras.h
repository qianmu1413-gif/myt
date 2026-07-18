/*
 * Copyright (C) 2026 AIF Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#pragma once

#include <functional>

#include "HwCamera.h"

namespace android::hardware::camera::provider::implementation::hw {

void listAifCameras(const std::function<void(HwCameraFactory)>& cameraSink);

}  // namespace android::hardware::camera::provider::implementation::hw
