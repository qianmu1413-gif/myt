# 小红书一键新机失效的镜像本体处理方案

日期：2026-06-22

## 背景

原来的成功环境本身可以发小红书，但注册链路每次需要一键新机。一键新机会刷新 Android ID、设备资料、小红书 UID 或运行态数据库，导致之前人工修好的状态漂移。

这类问题不能只靠“云机创建后手动优化”。正确目标是先找出镜像本体哪里没有生效，再把可静态固化的内容写进真正会被 Android 使用的镜像对象。

这里的“创建后小红书正常”不是指镜像必须自带或预装小红书，而是指新云机创建完成后，Android 底座、网络、电话栈、定位、时间、权限和本地手机表面已经处在可以支撑小红书注册、登录、发布的正常状态；如果小红书不在镜像里，后续通过标准安装/注册链路安装后也不应再额外手动跑优化命令。

## 2026-06-22 纠偏结论

之前把普通 Docker layer 里的 `/system/...`、`/system/etc/init/...` 当成“镜像层已修改”，这个判断不成立。A16/25019 V3 镜像第一层包含真实 `super.img`，Android 启动后会从 `super.img` 挂载 system/vendor/product 等动态分区；后续 Docker overlay 里追加的 `system/...` 路径会被覆盖，不能当成 Android 系统分区已经修改。

已新增静态审计工具：

```bash
python3 selfbuilt-myt-image/scripts/audit_myt_image_effective_layers.py --image /path/to/image.tar
```

本次审计证据：

- `run-logs/selfbuilt-myt-image/audit_base_25019_effective_layers_20260622.json`
- `run-logs/selfbuilt-myt-image/audit_a16_25019_v2_effective_layers_20260622.json`
- `run-logs/selfbuilt-myt-image/audit_a16_25019_vendorhook6_effective_layers_20260622.json`

结论：

- 基础 `selfbuilt-a16-xhs-pass-base-25019-20260613` 里后置的 `system/bin/myt-v3-health-fix.sh`、`system/etc/init/myt-v3-health-fix.rc` 是被 `super.img` 覆盖的 overlay，不应再当成有效系统 init。
- `selfbuilt-a16-25019-xhs-newdevice-selfheal-20260622-v2` 追加的 `system/bin/myt-phone-baseline.sh`、`system/etc/init/myt-v3-health-fix.rc` 同样不是有效动态分区修改。
- `initwrap6/vendorhook` 只证明 vendor 分区里可以放文件并复制到 `/dev/myt-v3-runtime`，但它仍包含无效 `system/...` overlay；而且从 vendor/init 直接启动完整 framework 命令会失败，不能作为镜像本体修好的证据。
- 成功 slot5 备份的关键状态有很大一部分在整机数据盘 `output.img.gz` 和 `modelData`，不是基础 Docker 镜像自带。slot5 成功包 `output.img.gz` 约 6.22GB，老 25019 直导包约 502MB，差异说明成功状态不是单靠基础镜像 layer 得到的。

## 必须区分的两层

### 静态镜像本体层

这些内容必须直接写进真实会生效的位置：

- `myt-v3-runtime-fix.sh`
- `myt-phone-baseline.sh`
- Android init / vendor init / entrypoint 启动规则，必须进入 `super.img` 中的真实 system/vendor 分区，或根层 `/init` 这类不会被动态分区覆盖的位置
- 默认属性开关：禁用危险 whole-tree cpufreq、启用 NTP 直连兜底、启用一键新机身份变化监听、启用 XHS 权限/组件/残留/强端口基线

### 数据盘模板层

以下状态不属于基础 Docker 镜像本体，而属于整机模板或 userdata/data 分区。它们不是“环境正常”的前置要求；只有当目标是“创建出来就已经安装好小红书、保留某个账号态或发布态”时，才需要通过整机备份模板或数据盘模板固化，不能只靠 Docker layer：

- 小红书安装态、包管理数据库和私有数据，可选，不是系统底座正常的必要条件
- `settings` 数据库里的 Private DNS、设备显示名、部分网络时间状态
- `appops` 和运行时权限
- 联系人、短信、通话、媒体库和 usage events 的本地手机表面
- `/storage/emulated/0/Download/ks.sr0` 等发布残留

一键新机会刷新 Android ID、设备资料或应用 UID 相关状态；这些变化不能完全用纯静态 system/vendor 文件提前写死。能静态固化的是“初始系统分区”和“初始数据盘模板”。不能把人工补跑脚本、手动 ADB 修复或临时诊断命令包装成镜像本体已经修好。

## 本次代码处理

修改范围：

- `selfbuilt-myt-image/rootfs/usr/local/bin/myt-v3-runtime-fix.sh`
- `selfbuilt-myt-image/rootfs/myt-v3-runtime.rc`
- `selfbuilt-myt-image/init-wrapper/main.go`
- `selfbuilt-myt-image/Dockerfile.a16-xhsapp`
- `selfbuilt-myt-image/scripts/append_v3_init_wrapper_layer.py`
- `selfbuilt-myt-image/scripts/append_v3_runtime_fix_layer.py`
- `selfbuilt-myt-image/scripts/patch_q14_vendor_runtime_layer.py`

处理点：

