# Android 16 / RK3588 Findings

Date: 2026-06-09
Host: `192.168.2.156`
Test slot: 1

## What Worked

- Imported a true `linux/arm64` base for `redroid/redroid:16.0.0_64only-latest`.
- Built a Moyunteng-visible Q16 image:
  - `local/myt-redroid:selfbuilt-a16-arm64-20260609181705-q16agent-initargs`
  - labels: `m=Q16`, `v=3`
  - architecture: `arm64`
- Created cloud phone in slot 1 with Android 16 model:
  - `modelId=265`
  - `modelName=25019PNF3C_16`
- Verified the official Q16 image on the same host can boot Android 16:
  - slot 2 ADB returned Android `16`
  - `service check SurfaceFlinger` returned found
  - snapshot endpoint returned an image

## What Failed

Generic redroid Android 16 did not become a usable Android runtime on `192.168.2.156`.

Evidence:

- The agent-wrapped A16 image repeatedly restarted and stayed around early init.
- Process list showed only early processes such as:
  - `/init.redroid second_stage ...`
  - `/init.redroid subcontext ...`
  - `/system/bin/apexd --bootstrap`
- ADB on slot 1 port `30000` refused connection.
- `SurfaceFlinger` never became checkable from ADB because ADB never came up.
- A minimal A16 image that did not replace `/init` and did not add the agent also failed to bring up ADB.

## Conclusion

The current failure is not primarily a model-selection problem. The Android 16 model was tested with `25019PNF3C_16`, and the official Q16 image works on the same device.

The likely blocker is that generic redroid A16 lacks the Moyunteng/RK3588-specific runtime and graphics adaptation needed by this host. The next practical route is an RK3588-specialized base image, such as `cnflysky/redroid-rk3588`, or a self-built image that carries equivalent RK3588/Mali/display stack support.

## Next Route

1. Obtain a reachable RK3588-specialized base image.
2. Import it to `192.168.2.156`.
3. Add Moyunteng labels matching its Android version, for example `Q13` for Android 13.
4. Create in slot 1 with a matching Android model.
5. Verify in this order:
   - ADB connects
   - `getprop ro.build.version.release`
   - `service check SurfaceFlinger`
   - `screencap`
   - Moyunteng snapshot/stream
6. Only after the Android runtime and display stack pass should the agent/proxy/XHS layers be added.
