# XHS Runtime RCA 2026-06-15

## Scope

This note records the 2026-06-14 to 2026-06-15 slot 3 Xiaohongshu runtime abnormality investigation. It is based on packet captures, device snapshots, package component state, and runtime preflight checks under `/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit`.

## What The Captures Prove

The captures do not show plaintext Xiaohongshu risk-control JSON. The audit reports show:

- HTTP/HAR endpoints: `0`
- environment-field hits: `0`
- risk/review/control-response hits: `0`

Because Xiaohongshu traffic is HTTPS, this only proves that no plaintext risk response was visible in these captures. It does not prove the server-side response body or server-side decision reason.

The hard network markers were clean in both normal and abnormal samples:

| Sample | Verdict | 198.18/15 | 10.8.0.1 | 853/DoT | 5226 | 7004 | Publish domains |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `slot3_register_to_publish_20260614_135454` | warn/context only | 0 | 0 | 0 | 0 | 0 | present |
| `slot3_clean_publish_restart_20260614_235551` | fail | 0 | 0 | 0 | 12 | 0 | present |
| `slot3_after_reboot_publish_20260615_001042` | fail | 0 | 0 | 0 | 20 | 7 | missing, short probe |
| `slot3_postfix_idle_20260615_0046` | warn, idle only | 0 | 0 | 0 | 0 | 0 | missing, no publish in window |

The abnormal branch is therefore not supported by the usual hard markers for fake-IP, hard proxy path, or Android Private DNS / DoT leakage. The recurring network difference is the Xiaohongshu push/JPush/Getui strong-port path:

- `10.6.157.3 -> 218.205.76.106:5226`
- `10.6.157.3 -> 218.205.76.76:5226`
- `10.6.157.3 -> 124.70.6.168:7004`

The pcap itself does not contain Android UID/process ownership. The attribution to `com.xingin.xhs:pushservice` is based on same-window logcat and package evidence: XHS `:pushservice` starts for `com.xingin.cupid.jpush.JPushJCommonService`, and the app package exposes JPush/Getui/pushproxy components.

During the 2026-06-15 slot 3 recheck, `com.xingin.pushproxy.v.XAct` was observed as a late explicit enable override. It belongs to the same pushproxy component family and must be watched/reset with the other JPush/Getui/pushproxy components.

## Root Cause

The immediate reusable-runtime defect was the XHS push/JPush/Getui path being allowed to establish strong-port connections during the publish/login window. This reproduced after reboot/new-account login while hard network markers stayed clean.

There was also a baseline naming defect:

- Abnormal samples had `settings global device_name=b7szcx`.
- Passing/current samples have `settings global device_name=SM-F7660`.

`b7szcx` is the Samsung product codename and can legitimately appear in `ro.product.name`; that property alone is not the failure. The defect was exposing it as user-facing `settings global device_name`.

There is still a deeper radio/HAL issue:

- Passing older baseline had valid `Sending result to app: ModemActivityInfo{...}`.
- Some abnormal/current windows showed `Received an invalid ModemActivityInfo`.
- Restarting modem/RIL and toggling mobile data did not repair this.

This is not fixed by the runtime script and should be treated as a lower-level base-image/HAL defect until a base image or HAL patch proves otherwise.

## Fixed Runtime Baseline

The reusable runtime fix is in:

- `selfbuilt-myt-image/rootfs/usr/local/bin/myt-v3-runtime-fix.sh`
- `tools/xhs_android_env_preflight.py`
- `selfbuilt-myt-image/init-wrapper/main.go`

Runtime fixes now include:

- Disable Android Private DNS / DoT and refresh normal DNS.
- Refresh Android network time.
- Keep mobile data baseline enabled.
- Repair `settings global device_name` and internal Bluetooth display names when they expose product/device codenames.
- Reset watched XHS JPush/Getui/pushproxy component overrides back to package default, including `com.xingin.pushproxy.v.XAct`.
- Pre-grant Xiaohongshu media runtime permissions and set media read/write appops to `allow` so staged publish material remains visible through Android MediaProvider.
- Add IPv4 and IPv6 XHS UID outbound guards for TCP `5226,7004`.
- Kill only `com.xingin.xhs:pushservice` when the guard is applied.
- Run the startup supervisor for a longer window so late XHS install/restore/new-device state is more likely to be caught.

Preflight now fails required checks when:

- XHS push component overrides are present.
- XHS UID guard for `5226,7004` is missing on available IPv4/IPv6 firewall tools.
- Any active `5226/7004` socket is visible.
- XHS media read/write appops or runtime media permissions are missing before publish material staging.
- `device_name` exposes the internal product/device codename.
- Private DNS is enabled in settings or active connectivity state.

Warning-only checks remain for:

- `xt_qtaguid` absence.
- cpufreq node shape.
- runtime fixer embedded/staged proof.
- `invalid ModemActivityInfo`.

## Current Artifacts

Current slot 3 runtime preflight passed after the updated fix and supervisor restart:

- ADB: `192.168.2.125:30200`
- XHS: `9.33.4 / 9334801`
- `device_name=SM-F7660`
- XHS watched component overrides: none
- IPv4 guard: present for UID `10134`, TCP `5226,7004`
- IPv6 guard: present for UID `10134`, TCP `5226,7004`
- active strong-port sockets: none
- evidence: `run-logs/xhs-ctf-audit/slot3_current_preflight_20260615_095447/preflight.json`
- 20-second post-preflight recheck: only `androidx.work.impl.background.systemjob.SystemJobService` remained explicitly enabled, IPv4/IPv6 `5226,7004` guards remained present, no active `5226/7004` sockets were visible, and the runtime supervisor was still running.

