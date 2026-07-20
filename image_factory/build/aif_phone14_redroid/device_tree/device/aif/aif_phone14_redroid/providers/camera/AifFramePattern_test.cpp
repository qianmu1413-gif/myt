/*
 * Copyright (C) 2026 AIF Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

#include "AifFramePattern.h"

#include <cassert>
#include <cstdint>
#include <limits>
#include <vector>

namespace {

uint64_t renderSignature(uint64_t sequence, bool frontFacing) {
    constexpr uint32_t kWidth = 640;
    constexpr uint32_t kHeight = 480;
    constexpr size_t kYStride = kWidth + 16;
    constexpr size_t kCStride = kWidth / 2 + 8;
    std::vector<uint8_t> y(kYStride * kHeight, 0xa5);
    std::vector<uint8_t> cb(kCStride * (kHeight / 2), 0xa5);
    std::vector<uint8_t> cr(kCStride * (kHeight / 2), 0xa5);

    const aif::camera::Yuv420Layout layout{
            y.data(), cb.data(), cr.data(), kYStride, kCStride, 1};
    assert(aif::camera::fillYuv420(
            kWidth, kHeight, sequence, frontFacing, layout));

    // Padding must not be overwritten.
    assert(y[kWidth] == 0xa5);
    assert(cb[kWidth / 2] == 0xa5);
    assert(cr[kWidth / 2] == 0xa5);
    return aif::camera::sampledFrameSignature(kWidth, kHeight, layout);
}

void verifyInterleavedAndInvalidYuvLayouts() {
    constexpr uint32_t kWidth = 16;
    constexpr uint32_t kHeight = 8;
    constexpr size_t kYStride = 20;
    constexpr size_t kCStride = 20;
    std::vector<uint8_t> y(kYStride * kHeight, 0xa5);
    std::vector<uint8_t> chroma(kCStride * (kHeight / 2), 0xa5);

    const aif::camera::Yuv420Layout interleaved{
            y.data(), chroma.data(), chroma.data() + 1u,
            kYStride, kCStride, 2u};
    assert(aif::camera::fillYuv420(kWidth, kHeight, 7u, false, interleaved));
    assert(y[kWidth] == 0xa5);
    assert(chroma[kWidth] == 0xa5);
    assert(chroma[0] != 0xa5);
    assert(chroma[1] != 0xa5);

    auto minimumStride = interleaved;
    minimumStride.cStride = kWidth - 1u;
    assert(aif::camera::isValidYuv420Layout(kWidth, kHeight, minimumStride));

    auto invalid = interleaved;
    invalid.yStride = kWidth - 1u;
    assert(!aif::camera::isValidYuv420Layout(kWidth, kHeight, invalid));
    invalid = interleaved;
    invalid.cStride = kWidth - 2u;
    assert(!aif::camera::isValidYuv420Layout(kWidth, kHeight, invalid));
    invalid = interleaved;
    invalid.cb = invalid.cr;
    assert(!aif::camera::isValidYuv420Layout(kWidth, kHeight, invalid));
    invalid = interleaved;
    invalid.yStride = std::numeric_limits<size_t>::max();
    assert(!aif::camera::isValidYuv420Layout(kWidth, kHeight, invalid));
    assert(!aif::camera::isValidYuv420Layout(kWidth - 1u, kHeight, interleaved));
}

uint64_t renderRgbaSignature(uint64_t sequence, bool frontFacing) {
    constexpr uint32_t kWidth = 640;
    constexpr uint32_t kHeight = 480;
    constexpr size_t kStride = kWidth * 4u + 32u;
    std::vector<uint8_t> rgba(kStride * kHeight, 0xa5);

    const aif::camera::Rgba8888Layout layout{rgba.data(), kStride};
    aif::camera::fillRgba8888(kWidth, kHeight, sequence, frontFacing, layout);

    assert(rgba[kWidth * 4u] == 0xa5);
    return aif::camera::sampledFrameSignature(kWidth, kHeight, layout);
}

}  // namespace

int main() {
    verifyInterleavedAndInvalidYuvLayouts();
    const uint64_t back1 = renderSignature(1, false);
    const uint64_t back2 = renderSignature(2, false);
    const uint64_t front1 = renderSignature(1, true);

    assert(back1 != back2);
    assert(back1 != front1);

    const uint64_t rgbaBack1 = renderRgbaSignature(1, false);
    const uint64_t rgbaBack2 = renderRgbaSignature(2, false);
    const uint64_t rgbaFront1 = renderRgbaSignature(1, true);
    assert(rgbaBack1 != rgbaBack2);
    assert(rgbaBack1 != rgbaFront1);

    assert(aif::camera::nextMonotonicTimestamp(100, 99) == 100);
    assert(aif::camera::nextMonotonicTimestamp(100, 100) == 101);
    assert(aif::camera::nextMonotonicTimestamp(90, 100) == 101);
    return 0;
}
