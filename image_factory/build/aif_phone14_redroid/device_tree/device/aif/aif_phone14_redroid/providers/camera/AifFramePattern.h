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

#include <cstddef>
#include <cstdint>

namespace aif::camera {

struct Yuv420Layout {
    uint8_t* y;
    uint8_t* cb;
    uint8_t* cr;
    size_t yStride;
    size_t cStride;
    size_t chromaStep;
};

struct Rgba8888Layout {
    uint8_t* data;
    size_t rowStrideBytes;
};

// Produces a deterministic moving scene. All planes change with frameSequence,
// while every output stream in one capture request uses the same sequence.
// Validates every row/sample offset before a gralloc-backed layout is written.
// The gralloc lock remains the authority for the allocation itself; this check
// prevents an invalid stride or pointer arithmetic overflow from escaping it.
bool isValidYuv420Layout(uint32_t width, uint32_t height,
                         const Yuv420Layout& layout);

bool fillYuv420(uint32_t width, uint32_t height, uint64_t frameSequence,
                bool frontFacing, const Yuv420Layout& layout);

void fillRgba8888(uint32_t width, uint32_t height, uint64_t frameSequence,
                  bool frontFacing, const Rgba8888Layout& layout);

int64_t nextMonotonicTimestamp(int64_t observedNowNs, int64_t previousNs);

uint64_t sampledFrameSignature(uint32_t width, uint32_t height,
                               const Yuv420Layout& layout);

uint64_t sampledFrameSignature(uint32_t width, uint32_t height,
                               const Rgba8888Layout& layout);

}  // namespace aif::camera
