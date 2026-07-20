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

#define FAILURE_DEBUG_PREFIX "AifVirtualCamera"

#include "AifVirtualCamera.h"

#include <algorithm>
#include <cinttypes>
#include <limits>
#include <optional>
#include <utility>

#include <log/log.h>
#include <hardware/camera3.h>
#include <system/camera_metadata.h>
#include <ui/GraphicBufferMapper.h>
#include <utils/Timers.h>

#include "AifFramePattern.h"
#include "debug.h"
#include "metadata_utils.h"
#include "yuv.h"

namespace android::hardware::camera::provider::implementation::hw {
namespace {

constexpr int kMinFps = 15;
constexpr int kMaxFps = 30;
constexpr int64_t kOneSecondNs = 1000000000LL;
constexpr int64_t kMinFrameDurationNs = kOneSecondNs / kMaxFps;
constexpr int64_t kMaxFrameDurationNs = kOneSecondNs / kMinFps;
constexpr int64_t kDefaultFrameDurationNs = kMinFrameDurationNs;
constexpr int64_t kDefaultSensorExposureTimeNs = kOneSecondNs / 100;
constexpr int64_t kMinSensorExposureTimeNs = kDefaultSensorExposureTimeNs / 100;
constexpr int64_t kMaxSensorExposureTimeNs = kDefaultSensorExposureTimeNs * 10;

constexpr BufferUsage usageOr(BufferUsage a, BufferUsage b) {
    return static_cast<BufferUsage>(static_cast<uint64_t>(a) |
                                    static_cast<uint64_t>(b));
}

bool compressPlanarYuvIntoJpeg(const Rect<uint16_t> imageSize,
                               const uint8_t* data,
                               const CameraMetadata& metadata,
                               const native_handle_t* jpegBuffer,
                               size_t jpegBufferSize) {
    const android_ycbcr image = yuv::NV21init(
            imageSize.width, imageSize.height, const_cast<uint8_t*>(data));
    return HwCamera::compressJpeg(imageSize, image, metadata, jpegBuffer,
                                  jpegBufferSize);
}

}  // namespace

AifVirtualCamera::AifVirtualCamera(bool isBackFacing)
    : mIsBackFacing(isBackFacing),
      mAFStateMachine(200, 1, 2),
      mFrameDurationNs(kDefaultFrameDurationNs) {}

AifVirtualCamera::~AifVirtualCamera() {
    close();
}

std::tuple<PixelFormat, BufferUsage, Dataspace, int32_t>
AifVirtualCamera::overrideStreamParams(PixelFormat format, BufferUsage usage,
                                       Dataspace dataspace) const {
    const BufferUsage rgbaUsage = usageOr(
            usage, usageOr(BufferUsage::CAMERA_OUTPUT, BufferUsage::CPU_WRITE_OFTEN));
    const BufferUsage blobUsage = usageOr(
            usage, usageOr(BufferUsage::CAMERA_OUTPUT, BufferUsage::CPU_WRITE_OFTEN));
    const BufferUsage yuvUsage = usageOr(
            usage, usageOr(BufferUsage::CAMERA_OUTPUT, BufferUsage::CPU_WRITE_OFTEN));

    switch (format) {
        case PixelFormat::IMPLEMENTATION_DEFINED:
            return {PixelFormat::RGBA_8888, rgbaUsage, dataspace, 8};
        case PixelFormat::YCBCR_420_888:
            return {PixelFormat::YCBCR_420_888, yuvUsage, dataspace, 8};
        case PixelFormat::BLOB:
            if (dataspace != Dataspace::JFIF) {
                return {format, usage, dataspace, kErrorBadDataspace};
            }
            return {PixelFormat::BLOB, blobUsage, Dataspace::JFIF, 4};
        default:
            return {format, usage, dataspace, kErrorBadFormat};
    }
}

bool AifVirtualCamera::configure(const CameraMetadata& sessionParams,
                                 size_t nStreams, const Stream* streams,
                                 const HalStream* halStreams) {
    mStreamInfoCache.clear();
    if (!sessionParams.metadata.empty()) {
        applyMetadata(sessionParams);
    }

    for (; nStreams > 0; --nStreams, ++streams, ++halStreams) {
        if (halStreams->id != streams->id || streams->width <= 0 ||
            streams->height <= 0 || (streams->width & 1) != 0 ||
            (streams->height & 1) != 0 ||
            streams->width > std::numeric_limits<uint16_t>::max() ||
            streams->height > std::numeric_limits<uint16_t>::max() ||
            (halStreams->overrideFormat == PixelFormat::BLOB &&
             streams->bufferSize <=
                     static_cast<int32_t>(sizeof(struct camera3_jpeg_blob)))) {
            mStreamInfoCache.clear();
            return FAILURE(false);
        }

        StreamInfo info;
        info.size = {static_cast<uint16_t>(streams->width),
                     static_cast<uint16_t>(streams->height)};
        info.pixelFormat = halStreams->overrideFormat;
        info.blobBufferSize = streams->bufferSize;
        mStreamInfoCache.emplace(streams->id, info);
    }
    return !mStreamInfoCache.empty();
}

void AifVirtualCamera::close() {
    mStreamInfoCache.clear();
}

std::tuple<int64_t, int64_t, CameraMetadata, std::vector<StreamBuffer>,
           std::vector<DelayedStreamBuffer>>
AifVirtualCamera::processCaptureRequest(CameraMetadata metadataUpdate,
                                        Span<CachedStreamBuffer*> buffers) {
    if (!metadataUpdate.metadata.empty()) {
        applyMetadata(metadataUpdate);
    }

    if (mCaptureResultMetadata.metadata.empty()) {
        std::vector<StreamBuffer> failed;
        failed.reserve(buffers.size());
        for (CachedStreamBuffer* buffer : buffers) {
            LOG_ALWAYS_FATAL_IF(buffer == nullptr);
            failed.push_back(buffer->finish(false));
        }
        return {FAILURE(-1), 0, CameraMetadata{}, std::move(failed),
                std::vector<DelayedStreamBuffer>{}};
    }

    const int64_t timestampNs = aif::camera::nextMonotonicTimestamp(
            systemTime(SYSTEM_TIME_BOOTTIME), mLastTimestampNs);
    mLastTimestampNs = timestampNs;
    CameraMetadata resultMetadata = updateCaptureResultMetadata(timestampNs);
    const uint64_t frameSequence = ++mFrameSequence;

    std::vector<StreamBuffer> outputBuffers;
    std::vector<DelayedStreamBuffer> delayedOutputBuffers;
    outputBuffers.reserve(buffers.size());

    for (CachedStreamBuffer* buffer : buffers) {
        LOG_ALWAYS_FATAL_IF(buffer == nullptr);
        const StreamInfo* info = buffer->getStreamInfo<StreamInfo>();
        if (info == nullptr) {
            const auto it = mStreamInfoCache.find(buffer->getStreamId());
            if (it != mStreamInfoCache.end()) {
                info = &it->second;
                buffer->setStreamInfo(*info);
            }
        }

        if (info == nullptr) {
            outputBuffers.push_back(buffer->finish(false));
            continue;
        }
        captureFrame(*info, frameSequence, buffer, &outputBuffers,
                     &delayedOutputBuffers);
    }

    return {mFrameDurationNs, kDefaultSensorExposureTimeNs,
            std::move(resultMetadata), std::move(outputBuffers),
            std::move(delayedOutputBuffers)};
}

void AifVirtualCamera::captureFrame(
        const StreamInfo& info, uint64_t frameSequence,
        CachedStreamBuffer* buffer, std::vector<StreamBuffer>* outputBuffers,
        std::vector<DelayedStreamBuffer>* delayedOutputBuffers) const {
    switch (info.pixelFormat) {
        case PixelFormat::RGBA_8888:
            outputBuffers->push_back(
                    buffer->finish(captureFrameRgba(info, frameSequence, buffer)));
            break;
        case PixelFormat::YCBCR_420_888:
            outputBuffers->push_back(
                    buffer->finish(captureFrameYuv(info, frameSequence, buffer)));
            break;
        case PixelFormat::BLOB:
            delayedOutputBuffers->push_back(
                    captureFrameJpeg(info, frameSequence, buffer));
            break;
        default:
            ALOGE("unsupported configured format 0x%" PRIx32,
                  static_cast<uint32_t>(info.pixelFormat));
            outputBuffers->push_back(buffer->finish(false));
            break;
    }
}

bool AifVirtualCamera::captureFrameRgba(const StreamInfo& info,
                                        uint64_t frameSequence,
                                        CachedStreamBuffer* buffer) const {
    const unsigned timeoutMs = static_cast<unsigned>(
            std::max<int64_t>(1, mFrameDurationNs / 1000000LL));
    if (!buffer->waitAcquireFence(timeoutMs)) {
        return FAILURE(false);
    }

    GraphicBufferMapper& mapper = GraphicBufferMapper::get();
    void* data = nullptr;
    if (mapper.lock(buffer->getBuffer(),
                    static_cast<uint32_t>(BufferUsage::CPU_WRITE_OFTEN),
                    {info.size.width, info.size.height}, &data) != NO_ERROR) {
        return FAILURE(false);
    }

    const aif::camera::Rgba8888Layout layout{
            static_cast<uint8_t*>(data), info.size.width * 4u};
    aif::camera::fillRgba8888(info.size.width, info.size.height, frameSequence,
                              !mIsBackFacing, layout);
    const status_t unlockStatus = mapper.unlock(buffer->getBuffer());
    if (unlockStatus != NO_ERROR) {
        return FAILURE(false);
    }
    return true;
}

bool AifVirtualCamera::captureFrameYuv(const StreamInfo& info,
                                       uint64_t frameSequence,
                                       CachedStreamBuffer* buffer) const {
    const unsigned timeoutMs = static_cast<unsigned>(
            std::max<int64_t>(1, mFrameDurationNs / 1000000LL));
    if (!buffer->waitAcquireFence(timeoutMs)) {
        return FAILURE(false);
    }

    GraphicBufferMapper& mapper = GraphicBufferMapper::get();
    android_ycbcr image{};
    if (mapper.lockYCbCr(buffer->getBuffer(),
                        static_cast<uint32_t>(BufferUsage::CPU_WRITE_OFTEN),
                        {info.size.width, info.size.height}, &image) != NO_ERROR) {
        return FAILURE(false);
    }

    const aif::camera::Yuv420Layout layout{
            static_cast<uint8_t*>(image.y),
            static_cast<uint8_t*>(image.cb),
            static_cast<uint8_t*>(image.cr),
            image.ystride,
            image.cstride,
            image.chroma_step,
    };
    const bool rendered = aif::camera::fillYuv420(
            info.size.width, info.size.height, frameSequence,
            !mIsBackFacing, layout);
    const status_t unlockStatus = mapper.unlock(buffer->getBuffer());
    return rendered && unlockStatus == NO_ERROR;
}

DelayedStreamBuffer AifVirtualCamera::captureFrameJpeg(
        const StreamInfo& info, uint64_t frameSequence,
        CachedStreamBuffer* buffer) const {
    std::vector<uint8_t> image = makePlanarYuv(info, frameSequence);
    const Rect<uint16_t> imageSize = info.size;
    const uint32_t jpegBufferSize = info.blobBufferSize;
    const int64_t frameDurationNs = mFrameDurationNs;
    CameraMetadata metadata = mCaptureResultMetadata;

    return [buffer, image = std::move(image), imageSize, jpegBufferSize,
            frameDurationNs, metadata = std::move(metadata)](bool run) mutable {
        const unsigned timeoutMs = static_cast<unsigned>(
                std::max<int64_t>(1, frameDurationNs / 1000000LL));
        if (!run || image.empty() || !buffer->waitAcquireFence(timeoutMs)) {
            return buffer->finish(false);
        }
        return buffer->finish(compressPlanarYuvIntoJpeg(
                imageSize, image.data(), metadata, buffer->getBuffer(),
                jpegBufferSize));
    };
}

std::vector<uint8_t> AifVirtualCamera::makePlanarYuv(
        const StreamInfo& info, uint64_t frameSequence) const {
    std::vector<uint8_t> data(yuv::NV21size(info.size.width, info.size.height));
    android_ycbcr image = yuv::NV21init(info.size.width, info.size.height,
                                        data.data());
    const aif::camera::Yuv420Layout layout{
            static_cast<uint8_t*>(image.y),
            static_cast<uint8_t*>(image.cb),
            static_cast<uint8_t*>(image.cr),
            image.ystride,
            image.cstride,
            image.chroma_step,
    };
    if (!aif::camera::fillYuv420(info.size.width, info.size.height, frameSequence,
                                 !mIsBackFacing, layout)) {
        return {};
    }
    return data;
}

CameraMetadata AifVirtualCamera::applyMetadata(const CameraMetadata& metadata) {
    const camera_metadata_t* raw = reinterpret_cast<const camera_metadata_t*>(
            metadata.metadata.data());
    mFrameDurationNs = getFrameDuration(raw, kDefaultFrameDurationNs,
                                        kMinFrameDurationNs,
                                        kMaxFrameDurationNs);

    camera_metadata_ro_entry_t entry;
    const auto afMode = find_camera_metadata_ro_entry(
                                raw, ANDROID_CONTROL_AF_MODE, &entry)
            ? ANDROID_CONTROL_AF_MODE_OFF
            : static_cast<camera_metadata_enum_android_control_af_mode_t>(
                      entry.data.i32[0]);
    const auto afTrigger = find_camera_metadata_ro_entry(
                                   raw, ANDROID_CONTROL_AF_TRIGGER, &entry)
            ? ANDROID_CONTROL_AF_TRIGGER_IDLE
            : static_cast<camera_metadata_enum_android_control_af_trigger_t>(
                      entry.data.i32[0]);
    const auto af = mAFStateMachine(afMode, afTrigger);

    CameraMetadataMap values = parseCameraMetadataMap(metadata);
    values[ANDROID_CONTROL_AE_STATE] =
            uint8_t(ANDROID_CONTROL_AE_STATE_CONVERGED);
    values[ANDROID_CONTROL_AF_STATE] = uint8_t(af.first);
    values[ANDROID_CONTROL_AWB_STATE] =
            uint8_t(ANDROID_CONTROL_AWB_STATE_CONVERGED);
    values[ANDROID_FLASH_STATE] = uint8_t(ANDROID_FLASH_STATE_UNAVAILABLE);
    values[ANDROID_LENS_APERTURE] = getDefaultAperture();
    values[ANDROID_LENS_FOCUS_DISTANCE] = af.second;
    values[ANDROID_LENS_STATE] = uint8_t(ANDROID_LENS_STATE_STATIONARY);
    values[ANDROID_REQUEST_PIPELINE_DEPTH] = uint8_t(4);
    values[ANDROID_SENSOR_FRAME_DURATION] = mFrameDurationNs;
    values[ANDROID_SENSOR_EXPOSURE_TIME] = kDefaultSensorExposureTimeNs;
    values[ANDROID_SENSOR_SENSITIVITY] = getDefaultSensorSensitivity();
    values[ANDROID_SENSOR_TIMESTAMP] = int64_t(0);
    values[ANDROID_SENSOR_ROLLING_SHUTTER_SKEW] =
            kMinSensorExposureTimeNs;
    values[ANDROID_STATISTICS_SCENE_FLICKER] =
            uint8_t(ANDROID_STATISTICS_SCENE_FLICKER_NONE);

    std::optional<CameraMetadata> serialized =
            serializeCameraMetadataMap(values);
    if (serialized.has_value()) {
        mCaptureResultMetadata = std::move(serialized.value());
    }

    camera_metadata_t* mutableRaw = reinterpret_cast<camera_metadata_t*>(
            mCaptureResultMetadata.metadata.data());
    const auto idle = ANDROID_CONTROL_AF_TRIGGER_IDLE;
    if (find_camera_metadata_ro_entry(mutableRaw, ANDROID_CONTROL_AF_TRIGGER,
                                      &entry) == 0 &&
        entry.data.i32[0] != idle) {
        update_camera_metadata_entry(mutableRaw, entry.index, &idle, 1, nullptr);
    }
    return mCaptureResultMetadata;
}

CameraMetadata AifVirtualCamera::updateCaptureResultMetadata(
        int64_t timestampNs) {
    camera_metadata_t* raw = reinterpret_cast<camera_metadata_t*>(
            mCaptureResultMetadata.metadata.data());
    const auto af = mAFStateMachine();
    camera_metadata_ro_entry_t entry;

    if (find_camera_metadata_ro_entry(raw, ANDROID_CONTROL_AF_STATE, &entry) == 0) {
        update_camera_metadata_entry(raw, entry.index, &af.first, 1, nullptr);
    }
    if (find_camera_metadata_ro_entry(raw, ANDROID_LENS_FOCUS_DISTANCE,
                                      &entry) == 0) {
        update_camera_metadata_entry(raw, entry.index, &af.second, 1, nullptr);
    }
    if (find_camera_metadata_ro_entry(raw, ANDROID_SENSOR_TIMESTAMP, &entry) == 0) {
        update_camera_metadata_entry(raw, entry.index, &timestampNs, 1, nullptr);
    }
    return metadataCompact(mCaptureResultMetadata);
}

Span<const std::pair<int32_t, int32_t>>
AifVirtualCamera::getTargetFpsRanges() const {
    static const std::pair<int32_t, int32_t> ranges[] = {
            {kMinFps, kMinFps}, {kMinFps, kMaxFps}, {kMaxFps, kMaxFps}};
    return ranges;
}

Span<const Rect<uint16_t>> AifVirtualCamera::getAvailableThumbnailSizes() const {
    static const Rect<uint16_t> sizes[] = {
            {0, 0}, {160, 120}, {320, 180}, {320, 240}};
    return sizes;
}

bool AifVirtualCamera::isBackFacing() const {
    return mIsBackFacing;
}

Span<const float> AifVirtualCamera::getAvailableFocalLength() const {
    static const float back[] = {4.2f};
    static const float front[] = {2.8f};
    return mIsBackFacing ? Span<const float>(back) : Span<const float>(front);
}

std::tuple<int32_t, int32_t, int32_t>
AifVirtualCamera::getMaxNumOutputStreams() const {
    return {0, 2, 1};
}

Span<const PixelFormat> AifVirtualCamera::getSupportedPixelFormats() const {
    static const PixelFormat formats[] = {PixelFormat::IMPLEMENTATION_DEFINED,
                                          PixelFormat::YCBCR_420_888,
                                          PixelFormat::BLOB};
    return formats;
}

Span<const Rect<uint16_t>> AifVirtualCamera::getSupportedResolutions() const {
    static const Rect<uint16_t> resolutions[] = {
            {320, 240}, {640, 480}, {1280, 720}};
    return resolutions;
}

int64_t AifVirtualCamera::getMinFrameDurationNs() const {
    return kMinFrameDurationNs;
}

int32_t AifVirtualCamera::getSensorOrientation() const {
    return mIsBackFacing ? 90 : 270;
}

Rect<uint16_t> AifVirtualCamera::getSensorSize() const {
    return {1920, 1080};
}

std::pair<int64_t, int64_t>
AifVirtualCamera::getSensorExposureTimeRange() const {
    return {kMinSensorExposureTimeNs, kMaxSensorExposureTimeNs};
}

int64_t AifVirtualCamera::getSensorMaxFrameDuration() const {
    return kMaxFrameDurationNs;
}

std::pair<int32_t, int32_t> AifVirtualCamera::getDefaultTargetFpsRange(
        RequestTemplate requestTemplate) const {
    switch (requestTemplate) {
        case RequestTemplate::PREVIEW:
        case RequestTemplate::VIDEO_RECORD:
        case RequestTemplate::VIDEO_SNAPSHOT:
            return {kMaxFps, kMaxFps};
        default:
            return {kMinFps, kMaxFps};
    }
}

int64_t AifVirtualCamera::getDefaultSensorExpTime() const {
    return kDefaultSensorExposureTimeNs;
}

int64_t AifVirtualCamera::getDefaultSensorFrameDuration() const {
    return kDefaultFrameDurationNs;
}

float AifVirtualCamera::getDefaultFocalLength() const {
    return mIsBackFacing ? 4.2f : 2.8f;
}

}  // namespace android::hardware::camera::provider::implementation::hw