Reusable local image archive:

- `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-20260615/selfbuilt-a16-xhs-pass-xhsapp-runtimefix-20260615.tar`
- sha256: `d05b1cc8f1639a6b47f61b501a007ba441e4d2691544133ed6e718c0c5f9912b`
- local tag: `local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-runtimefix-20260615`

Local-tag backup package:

- `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-20260615/importable/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-runtimefix-localtag-20260615.tar.gz`
- sha256: `838ab74804417383410d9311bb5d97462d673f6fe10f42a05c276041082fc595`
- `myt.json` image: `local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-runtimefix-20260615`

The local-tag backup package is only importable on a target host that already has that image tag loaded. For cross-host reuse, push the runtimefix image to a real pullable registry and patch the backup package to that remote image URL.

Superseding artifact built from the newer source tree after `com.xingin.pushproxy.v.XAct` and runtime supervisor PID evidence were added:

- `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-20260615_115127/selfbuilt-a16-xhs-pass-xhsapp-runtimefix-20260615_115127.tar`
- sha256: `0cf007b81c99ff87c63d4af1234adf636799b7bfe7eaac2ff825a3994c3bc2be`
- local tag: `local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-runtimefix-20260615_115127`
- local-tag backup package: `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-20260615_115127/importable/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-runtimefix-localtag-20260615_115127.tar.gz`
- backup sha256: `26cedb3dca6e8f4124843cfdaa7efb76d4dc36f9be7069060e256d692d9489d0`
- verification: `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-20260615_115127/artifact_verification.json`

The 20260615_115127 archive was produced with APFS clone-and-append mode because local free disk space was below the size needed to rewrite the full Docker archive. It contains duplicate control members (`index.json`, `manifest.json`, `repositories`) where the last entries are authoritative for Python tar readers and the project archive pusher. If strict `docker load` compatibility is required, regenerate a non-append archive on a host with enough free space or push the archive with `push_oci_archive_to_registry.py` and patch the backup to the resulting pullable image URL.

Superseding artifact with the media-access fix from the later register-to-publish RCA addendum:

- `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-mediafix-20260615_133153/selfbuilt-a16-xhs-pass-xhsapp-runtimefix-mediafix-20260615_133153.tar`
- sha256: `c7fdb169d4629f0d62cdbeee796811f8c63dd7928d8f1247498cba2b90386da1`
- local tag: `local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-runtimefix-mediafix-20260615_133153`
- local-tag backup package: `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-mediafix-20260615_133153/importable/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-runtimefix-mediafix-localtag-20260615_133153.tar.gz`
- backup sha256: `69d8af3c583ce76ec6841615bfd30128864592b4f582f5fbf3d6f3060cf64e31`
- verification: `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-mediafix-20260615_133153/artifact_verification.json`
- pullable registry image: `docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-xhsapp-runtimefix-mediafix-20260615-133153`
- registry manifest digest: `sha256:1ca89c53697763548e9b71ba13ec985bad08766fc73120dc2938d139fb46bab0`
- registry push evidence: `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-mediafix-20260615_133153/registry_push.json`
- remote-importable backup package: `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-mediafix-20260615_133153/remote-importable/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-runtimefix-mediafix-cnb-20260615_133153.tar.gz`
- remote backup sha256: `b40619d56c315e02cab42edb1c526cbdf5c26b5a0e93e13b4bf04b4a2a6bb7b1`
- remote backup verification: `run-logs/selfbuilt-myt-image/xhsapp-runtimefix-mediafix-20260615_133153/remote-importable/backup_verification.json`

This mediafix artifact keeps the earlier strong-port and push component baseline and adds `apply_xhs_media_access_baseline`, `READ_MEDIA_AUDIO`, `READ_MEDIA_VISUAL_USER_SELECTED`, `ACCESS_MEDIA_LOCATION`, and `WRITE_MEDIA_*` appops. Prefer the remote-importable backup package for other hosts/slots because its `myt.json` points at the pullable CNB image. Keep the local-tag package only for hosts where the local image tag is already loaded.

The source symptom for this addendum was not the old strong-port leak: `slot3_register_to_publish_live_20260615_123602` had `5226=0`, `7004=0`, `198.18/15=0`, `10.8.0.1=0`, and `853=0`, but the publish chain was incomplete (`upload.rnote.com=3`, `mediacloud.xiaohongshu.com=1`, `modelportrait.xiaohongshu.com=0`, no `NoteDetailActivity`) and logcat showed `MediaProvider: Permission to access file: /storage/emulated/0/Download/ks.sr0 is denied`. HTTPS bodies were not decrypted, so this is a local publish/material-media chain RCA rather than a claimed plaintext server risk response.

## Remaining Acceptance

Full closure still requires a post-fix publish-window capture, not just idle capture:

- publish domains present: `upload.rnote.com`, `mediacloud.xiaohongshu.com`, `modelportrait.xiaohongshu.com`, `s4.xiaohongshu.com`
- hard markers: `198.18/15=0`, `10.8.0.1=0`, `853=0`
- JPush/Getui strong ports: `5226=0`, `7004=0`
- XHS component overrides remain default
- user confirms the note is actually published

Do not call a new slot or backup package "publish-normal" until this publish-window capture passes.
