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
#include <limits>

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

bool checkedLastOffset(size_t rows, size_t rowStride, size_t samples,
                       size_t sampleStep, size_t* lastOffset) {
    if (rows == 0u || samples == 0u || sampleStep == 0u) {
        return false;
    }
    constexpr size_t kMax = std::numeric_limits<size_t>::max();
    if (rows - 1u > kMax / rowStride ||
        samples - 1u > kMax / sampleStep) {
        return false;
    }
    const size_t rowOffset = (rows - 1u) * rowStride;
    const size_t sampleOffset = (samples - 1u) * sampleStep;
    if (rowOffset > kMax - sampleOffset) {
        return false;
    }
    *lastOffset = rowOffset + sampleOffset;
    return true;
}

bool pointerCanReach(const uint8_t* base, size_t lastOffset) {
    const uintptr_t address = reinterpret_cast<uintptr_t>(base);
    return address <= std::numeric_limits<uintptr_t>::max() - lastOffset;
}

}  // namespace

bool isValidYuv420Layout(uint32_t width, uint32_t height,
                         const Yuv420Layout& layout) {
    if (width == 0u || height == 0u || (width & 1u) != 0u ||
        (height & 1u) != 0u || layout.y == nullptr || layout.cb == nullptr ||
        layout.cr == nullptr || layout.cb == layout.cr ||
        layout.chromaStep == 0u || layout.yStride < width) {
        return false;
    }

    const size_t chromaWidth = width / 2u;
    const size_t chromaHeight = height / 2u;
    constexpr size_t kMax = std::numeric_limits<size_t>::max();
    if (chromaWidth - 1u > (kMax - 1u) / layout.chromaStep) {
        return false;
    }
    const size_t chromaBytesPerRow =
            (chromaWidth - 1u) * layout.chromaStep + 1u;
    if (layout.cStride < chromaBytesPerRow) {
        return false;
    }

    size_t yLast = 0u;
    size_t cLast = 0u;
    return checkedLastOffset(height, layout.yStride, width, 1u, &yLast) &&
           checkedLastOffset(chromaHeight, layout.cStride, chromaWidth,
                             layout.chromaStep, &cLast) &&
           pointerCanReach(layout.y, yLast) &&
           pointerCanReach(layout.cb, cLast) &&
           pointerCanReach(layout.cr, cLast);
}

bool fillYuv420(uint32_t width, uint32_t height, uint64_t frameSequence,
                bool frontFacing, const Yuv420Layout& layout) {
    if (!isValidYuv420Layout(width, height, layout)) {
        return false;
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
    return true;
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
