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

#include <algorithm>

namespace aif::camera {
namespace {

uint8_t lumaAt(uint32_t x, uint32_t y, uint64_t frameSequence,
               bool frontFacing) {
    const uint32_t directionX = frontFacing ? x : (0xffffu - x);
    const uint32_t movingBand = (directionX + frameSequence * 7u) % 224u;
    const uint32_t checker = ((x / 48u) + (y / 48u) + frameSequence / 3u) & 1u;
    return static_cast<uint8_t>(16u + ((movingBand + checker * 32u) % 220u));
}

uint8_t chromaAt(uint32_t x, uint32_t y, uint64_t frameSequence,
                 bool frontFacing, uint32_t salt) {
    const uint32_t facingOffset = frontFacing ? 53u : 11u;
    return static_cast<uint8_t>(32u +
            ((x * 5u + y * 3u + frameSequence * salt + facingOffset) % 192u));
}

uint8_t colorAt(uint32_t x, uint32_t y, uint64_t frameSequence,
                bool frontFacing, uint32_t salt) {
    const uint32_t directionX = frontFacing ? x : (0xffffu - x);
    return static_cast<uint8_t>(
            (directionX * salt + y * (salt + 2u) + frameSequence * 11u) & 0xffu);
}

}  // namespace

void fillYuv420(uint32_t width, uint32_t height, uint64_t frameSequence,
                bool frontFacing, const Yuv420Layout& layout) {
    if (layout.y == nullptr || layout.cb == nullptr || layout.cr == nullptr ||
        layout.chromaStep == 0u) {
        return;
    }

    for (uint32_t y = 0; y < height; ++y) {
        uint8_t* row = layout.y + y * layout.yStride;
        for (uint32_t x = 0; x < width; ++x) {
            row[x] = lumaAt(x, y, frameSequence, frontFacing);
        }
    }

    for (uint32_t y = 0; y < height / 2u; ++y) {
        uint8_t* cbRow = layout.cb + y * layout.cStride;
        uint8_t* crRow = layout.cr + y * layout.cStride;
        for (uint32_t x = 0; x < width / 2u; ++x) {
            cbRow[x * layout.chromaStep] =
                    chromaAt(x, y, frameSequence, frontFacing, 3u);
            crRow[x * layout.chromaStep] =
                    chromaAt(x, y, frameSequence, frontFacing, 5u);
        }
    }
}

void fillRgba8888(uint32_t width, uint32_t height, uint64_t frameSequence,
                  bool frontFacing, const Rgba8888Layout& layout) {
    if (layout.data == nullptr || layout.rowStrideBytes < width * 4u) {
        return;
    }

    for (uint32_t y = 0; y < height; ++y) {
        uint8_t* row = layout.data + y * layout.rowStrideBytes;
        for (uint32_t x = 0; x < width; ++x) {
            uint8_t* pixel = row + x * 4u;
            pixel[0] = colorAt(x, y, frameSequence, frontFacing, 3u);
            pixel[1] = colorAt(x, y, frameSequence, frontFacing, 5u);
            pixel[2] = colorAt(x, y, frameSequence, frontFacing, 7u);
            pixel[3] = 0xffu;
        }
    }
}

int64_t nextMonotonicTimestamp(int64_t observedNowNs, int64_t previousNs) {
    return std::max(observedNowNs, previousNs + 1);
}

uint64_t sampledFrameSignature(uint32_t width, uint32_t height,
                               const Yuv420Layout& layout) {
    constexpr uint64_t kFnvOffset = 1469598103934665603ULL;
    constexpr uint64_t kFnvPrime = 1099511628211ULL;
    uint64_t hash = kFnvOffset;

    const uint32_t yStep = std::max(1u, height / 17u);
    const uint32_t xStep = std::max(1u, width / 19u);
    for (uint32_t y = 0; y < height; y += yStep) {
        for (uint32_t x = 0; x < width; x += xStep) {
            hash ^= layout.y[y * layout.yStride + x];
            hash *= kFnvPrime;
        }
    }

    const uint32_t chromaHeight = height / 2u;
    const uint32_t chromaWidth = width / 2u;
    const uint32_t cYStep = std::max(1u, chromaHeight / 11u);
    const uint32_t cXStep = std::max(1u, chromaWidth / 13u);
    for (uint32_t y = 0; y < chromaHeight; y += cYStep) {
        for (uint32_t x = 0; x < chromaWidth; x += cXStep) {
            hash ^= layout.cb[y * layout.cStride + x * layout.chromaStep];
            hash *= kFnvPrime;
            hash ^= layout.cr[y * layout.cStride + x * layout.chromaStep];
            hash *= kFnvPrime;
        }
    }
    return hash;
}

uint64_t sampledFrameSignature(uint32_t width, uint32_t height,
                               const Rgba8888Layout& layout) {
    constexpr uint64_t kFnvOffset = 1469598103934665603ULL;
    constexpr uint64_t kFnvPrime = 1099511628211ULL;
    uint64_t hash = kFnvOffset;

    const uint32_t yStep = std::max(1u, height / 17u);
    const uint32_t xStep = std::max(1u, width / 19u);
    for (uint32_t y = 0; y < height; y += yStep) {
        for (uint32_t x = 0; x < width; x += xStep) {
            const uint8_t* pixel =
                    layout.data + y * layout.rowStrideBytes + x * 4u;
            for (uint32_t channel = 0; channel < 4u; ++channel) {
                hash ^= pixel[channel];
                hash *= kFnvPrime;
            }
        }
    }
    return hash;
}

}  // namespace aif::camera
