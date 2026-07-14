# XHS Pass Baseline 2026-06-12

This is the current reusable self-built Moyunteng Android 16 V3 baseline that passed the Xiaohongshu verification-code/login and note-publishing smoke test on 2026-06-12.

For the reusable Chinese operation runbook, see:

- `/Users/qian/Downloads/魔云腾/docs/XHS_SELFBUILT_PASS_RUNBOOK.md`

## Current Publish Reuse Baseline 2026-06-14

For future note-publishing reuse on host `192.168.2.125`, default to the latest user-confirmed successful publish instance unless a newer confirmed baseline replaces it.

- Host API: `http://192.168.2.125:8000`
- Instance: `codex-125-sm-f7660-xhs-pass-slot3-132720`
- Slot: `3`
- ADB: `192.168.2.125:30200`
- Device API: `http://192.168.2.125:30201`
- Stream port: `30203`
- Android type: `V3`
- Android: `16`
- Model path: `SM-F7660_16`
- Image: `registry.cn-guangzhou.aliyuncs.com/mytos/dobox:selfbuilt-a16-xhs-pass-xhsapp-latest`
- Runtime IP: `10.6.157.3`
- Display: `1080x2340`, dpi `480`, fps `24`
- Xiaohongshu: `9.33.4`, `versionCode=9334801`
- Result: user confirmed note publish succeeded.
- Current machine-readable pointer: `/Users/qian/Downloads/魔云腾/configs/xhs_publish_reuse_current.json`
- Fixed backup archive: `/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/fixed-publish-slot3-20260614/all_clouds_20260614_144057/codex-125-sm-f7660-xhs-pass-slot3-132720-2026061414-KKZ7Cq.tar.gz`
- Backup manifest: `/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/fixed-publish-slot3-20260614/all_clouds_20260614_144057/manifest.json`
- Backup sha256: `9f5ea94753362874d6a21fed6675f3686dd678caa184fb779fe44a5824f2d521`
- Backup size: `1533172468` bytes

Evidence:

- Capture directory: `/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot3_register_to_publish_20260614_135454/slot3_register_to_publish_20260614_135454`
- Analysis directory: `/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot3_register_to_publish_20260614_135454/analysis`
- Post-success preflight: `/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot3_register_to_publish_20260614_135454/preflight_after_success.json`
- Hard network markers: `198.18/15=0`, `10.8.0.1=0`, `853/DoT=0`
- Publish domains present: `upload.rnote.com`, `mediacloud.xiaohongshu.com`, `modelportrait.xiaohongshu.com`, `s4.xiaohongshu.com`
- JPush/EasyMessage strong ports: `7004=0`, `5226=0`; `19000` alone is a nonfatal context warning.

Post-success preflight still reports `cpufreq_regular_files=false`; keep optimizing that runtime shape, but do not treat it as the cause of this successful publish failing, because the publish was confirmed and the pcap did not show hard network leakage.

## Stable Image

- Stable tag: `local/myt-dobox:selfbuilt-a16-xhs-pass-latest`
- Dated tag: `local/myt-dobox:selfbuilt-a16-xhs-pass-20260612`
- Original tag: `local/myt-dobox:selfbuilt-a16-official-v3-20260612162437`
- Image ID: `sha256:1aeb517e7bcc7bb6955726723f45a3ffd7bb9f1c59673d671d44d548d1a7182c`
- Exported tar: `/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/pass-20260612/selfbuilt-a16-xhs-pass-latest.tar`
- Exported tar sha256: `dd88e7b29f4b316df9b8e51551e7e4982d9354430a5ebb0c42e14e4fa84e3926`

Do not use `local/myt-dobox:selfbuilt-a16-official-v3-latest` for this baseline. At the time this baseline was recorded, that tag pointed at an older init-wrapper experiment.

## Verified Running Instance

- Host API: `http://192.168.2.156:8000`
- Instance: `codex-selfbuilt-a16-v3-slot3-healthfix-20260612162437`
- Slot: `3`
- ADB: `192.168.2.156:30200`
- Device API: `http://192.168.2.156:30201`
- Android: `16`
- Model path: `25019PNF3C_16`
- Display: `1080x2340`, dpi `480`, fps `24`
- DNS: `223.5.5.5`

## Test Evidence

- Evidence directory: `/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot3_selfbuilt_publish_20260612_212139`
- Xiaohongshu version: `9.33.4`, `versionCode=9334801`
- Preflight before publish: `ok=true`
- Preflight after publish: `ok=true`
- Network shape: `MOBILE[LTE] / rmnet0 / VALIDATED`
- Fake-IP hits in pcap: `198.18.x.x = 0`
- Transparent proxy marker hits: `10.8.0.1 = 0`
- `modelportrait` response: `score=784`, `level=best`
- Result: verification flow and note publish passed.

## Reuse Command

Use only test slots 1-5 for self-built Moyunteng image testing.

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 moyunteng_v3_cloud_manager.py \
  --host-api-url http://192.168.2.156:8000 \
  create xhs-selfbuilt-a16-pass-slot1 local/myt-dobox:selfbuilt-a16-xhs-pass-latest \
  --index 1 \
  --local-model 25019PNF3C_16 \
  --dns 223.5.5.5 \
  --width 1080 \
  --height 2340 \
  --dpi 480 \
  --fps 24
```

After the instance is running, verify it with:

```bash
python3 tools/xhs_android_env_preflight.py --serial 192.168.2.156:30000 --require-xhs --json
```

Adjust the ADB port to the target slot's exposed `5555/tcp` host port.

## Known Remaining Gaps

- Xiaohongshu `modelportrait` still sent `cpu_cur_freq=[0]`, `cpu_max_freq=[0]`, and `cpu_temper=3.4028234E35`, even though the response was `level=best`.
- RKPD still logged `Network communication consent not provided. Need to enable GMSCore app.`
- Legacy `/proc/net/xt_qtaguid/stats` is absent and remains a non-blocking warning.

These gaps did not block the 2026-06-12 publish smoke test, but they should remain on the optimization list.
