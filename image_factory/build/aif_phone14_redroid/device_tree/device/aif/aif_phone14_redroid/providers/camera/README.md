# AIF Android 14 virtual camera provider

This directory contains a ReDroid provider-validation implementation for G10.
It reuses the Android 14 r45 Goldfish AIDL camera provider plumbing and replaces
the Goldfish qemu-pipe/EGL scene with a CPU-generated moving virtual scene.

Runtime contract:

- AIDL provider instance: `internal/0`
- logical camera `0`: BACK, sensor orientation 90
- logical camera `1`: FRONT, sensor orientation 270
- output: `RGBA_8888` opaque preview, explicit `YCBCR_420_888`, and JPEG still
  capture
- Camera2 hardware level: `LIMITED`; PRIVATE, YUV and JPEG are all backed by
  capture paths and are emitted in matching stream/duration metadata
- provider-MVP output ceiling: 1280x720; the 1920x1080 active array metadata
  does not claim physical-sensor equivalence
- frame rates: 15 and 30 FPS
- timestamps: the provider uses `SYSTEM_TIME_BOOTTIME` and the session uses
  `CLOCK_BOOTTIME` for pacing, shutter and result metadata; Camera2 declares
  the shared elapsed-realtime domain as `REALTIME`
- backend: deterministic moving virtual scene; it is not host-camera or
  hardware-ISP evidence

The provider has no `/dev/video*`, qemu pipe, vsock or host camera dependency.
It must not be described as hardware-backed. G10 can pass only after runtime
evidence proves provider bind, both IDs, changing preview/JPEG frames, timestamp
monotonicity and camera-service restart recovery.

Explicit `YCBCR_420_888` uses `GraphicBufferMapper::lockYCbCr`, validates the
returned Y/Cb/Cr pointers, row strides, chroma step and offset arithmetic, then
writes the moving scene directly into the allocator-provided layout. This is a
Confirmed source contract only. Android component compilation and the pinned
ReDroid gralloc allocation/lock/frame path remain `NotRun / Unknown` until the
candidate is built and exercised on-device.

Product integration intentionally remains outside this directory. The product
must include both `android.hardware.camera.provider.aif` and
`aif-camera-feature-permission`, and its enforcing SELinux policy must permit
the service. Do not advertise the camera feature before the provider is bound.
