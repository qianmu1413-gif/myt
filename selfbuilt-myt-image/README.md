# 自建魔云腾兼容镜像

> 2026-07-12 状态：纯自建 Android 14 data-only 镜像已在魔云腾 `/android` V3 坑位1完成过一次真实启动（Android 14 / SDK 34 / ARM64 / ADB / 鉴权 agent / 截图），但仍无 RIL/SIM/GNSS，不是小红书可用环境。`v3probe1` 至 `v3probe5` 全部只是过程探针，不得用于业务。`v3probe5` 首次停机时宿主控制面在约 01:02 离线，约 11:37 恢复，离线约 10 小时 35 分；恢复后坑位2-5正常运行，根因未证实。其额外 loop/ext4 数据盘预挂载已从下一候选中移除，只保留独 `/init` 安装和原生 Android init 链路。详见 `docs/A14_V3_DATAONLY_STATUS_20260712.md`。

目标：制作一个基于魔云腾官方 V3 电话/移动网络底座的自建可复用镜像。它保留官方镜像里的 RIL、Radio HAL、SIM、LTE/rmnet0、设备 API 和启动链路，只叠加我们自己的可观测性和初始化能力。

当前推荐路线不是纯 Redroid/no-RIL。2026-06-12 已通过样本证明，最稳的路径是官方 V3 底座派生：

- 系统底座镜像：`local/myt-dobox:selfbuilt-a16-xhs-pass-latest`
- 带小红书镜像：`local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-latest`
- 整机模板备份：`run-logs/selfbuilt-myt-image/xhsapp-20260612/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs.tar.gz`
- 通过证据：`run-logs/xhs-ctf-audit/slot3_selfbuilt_publish_20260612_212139`

## 重要边界

这不是从零实现 Android 手机硬件栈的项目。

先区分两类镜像对象：

- `super.img`：真正的 Android system/vendor/product 等动态分区。要改系统 init、vendor hook、系统预装应用，必须改这里。
- 整机备份里的 `output.img.gz`/`modelData`：Android 数据盘和机型模板。小红书安装态、账号态、settings、appops、本地通讯录/媒体等状态在这里，不在基础 Docker layer。

普通 Docker layer 里追加 `/system/...` 或 `/product/...` 会被 `super.img` 挂载覆盖，不能当成系统分区已修改。先用下面工具审计：

```bash
python3 selfbuilt-myt-image/scripts/audit_myt_image_effective_layers.py --image /path/to/image.tar
```

镜像层只做这些工程优化：

- 固化关闭 Android Private DNS / DoT。
- 固化网络时间刷新。
- 保持官方 V3 的 `MOBILE[LTE] / rmnet0 / VALIDATED` 默认网络形态。
- 保持 `ro.radio.noril=false`、电话服务、Radio HAL、SIM/订阅能力。
- 提供 cpufreq 可读性兼容修复，避免回到全 0 或不可读状态。
- 可提供小红书 APK 后置安装能力，并记录安装状态。注意：环境正常不等于必须预装小红书；预装只是可选模板能力。

不要用这个项目做账号身份绕控，也不要把纯 Redroid/no-RIL 当作小红书验证码或发布测试底座。

## 目录

```text
selfbuilt-myt-image/
  Dockerfile
  agent/                    # Go agent 草稿，当前烟测镜像默认使用 shell agent，避免设备端拉取构建器失败
  rootfs/usr/local/bin/     # 镜像入口脚本
  scripts/
    build_binaries.sh       # 编译 Linux/arm64 静态 init-wrapper 和 agent
    build_and_push.sh       # 构建并推送镜像
    myt_smoke_create.py     # 让魔云腾拉取并创建烟测云机
    export_import_image.sh  # 从魔云腾导出本地镜像包
  docs/
    ACCEPTANCE.md           # 验收清单
```

## 1. 构建并推送镜像

在有 Docker buildx 的机器上执行。官方 V3 成功包的 Docker config 是 `linux/amd64`，所以默认 `PLATFORM=linux/amd64`，不要无故改成 `linux/arm64`。

