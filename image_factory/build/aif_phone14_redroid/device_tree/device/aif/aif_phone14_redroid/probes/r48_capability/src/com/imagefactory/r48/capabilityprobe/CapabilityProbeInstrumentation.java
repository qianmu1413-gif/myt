/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 */

package com.imagefactory.r48.capabilityprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.ImageFormat;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Base64;
import android.util.Size;
import android.view.Surface;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.nio.ByteBuffer;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

public final class CapabilityProbeInstrumentation extends Instrumentation {
    private static final String EVIDENCE_SCHEMA = "aif.r48-capability-evidence/v1";
    private static final int FRAME_COUNT = 3;
    private static final int MAX_WIDTH = 1280;
    private static final int MAX_HEIGHT = 720;
    private static final long CALLBACK_TIMEOUT_SECONDS = 30;

    @Override
    public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        start();
    }

    @Override
    public void onStart() {
        final Bundle result = new Bundle();
        try {
            final JSONObject evidence = captureEvidence(getTargetContext());
            final String encoded = Base64.encodeToString(
                    evidence.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8),
                    Base64.NO_WRAP);
            result.putString("AIF_R48_EVIDENCE_B64", encoded);
            finish(Activity.RESULT_OK, result);
        } catch (Exception error) {
            result.putString("AIF_R48_PROBE_ERROR", error.getClass().getSimpleName()
                    + ": " + String.valueOf(error.getMessage()));
            finish(Activity.RESULT_CANCELED, result);
        }
    }

    private static JSONObject captureEvidence(Context context) throws Exception {
        final CameraManager manager = context.getSystemService(CameraManager.class);
        if (manager == null) {
            throw new IllegalStateException("CameraManager is unavailable");
        }

        final Map<Integer, String> facingToId = new HashMap<>();
        for (String cameraId : manager.getCameraIdList()) {
            final CameraCharacteristics characteristics =
                    manager.getCameraCharacteristics(cameraId);
            final Integer facing = characteristics.get(CameraCharacteristics.LENS_FACING);
            if (facing != null
                    && (facing == CameraCharacteristics.LENS_FACING_BACK
                    || facing == CameraCharacteristics.LENS_FACING_FRONT)
                    && !facingToId.containsKey(facing)) {
                facingToId.put(facing, cameraId);
            }
        }
        if (!facingToId.containsKey(CameraCharacteristics.LENS_FACING_BACK)
                || !facingToId.containsKey(CameraCharacteristics.LENS_FACING_FRONT)) {
            throw new IllegalStateException("FRONT and BACK camera IDs are required");
        }

        final JSONArray cameras = new JSONArray();
        cameras.put(captureCamera(
                manager,
                facingToId.get(CameraCharacteristics.LENS_FACING_BACK),
                "BACK"));
        cameras.put(captureCamera(
                manager,
                facingToId.get(CameraCharacteristics.LENS_FACING_FRONT),
                "FRONT"));

        final JSONObject g10 = new JSONObject();
        g10.put("capture_method", "instrumentation_camera2_imagereader");
        g10.put("cameras", cameras);
        final JSONObject root = new JSONObject();
        root.put("schema_version", EVIDENCE_SCHEMA);
        root.put("g10", g10);
        return root;
    }

    private static JSONObject captureCamera(
            CameraManager manager, String cameraId, String facing) throws Exception {
        final CameraCharacteristics characteristics =
                manager.getCameraCharacteristics(cameraId);
        final StreamConfigurationMap configuration = characteristics.get(
                CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        if (configuration == null) {
            throw new IllegalStateException("Camera " + cameraId + " has no stream map");
        }
        final Size size = chooseCommonSize(
                configuration.getOutputSizes(ImageFormat.YUV_420_888),
                configuration.getOutputSizes(ImageFormat.JPEG));

        final HandlerThread callbackThread = new HandlerThread(
                "AifR48Camera-" + cameraId);
        callbackThread.start();
        final Handler handler = new Handler(callbackThread.getLooper());
        final ImageReader yuvReader = ImageReader.newInstance(
                size.getWidth(), size.getHeight(), ImageFormat.YUV_420_888,
                FRAME_COUNT + 1);
        final ImageReader jpegReader = ImageReader.newInstance(
                size.getWidth(), size.getHeight(), ImageFormat.JPEG,
                FRAME_COUNT + 1);
        CameraDevice device = null;
        CameraCaptureSession session = null;
        try {
            final List<JSONObject> yuvFrames =
                    Collections.synchronizedList(new ArrayList<>());
            final List<JSONObject> jpegFrames =
                    Collections.synchronizedList(new ArrayList<>());
            final CountDownLatch frameLatch = new CountDownLatch(FRAME_COUNT * 2);
            final AtomicReference<Throwable> callbackError = new AtomicReference<>();
            yuvReader.setOnImageAvailableListener(
                    reader -> consumeImage(
                            reader, "YUV_420_888", yuvFrames, frameLatch, callbackError),
                    handler);
            jpegReader.setOnImageAvailableListener(
                    reader -> consumeImage(
                            reader, "JPEG", jpegFrames, frameLatch, callbackError),
                    handler);

            device = openCamera(manager, cameraId, handler);
            session = createSession(
                    device,
                    Arrays.asList(yuvReader.getSurface(), jpegReader.getSurface()),
                    handler);
            for (int index = 0; index < FRAME_COUNT; ++index) {
                final CaptureRequest.Builder request =
                        device.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
                request.addTarget(yuvReader.getSurface());
                request.addTarget(jpegReader.getSurface());
                request.set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO);
                session.capture(request.build(), new CameraCaptureSession.CaptureCallback() {}, handler);
            }
            if (!frameLatch.await(CALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
                throw new IllegalStateException("Timed out waiting for Camera2 ImageReader frames");
            }
            if (callbackError.get() != null) {
                throw new IllegalStateException("ImageReader callback failed", callbackError.get());
            }
            if (yuvFrames.size() != FRAME_COUNT || jpegFrames.size() != FRAME_COUNT) {
                throw new IllegalStateException("Camera2 returned an incomplete frame set");
            }

            final JSONArray streams = new JSONArray();
            streams.put(streamEvidence("YUV_420_888", true, yuvFrames));
            streams.put(streamEvidence("JPEG", true, jpegFrames));
            final JSONObject camera = new JSONObject();
            camera.put("camera_id", cameraId);
            camera.put("facing", facing);
            camera.put("streams", streams);
            return camera;
        } finally {
            if (session != null) {
                session.close();
            }
            if (device != null) {
                device.close();
            }
            yuvReader.close();
            jpegReader.close();
            callbackThread.quitSafely();
            callbackThread.join(TimeUnit.SECONDS.toMillis(5));
        }
    }

    private static CameraDevice openCamera(
            CameraManager manager, String cameraId, Handler handler) throws Exception {
        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicReference<CameraDevice> opened = new AtomicReference<>();
        final AtomicReference<String> error = new AtomicReference<>();
        manager.openCamera(cameraId, new CameraDevice.StateCallback() {
            @Override
            public void onOpened(CameraDevice camera) {
                opened.set(camera);
                latch.countDown();
            }

            @Override
            public void onDisconnected(CameraDevice camera) {
                camera.close();
                error.set("camera disconnected");
                latch.countDown();
            }

            @Override
            public void onError(CameraDevice camera, int code) {
                camera.close();
                error.set("camera open error " + code);
                latch.countDown();
            }
        }, handler);
        if (!latch.await(CALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                || opened.get() == null) {
            throw new IllegalStateException(
                    "Could not open camera " + cameraId + ": " + error.get());
        }
        return opened.get();
    }

    private static CameraCaptureSession createSession(
            CameraDevice device, List<Surface> outputs, Handler handler) throws Exception {
        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicReference<CameraCaptureSession> configured = new AtomicReference<>();
        final AtomicReference<String> error = new AtomicReference<>();
        device.createCaptureSession(outputs, new CameraCaptureSession.StateCallback() {
            @Override
            public void onConfigured(CameraCaptureSession session) {
                configured.set(session);
                latch.countDown();
            }

            @Override
            public void onConfigureFailed(CameraCaptureSession session) {
                error.set("capture session configuration failed");
                latch.countDown();
            }
        }, handler);
        if (!latch.await(CALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                || configured.get() == null) {
            throw new IllegalStateException(error.get());
        }
        return configured.get();
    }

    private static void consumeImage(
            ImageReader reader,
            String format,
            List<JSONObject> destination,
            CountDownLatch latch,
            AtomicReference<Throwable> error) {
        Image image = null;
        try {
            image = reader.acquireNextImage();
            if (image == null) {
                return;
            }
            synchronized (destination) {
                if (destination.size() >= FRAME_COUNT) {
                    return;
                }
                destination.add(frameEvidence(image, format));
                latch.countDown();
            }
        } catch (Throwable failure) {
            error.compareAndSet(null, failure);
        } finally {
            if (image != null) {
                image.close();
            }
        }
    }

    private static JSONObject frameEvidence(Image image, String format)
            throws JSONException, NoSuchAlgorithmException {
        final MessageDigest digest = MessageDigest.getInstance("SHA-256");
        final JSONArray planes = new JSONArray();
        int byteCount = 0;
        byte[] jpegBytes = null;
        final Image.Plane[] imagePlanes = image.getPlanes();
        for (int index = 0; index < imagePlanes.length; ++index) {
            final Image.Plane plane = imagePlanes[index];
            final ByteBuffer buffer = plane.getBuffer().duplicate();
            final byte[] bytes = new byte[buffer.remaining()];
            buffer.get(bytes);
            digest.update(bytes);
            byteCount += bytes.length;
            if ("JPEG".equals(format)) {
                jpegBytes = bytes;
            } else {
                final JSONObject layout = new JSONObject();
                layout.put("name", index == 0 ? "Y" : (index == 1 ? "Cb" : "Cr"));
                layout.put("row_stride", plane.getRowStride());
                layout.put("pixel_stride", plane.getPixelStride());
                layout.put("byte_count", bytes.length);
                planes.put(layout);
            }
        }

        final JSONObject frame = new JSONObject();
        frame.put("format", format);
        frame.put("width", image.getWidth());
        frame.put("height", image.getHeight());
        frame.put("timestamp_ns", image.getTimestamp());
        frame.put("byte_count", byteCount);
        frame.put("sha256", hex(digest.digest()));
        frame.put("bytes_hashed_in_process", true);
        if ("YUV_420_888".equals(format)) {
            if (imagePlanes.length != 3) {
                throw new IllegalStateException("YUV_420_888 did not expose three planes");
            }
            frame.put("planes", planes);
        } else {
            final Bitmap decoded = jpegBytes == null
                    ? null : BitmapFactory.decodeByteArray(jpegBytes, 0, jpegBytes.length);
            final boolean decodedSizeMatches = decoded != null
                    && decoded.getWidth() == image.getWidth()
                    && decoded.getHeight() == image.getHeight();
            frame.put("decoder_succeeded", decodedSizeMatches);
            if (decoded != null) {
                decoded.recycle();
            }
        }
        return frame;
    }

    private static JSONObject streamEvidence(
            String format, boolean allocationSucceeded, List<JSONObject> frames)
            throws JSONException {
        final JSONObject stream = new JSONObject();
        stream.put("format", format);
        stream.put("allocation_succeeded", allocationSucceeded);
        final JSONArray values = new JSONArray();
        synchronized (frames) {
            for (JSONObject frame : frames) {
                values.put(frame);
            }
        }
        stream.put("frames", values);
        return stream;
    }

    private static Size chooseCommonSize(Size[] yuvSizes, Size[] jpegSizes) {
        if (yuvSizes == null || jpegSizes == null) {
            throw new IllegalStateException("YUV_420_888 or JPEG output is not advertised");
        }
        final Set<Size> jpeg = new HashSet<>(Arrays.asList(jpegSizes));
        final List<Size> common = new ArrayList<>();
        for (Size size : yuvSizes) {
            if (jpeg.contains(size)
                    && size.getWidth() <= MAX_WIDTH
                    && size.getHeight() <= MAX_HEIGHT
                    && (size.getWidth() & 1) == 0
                    && (size.getHeight() & 1) == 0) {
                common.add(size);
            }
        }
        if (common.isEmpty()) {
            throw new IllegalStateException("No bounded common YUV/JPEG size exists");
        }
        common.sort(Comparator.comparingLong(
                value -> (long) value.getWidth() * value.getHeight()));
        for (Size size : common) {
            if (size.getWidth() == 640 && size.getHeight() == 480) {
                return size;
            }
        }
        return common.get(0);
    }

    private static String hex(byte[] value) {
        final StringBuilder output = new StringBuilder(value.length * 2);
        for (byte item : value) {
            output.append(String.format(java.util.Locale.ROOT, "%02x", item & 0xff));
        }
        return output.toString();
    }
}
