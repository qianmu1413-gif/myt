# Android 16 Real-Phone Image Plan

Date: 2026-06-10
Host tested: `192.168.2.125`

## Current Result

The correct order is confirmed:

1. Run Android directly on the ARM/RK3588 Docker host.
2. Stabilize Android boot, ADB, display, input, data, and network.
3. Add the Moyunteng agent and compatibility layer.
4. Only then create a Moyunteng slot cloud phone and upload/push the image.

Local Mac testing is only useful for packaging, static checks, and building small binaries. It cannot prove Android runtime stability because it lacks the RK3588/Mali/binder/dma_heap host devices.

## A13 Baseline

`cnflysky/redroid-rk3588:lineage-20-linuxarm64` directly boots on `192.168.2.125`.

Validated:

- Android release: `13`
- Model: `redroid13_arm64`
- `SurfaceFlinger`, `package`, `activity`, `window`, and `input`: found
- `screencap`: produced a valid `1080x1920` PNG
- Launcher reached the foreground

This proves the host can run cloud-phone containers correctly.

## A16 Direct Test

Imported image:

- `local/redroid-arm64:16-smoke-base`

Useful direct-run settings:

- Use default A16 redroid entrypoint arguments first.
- `Privileged=true` made the container stay running long enough to reach Android framework.
- Without `Privileged=true`, default A16 exited after about 24 seconds with exit code `0`.
- Explicit binder mapping still used free binder nodes:
  - `/dev/binder31 -> /dev/binder`
  - `/dev/binder32 -> /dev/hwbinder`
  - `/dev/binder33 -> /dev/vndbinder`
- ADB needed the Android network rule repair:
  - `ip rule add pref 30000 from all lookup main`
  - Keep default route via Docker bridge.

Validated temporarily:

- Android release: `16`
- Model: `redroid16_arm64_only`
- `SurfaceFlinger`, `package`, `activity`, `window`, and `input`: found after route repair
- ADB connected once through `192.168.2.125:31558`

Not yet passed:

- `sys.boot_completed` never reached `1`.
- ADB became `offline`.
- `system_server` repeatedly crashed.
- Screenshot via ADB failed because the device went offline.

Main observed crash:

```text
FATAL EXCEPTION IN SYSTEM PROCESS: batterystats-handler
java.lang.IndexOutOfBoundsException: Array is too short, size=1, scalingStep=1
  at com.android.server.power.stats.CpuPowerStatsCollector$KernelCpuStatsReader.nativeReadCpuStats
  at com.android.server.power.stats.CpuPowerStatsCollector$KernelCpuStatsReader.readCpuStats
  at com.android.server.power.stats.CpuPowerStatsCollector.collectStats
```

Evidence:

- `run-logs/selfbuilt-myt-image/direct-a16-125-cpupower-crash-202606100032.txt`
- `run-logs/selfbuilt-myt-image/direct-containers-125-202606100032.json`
- `run-logs/selfbuilt-myt-image/load-a16-125-202606100020.log`

Interpretation:

- Generic A16 is not yet a usable RK3588 cloud-phone base.
- Non-privileged mode exits early.
- Privileged mode reaches framework but exposes host CPU/cgroup stats in a way that crashes Android 16 `system_server`.
- This should be fixed at the A16 base/runtime layer before adding the Moyunteng agent or testing slot 1.

## Most Feasible A16 Route

The fastest feasible path is not to wrap generic A16 into Moyunteng immediately. Generic A16 currently reaches framework but crashes before a usable boot.

Work in this order:

1. Stabilize direct A16 on ARM Docker.
   - Fix or disable the Android 16 CPU power stats crash.
   - Persist the `ip rule lookup main` repair.
   - Keep ADB over TCP stable.
   - Confirm `sys.boot_completed=1`.
   - Confirm `screencap`, launcher focus, input, package manager, and 10-minute no-crash run.

2. Add a minimal A16 Moyunteng agent layer.
   - Start from the stable direct A16 image.
   - Add only `/init` wrapper and `myt-agent`.
   - For direct-run validation, use directory `/data`.
   - For Moyunteng slot validation, support `/userdata.img` safely.

3. Validate in Moyunteng slot 1.
   - Stop only the current slot 1 test cloud phone if needed.
   - Create with Q16 label and an Android 16 model package.
   - Do not use production account flows.

4. Push/upload only after slot 1 passes.
   - Tag with CNB image URL.
   - Push using the official CNB flow.
   - Pull by `/android/pullImage`.

## Real-Phone Optimization Checklist

Runtime stability first:

- A16 `system_server` must stop crashing.
- ADB must remain `device`, not `offline`.
- Launcher must reach foreground.
- `/data` must have Android-owned package data, not root-owned app data.
- Main-route repair must be built in.

Device identity:

- Match Android version, model, brand, manufacturer, fingerprint, and security patch as one coherent device family.
- Prefer an existing Android 16 local model package from Moyunteng, such as `SM-S9210_v16`, `SM-S9260_v16`, `SM-S721B_v16`, `24129PN74C_16_v21`, or `SM-F7660_16_v21`.
- Do not mix A16 system with A13/Q13 labels or random unrelated props.

Display and input:

- Use a real phone-like resolution and DPI pair.
- Confirm touch input, HOME/BACK/RECENTS, and rotation behavior.
- Confirm `window` and `input` services stay found after 10 minutes.

Network:

- Persist Docker bridge default route.
- Persist `ip rule add pref 30000 from all lookup main`.
- Confirm DNS and outbound HTTP from Android.
- Confirm host-to-container 5555/9082 remains stable.

Google/app compatibility:

- Decide whether the final A16 image needs GMS/Play Store.
- If yes, use a GMS-capable base or install a matching GMS package for Android 16 arm64.
- Confirm WebView and Play services do not crash.

Moyunteng compatibility:

- Labels: `m=Q16`, `v=3`, `d=<build date>`.
- Expose: `5555`, `9082`, and required media/control ports.
- Provide `/health`, `/modifydev?cmd=6`, `/snapshot`, `/clipboard`, `/proxy`, `/upload`, `/download`, and `/autoclick`.
- Make `/userdata.img` mount optional and safe; direct-run should use directory `/data`.

## Acceptance Gate

Do not move A16 into production slot use until all pass:

- Direct ARM Docker: `sys.boot_completed=1`.
- Direct ARM Docker: ADB stable for 10 minutes.
- Direct ARM Docker: `SurfaceFlinger/package/activity/window/input` all found.
- Direct ARM Docker: non-empty PNG screenshot.
- Direct ARM Docker: no repeating `system_server_crash`, `Watchdog`, or ANR.
- Agent direct-run: `9082 /health`, `/modifydev?cmd=6`, and `/snapshot` pass.
- Moyunteng slot 1: same checks pass through slot port mappings.
