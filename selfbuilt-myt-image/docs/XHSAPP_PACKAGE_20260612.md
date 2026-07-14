# XHS App Package 2026-06-12

This package is the reusable self-built A16 V3 environment plus Xiaohongshu 9.33.4.

For the reusable Chinese operation runbook, see:

- `/Users/qian/Downloads/魔云腾/docs/XHS_SELFBUILT_PASS_RUNBOOK.md`

## Recommended Artifact

Use the cloud-template backup when you want a newly imported Moyunteng cloud phone to already contain Xiaohongshu:

- Template backup: `/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/xhsapp-20260612/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs.tar.gz`
- Template backup sha256: `cad9b6e7085fadd0d54bca9794b992d8bb912414d2739794363b62dd0a8f7e6d`
- Source instance before export: `codex-selfbuilt-a16-xhsapp-slot1-fdpreload-231954`
- Source slot: `1`
- Source ADB: `192.168.2.156:30000`
- Source model: `SM-F7660_16`
- Android: `16`
- Xiaohongshu package: `com.xingin.xhs`
- Xiaohongshu version: `9.33.4`
- Xiaohongshu versionCode: `9334801`
- APK sha256: `4cdb0f70db42f51a4569fe8f64436c9908b17c9d591dd02b33f558de2ce215d6`

The source instance was installed and version-checked with `selfbuilt-myt-image/scripts/install_preloaded_xhs.sh` before exporting the template backup.

## Cross-Host Importable Artifact

Use this package when importing directly into another Moyunteng host. The backup's `myt.json -> config.Image` points at a pullable CNB image, and the import flow has been verified on `192.168.2.125` slot 2.

- Pullable image: `docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-xhsapp-20260613`
- Manifest digest: `sha256:d2d2f5aac7553402ce0a9e4b39e979667c51753c940aa7d78f4dbb21c1df012d`
- Importable backup: `/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/xhsapp-20260613/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-cnb-importable-20260613.tar.gz`
- Importable backup sha256: `607f01346e6f4e4134481a307dcbdb860889db0ce75bad043ddf3ca7aab58d95`
- Verified host: `192.168.2.125`
- Verified slot: `2`
- Verified instance: `codex-xhs-cnb-importable-slot2-183325`
- Verified ADB/API: `192.168.2.125:30100` / `http://192.168.2.125:30101`

Import command pattern:

```bash
cd "/Users/qian/Downloads/魔云腾"
BACKUP="/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/xhsapp-20260613/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-cnb-importable-20260613.tar.gz"
REMOTE_IMAGE="docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-xhsapp-20260613"

python3 import_cloud_from_backup.py \
  --host-api-url http://192.168.2.125:8000 \
  --backup-file "$BACKUP" \
  --pull-image-url "$REMOTE_IMAGE" \
  --target-cloud-name xhs-selfbuilt-a16-pass-slot2 \
  --target-index 2 \
  --wait-timeout 480 \
  --no-verify-xhs-snapshot
```

## Image Artifact

Use the Docker image tar when you need to import/upload the self-built image itself:

- Image tag: `local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-latest`
- Dated tag: `local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-20260612`
- Image ID: `sha256:1b2ae2c24013326cb5fdf38668bf1587f71eec9e074749c8a41208842f35df94`
- Exported image tar: `/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/xhsapp-20260612/selfbuilt-a16-xhs-pass-xhsapp-latest.tar`
- Exported image tar sha256: `81890d5c24cab54f5f9122f4fa500fea0a28d75bc3e2a05d2eecec5b933c3724`
- Base image tag: `local/myt-dobox:selfbuilt-a16-xhs-pass-latest`
- Base image ID: `sha256:1aeb517e7bcc7bb6955726723f45a3ffd7bb9f1c59673d671d44d548d1a7182c`

Important: on this Moyunteng A16 V3 runtime, copying an APK to `/product/app` in the Docker image layer does not make Android scan it. The runtime mounts `/product` from an Android dynamic partition, hiding the Docker-layer file. For direct "already has XHS" reuse, prefer the cloud-template backup above.

## Companion APK And Initializer

The APK is kept next to the image project for reproducible initialization:

- APK path: `/Users/qian/Downloads/魔云腾/selfbuilt-myt-image/preload-apks/Xiaohongshu-9.33.4-9334801.apk`
- Installer: `/Users/qian/Downloads/魔云腾/selfbuilt-myt-image/scripts/install_preloaded_xhs.sh`

After creating a new cloud phone from the image tar, install and verify Xiaohongshu with:

```bash
cd "/Users/qian/Downloads/魔云腾"
ADB_SERVER_PORT=5038 selfbuilt-myt-image/scripts/install_preloaded_xhs.sh 192.168.2.156:30000
```

Replace the serial with the target slot's ADB address.

## Validation Notes

- The passing baseline remains `local/myt-dobox:selfbuilt-a16-xhs-pass-latest`.
- The earlier publish smoke test for that baseline passed Xiaohongshu verification/login and note publishing, with `modelportrait` returning `score=784`, `level=best`.
- For this package, the installer verified `pm path com.xingin.xhs`, `versionName=9.33.4`, and `versionCode=9334801` on the source template before export.
