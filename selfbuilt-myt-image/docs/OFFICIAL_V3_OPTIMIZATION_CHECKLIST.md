# Official V3 Optimization Checklist

This checklist records the current best path for the reusable Moyunteng Android 16 image used in local authorized XHS testing.

## Chosen Route

Use a Moyunteng official V3 Android 16 base image and change only layers that really take effect at runtime.

- `/usr/local/bin/myt-v3-entrypoint.sh`
- `/usr/local/bin/myt-v3-runtime-fix.sh`
- optional `/usr/local/share/myt-preload/Xiaohongshu.apk`

Do not treat Docker overlay files under `/system`, `/vendor`, `/product`, `/system_ext`, or `/odm` as Android partition changes. On V3 images those paths are mounted from `super.img` and the overlay files are hidden after boot. Patch the real `super.img` partition or use a full cloud/data template when those paths matter.

Do not use pure Redroid/no-RIL as the XHS SMS or publish baseline.

## Proven Baseline

- Base style: official V3 Android 16 phone stack
- Passing image: `local/myt-dobox:selfbuilt-a16-xhs-pass-latest`
- Passing XHS image: `local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-latest`
- Evidence: `run-logs/xhs-ctf-audit/slot3_selfbuilt_publish_20260612_212139`
- Result: XHS verification/login and publish smoke test passed
- `modelportrait`: `score=784`, `level=best`

## Required Optimizations

Keep these in the image or creation parameters:

- Preserve official V3 RIL/telephony/vendor/data plumbing.
- Keep `ro.radio.noril=false`.
- Keep Radio HAL, `phone`, `isub`, `isms`, and `iphonesubinfo` services available.
- Keep SIM loaded and active/default data subscription positive.
- Keep the active default network as `MOBILE[LTE]` on `rmnet0`.
- Keep Android connectivity `VALIDATED` and not `PARTIAL_CONNECTIVITY`.
- Disable Android Private DNS / DoT.
- Use stable DNS such as `223.5.5.5`.
- Refresh Android network time on boot and after framework startup.
- Provide readable non-zero cpufreq values for all visible CPUs when possible.
- When XHS is installed for a publish/register test, keep its APK version pinned and verifiable: `9.33.4 / 9334801`.
- For "already installed after create", use a full cloud/data template. Copying the APK into a Docker layer is only a preload file, not an installed package.

## Non-Blocking Warnings

These existed in the passing baseline and should remain tracked, but they did not block the successful smoke test:

- `/proc/net/xt_qtaguid/stats` missing.
- RKPD/GMSCore consent logs.
- Some `modelportrait` CPU telemetry fields may still show zero or placeholder values.

## Release Gate

Before calling a fresh cloud phone normal, run the base gate without requiring XHS:

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial HOST:ADB_PORT \
  --json
```

Before using that fresh cloud phone for SMS, register, login, or publish testing after XHS is installed:

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial HOST:ADB_PORT \
  --require-xhs \
  --json
```

Save the result before and after publish tests.

Packet capture must not show:

- `198.18.0.0/15` Fake-IP DNS answers for XHS domains.
- `10.8.0.1 <-> 198.18.x.x` transparent proxy main path.
- Private DNS / DoT traffic on port `853`.

## Packaging Rules

Same host:

- Prefer creating from the local image tag.
- Install XHS with `selfbuilt-myt-image/scripts/install_preloaded_xhs.sh` if using the system-only base.

Cross host:

- Push the image to a registry that the target host can pull.
- Patch the cloud-template backup `myt.json -> config.Image` to that registry tag.
- Import the patched backup package.

Do not expect a backup package with `Image=local/...` to import cleanly on another host.