```bash
cd /Users/qian/Downloads/魔云腾
IMAGE_URL=local/myt-dobox:selfbuilt-a16-xhs-pass-latest \
PUSH=0 \
selfbuilt-myt-image/scripts/build_and_push.sh
```

说明：

- 默认 `BASE_IMAGE` 是魔云腾官方 V3 A16 底座。
- 如果当前机器只能本地构建不推送，设置 `PUSH=0`。
- 魔云腾宿主最终需要能访问 `IMAGE_URL`。

构建带小红书 APK 文件的辅助 overlay 镜像。这个路线只适合需要把 APK 文件随镜像带过去的场景，不是“创建后环境正常”的必要条件：

```bash
cd /Users/qian/Downloads/魔云腾
IMAGE_URL=local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-latest \
BASE_IMAGE=local/myt-dobox:selfbuilt-a16-xhs-pass-latest \
DOCKERFILE=Dockerfile.a16-xhsapp \
PUSH=0 \
selfbuilt-myt-image/scripts/build_and_push.sh
```

注意：这个 Dockerfile 不会把小红书真正预装进 Android 包管理数据库，也不会 patch `super.img` 动态分区。它只是把 APK 和辅助脚本放进 Docker 根层。

## 2. 魔云腾拉取并创建烟测云机

自建镜像测试只用坑位 1-5。先确认目标坑位没有 running 云机。

```bash
cd /Users/qian/Downloads/魔云腾
python3 moyunteng_v3_cloud_manager.py \
  --host-api-url http://192.168.2.125:8000 \
  create xhs-selfbuilt-a16-pass-slot1 local/myt-dobox:selfbuilt-a16-xhs-pass-latest \
  --index 1 \
  --local-model 25019PNF3C_16 \
  --dns 223.5.5.5 \
  --width 1080 \
  --height 2340 \
  --dpi 480 \
  --fps 24
```

## 3. 验收

先验新云机系统底座，这一步不要求小红书已经安装：

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial 192.168.2.125:目标ADB端口 \
  --json
```

如果这台云机准备直接发码、登录或发布，并且小红书已由镜像模板或标准安装链路装好，再跑：

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial 192.168.2.125:目标ADB端口 \
  --require-xhs \
  --json
```

关键项必须通过：

- `radio_not_disabled`
- `telephony_services`
- `active_subscription`
- `radio_in_service`
- `mobile_network_validated`
- `private_dns_disabled`
- `network_time_available`
- `xhs_installed`，仅在本轮已经要求安装小红书时作为硬条件

抓包侧不得出现：

- `198.18.0.0/15` Fake-IP
- `10.8.0.1 <-> 198.18.x.x`
- DoT `:853`

## 4. 不要做的事

- 不要直接替换 `configs/xhs_register_backup_standard.json`。
- 不要直接改 `MYT_XHS_TEMPLATE_BACKUP_FILE` 指向新镜像。
- 不要在生产坑位上测试 `switchImage`。
- 不要假设 Redroid 原生镜像已经等价于魔云腾官方 V3 镜像。
- 不要把 APK 塞进 `/product/app` 后期待系统自动扫描；A16 V3 动态分区会遮挡 Docker 层。
- 不要把原始 `local/...` 整机备份包直接跨宿主导入；先把镜像推到目标宿主能拉取的 registry，再 patch 备份包里的 image。

## 5. 故障定位

如果魔云腾创建失败：

- 先确认 `/android/pullImage` 是否成功。
- 再查 `/android/image` 是否能看到镜像。
- 再确认目标坑位没有 running 云机。

如果云机 running 但 9082 不通：

- 查云机端口映射里是否有 `9082/tcp`。
- 查容器内 `/data/local/tmp/myt-agent.log`。
- 确认镜像入口没有覆盖 Redroid 的 `/init`。

如果截图失败：

- 在云机内执行 `screencap -p /data/local/tmp/test.png`。
- 如果 `screencap` 不可用，说明底层 Android 镜像还不完整。

如果代理接口成功但网络没有走代理：

- 这是第一版预期限制。当前 `/proxy` 只保存状态，后续需要接入 tun2socks/tun2proxy。
