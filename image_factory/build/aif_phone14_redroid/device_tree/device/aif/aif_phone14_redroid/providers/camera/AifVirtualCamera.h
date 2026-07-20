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

#pragma once

#include <cstdint>
#include <unordered_map>

#include "AFStateMachine.h"
#include "HwCamera.h"

namespace android::hardware::camera::provider::implementation::hw {

struct AifVirtualCamera final : public HwCamera {
    explicit AifVirtualCamera(bool isBackFacing);
    ~AifVirtualCamera() override;

    std::tuple<PixelFormat, BufferUsage, Dataspace, int32_t>
        overrideStreamParams(PixelFormat, BufferUsage, Dataspace) const override;

    bool configure(const CameraMetadata& sessionParams, size_t nStreams,
                   const Stream* streams, const HalStream* halStreams) override;
    void close() override;

    std::tuple<int64_t, int64_t, CameraMetadata, std::vector<StreamBuffer>,
               std::vector<DelayedStreamBuffer>>
        processCaptureRequest(CameraMetadata, Span<CachedStreamBuffer*>) override;

    Span<const std::pair<int32_t, int32_t>> getTargetFpsRanges() const override;
    Span<const Rect<uint16_t>> getAvailableThumbnailSizes() const override;
    bool isBackFacing() const override;
    Span<const float> getAvailableFocalLength() const override;
    std::tuple<int32_t, int32_t, int32_t> getMaxNumOutputStreams() const override;
    Span<const PixelFormat> getSupportedPixelFormats() const override;
    Span<const Rect<uint16_t>> getSupportedResolutions() const override;
    int64_t getMinFrameDurationNs() const override;
    int32_t getSensorOrientation() const override;
    Rect<uint16_t> getSensorSize() const override;
    std::pair<int64_t, int64_t> getSensorExposureTimeRange() const override;
    int64_t getSensorMaxFrameDuration() const override;
    std::pair<int32_t, int32_t> getDefaultTargetFpsRange(RequestTemplate) const override;
    int64_t getDefaultSensorExpTime() const override;
    int64_t getDefaultSensorFrameDuration() const override;
    float getDefaultFocalLength() const override;

private:
    struct StreamInfo {
        Rect<uint16_t> size;
        PixelFormat pixelFormat;
        uint32_t blobBufferSize;
    };

    void captureFrame(const StreamInfo& streamInfo, uint64_t frameSequence,
                      CachedStreamBuffer* buffer,
                      std::vector<StreamBuffer>* outputBuffers,
                      std::vector<DelayedStreamBuffer>* delayedOutputBuffers) const;
    bool captureFrameRgba(const StreamInfo&, uint64_t, CachedStreamBuffer*) const;
    bool captureFrameYuv(const StreamInfo&, uint64_t, CachedStreamBuffer*) const;
    DelayedStreamBuffer captureFrameJpeg(const StreamInfo&, uint64_t,
                                         CachedStreamBuffer*) const;
    std::vector<uint8_t> makePlanarYuv(const StreamInfo&, uint64_t) const;
    CameraMetadata applyMetadata(const CameraMetadata&);
    CameraMetadata updateCaptureResultMetadata(int64_t timestampNs);

    const bool mIsBackFacing;
    AFStateMachine mAFStateMachine;
    std::unordered_map<int32_t, StreamInfo> mStreamInfoCache;
    CameraMetadata mCaptureResultMetadata;
    uint64_t mFrameSequence = 0;
    int64_t mLastTimestampNs = 0;
    int64_t mFrameDurationNs;
};

}  // namespace android::hardware::camera::provider::implementation::hw