- 将 runtime supervisor 默认延长到 21600 次、4 秒间隔，覆盖约 24 小时的一键新机/注册窗口。
- 增加节流：网络时间 60 秒、XHS 基线 15 秒、手机本地表面 300 秒、cpufreq 60 秒，避免常驻服务过重。
- 增加设备身份变化检测：`ro.product.model`、`ro.product.name`、`ro.product.device`、`android_id`、`device_name`、XHS UID 变化后，由镜像内置启动链路重新进入默认正常基线。
- 增加 NTP 直连兜底：对实测可用的 `203.107.6.88` 和 `120.25.115.20` 写入 table 88 窄路由，避免 UDP NTP 被 `t0/10.8.0.1` 透明通道吞掉。
- 保留 Q14 安全原则：`persist.myt.cpufreq_whole_tree=0`，不使用 whole-tree CPU sysfs 挂载作为可复用证据。
- 同步更新 A16 Dockerfile、OCI 追加层和 Q14 vendor/super.img patch 脚本，避免不同构建入口带出的镜像能力不一致。

## 推荐构建路线

## 已淘汰的 A16/25019 外层 overlay 包

以下包只保留为失败证据，不再作为推荐：

- 源包：`run-logs/cloud-backups/bulk-slot5-success-import-20260621/image-transfer/selfbuilt-a16-xhs-pass-base-25019-20260613.tar`
- 淘汰包：`run-logs/selfbuilt-myt-image/a16-25019-newdevice-selfheal-20260622_125338/selfbuilt-a16-25019-xhs-newdevice-selfheal-20260622_125338-v2.tar`
- 淘汰 tag：`docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-25019-xhs-newdevice-selfheal-20260622-v2`
- sha256：`85a499cfd2c2c99449148f74897663f53e399753009d8795979bf7b1bb764dd4`
- 原静态验包：`run-logs/selfbuilt-myt-image/a16-25019-newdevice-selfheal-20260622_125338/artifact_verification_v2.json`
- 覆盖审计：`run-logs/selfbuilt-myt-image/audit_a16_25019_v2_effective_layers_20260622.json`

这份 v2 包在 Docker overlay 里包含：

- `usr/local/bin/myt-v3-entrypoint.sh`
- `usr/local/bin/myt-v3-runtime-fix.sh`
- `system/bin/myt-phone-baseline.sh`
- `system/etc/init/myt-v3-health-fix.rc`
- `usr/local/share/myt-preload/Xiaohongshu.apk`

但其中 `system/bin/...` 和 `system/etc/init/...` 会被 `super.img` 动态分区覆盖；`Xiaohongshu.apk` 只是预加载文件，不等于 Android 包管理器已安装小红书。因此它不是“镜像本体已改好”的结果。

### A16 / 25019PNF3C 路线

优先基于已经成功的 A16/25019 底座继续，但必须改真实 `super.img` 或整机数据盘模板。不要再只对 Docker tar 追加 `/system/...` layer。

```bash
cd /Users/qian/Downloads/魔云腾
IMAGE_URL=docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-25019-xhs-normal-base-20260622 \
BASE_IMAGE=docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-base-25019-20260613 \
DOCKERFILE=Dockerfile.a16-xhsapp \
selfbuilt-myt-image/scripts/build_and_push.sh
```

如果只是要做静态审计，先运行：

```bash
python3 selfbuilt-myt-image/scripts/audit_myt_image_effective_layers.py --image /path/to/source-image.tar
```

### Q14 路线

Q14 的 `/system/etc/init/*.rc` 薄 overlay 会被 dynamic partition 遮住，必须走 vendor/super.img patch：

```bash
python3 selfbuilt-myt-image/scripts/patch_q14_vendor_runtime_layer.py \
  --input /path/to/q14-source.tar \
  --output /path/to/q14-normal-base.tar \
  --tag local/myt-dobox:q14-v115-xhs-normal-base-20260622
```

## 验证标准

验证必须证明“不是人工优化出来的”：

1. 用新镜像创建干净云机。
2. 不手工执行 `/data/local/tmp/myt-v3-runtime-fix.sh once`。
3. Android framework 启动稳定后，先验系统底座；这一步不要求小红书已经安装：

```bash
python3 tools/xhs_android_env_preflight.py --serial SERIAL --json
```

4. 系统底座至少要证明电话栈、移动网络、Private DNS、网络时间、定位/本地手机表面、强端口防护和已知硬网络标记正常。
5. 如果这次候选包本来就包含小红书，或测试链路已经按标准流程安装了小红书，再跑小红书相关预检：

```bash
python3 tools/xhs_android_env_preflight.py --serial SERIAL --require-xhs --json
```

6. 执行一键新机或标准注册链路中的新机动作。
7. 新机动作完成、系统重新稳定后，不手工跑任何修复命令，重新跑第 3-5 步。确认这些项为绿：

- `private_dns_disabled`
- `network_time_available`
- `runtime_fix_embedded_or_staged`
- `phone_local_surface_populated`
- `xhs_media_runtime_permissions`
- `xhs_context_runtime_permissions`
- `xhs_publish_media_residue_clean`
- `xhs_push_components_default`
- `xhs_push_port_guard`

发小红书成功仍需要发布窗口证据，不能只靠预检：

- 发布域名齐全
- `modelportrait > 0`
- `5226=0`
- `7004=0`
- `198.18/15=0`
- `10.8.0.1=0`
- `853=0`
- 打开 `NoteDetailActivity` 或拿到有效笔记链接

## 当前限制

本机当前没有可用 `go` 命令，Docker daemon 也没有返回服务端版本，所以这次只完成镜像源码层修改和静态检查；如果要生成包含新版 init-wrapper 二进制的 tar，需要在有 Go 的构建机上先跑：

```bash
selfbuilt-myt-image/scripts/build_binaries.sh
```

Dockerfile 路线和 runtime-fix-only 追加层路线不依赖新版 init-wrapper 二进制。
