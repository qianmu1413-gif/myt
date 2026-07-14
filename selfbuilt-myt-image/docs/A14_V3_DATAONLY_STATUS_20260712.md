# Android 14 自建 data-only V3 阶段状态（2026-07-12）

## 已证实

- 完全自建的 data-only 镜像可被魔云腾 `/android` 识别为 Q14/V3。
- `local/myt-a14-dataonly:v3probe5-20260712` 曾在坑位1启动到 Android 14、SDK 34、ARM64，`sys.boot_completed=1`。
- ADB `30000` 可用；9082 agent 未授权返回 401，使用宿主生命周期 token 后 health/capabilities/snapshot 成功。
- 该镜像未安装小红书，并如实标记 Ethernet data-only、无 RIL/SIM/Telephony/GNSS。
- 真正使 V3 启动成功的关键是：构建时把 `/init` 符号链接本身替换成独立 wrapper 文件，保持 `/system/bin/init` 不变，使 Android `selinux_setup` / `second_stage` 使用原生链路。

关键证据：

- `run-logs/a14-clean-base/phase2-v3-phonegrade-20260712/v3probe5-create-result.json`
- `run-logs/a14-clean-base/phase2-v3-phonegrade-20260712/v3probe5-first-boot/health-auth.json`
- `run-logs/a14-clean-base/phase2-v3-phonegrade-20260712/v3probe5-first-boot/capabilities-auth.json`
- `run-logs/a14-clean-base/phase2-v3-phonegrade-20260712/v3probe5-first-boot/android-runtime.txt`
- `run-logs/a14-clean-base/phase2-v3-phonegrade-20260712/v3probe5-first-boot/snapshot.png`

## 事故与废弃方案

`v3probe4`/`v3probe5` 曾在 wrapper 中把宿主提供的 `/userdata.img` 以 loop/ext4 预挂载到 `/data`。Android 启动后又将数据盘以 `/dev/block/dm-0` / f2fs 挂载到 `/data`。

在 `v3probe5` 第一次 `/android/stop` 请求时：

- 请求连接被宿主中途断开；
- `192.168.2.125:8000` 与坑位 1-5 的 ADB/API 端口全部离线；
- 宿主仍间歇响应 ICMP，但控制面从约 01:02 离线到 11:37 恢复，时间窗约 10 小时 35 分。恢复后 8000/Docker 正常，坑位2-5 于 11:37:57 同时恢复运行，ADB/API 端口和 ADB device 状态均正常；`v3probe5` 为 `exited`。

这个时序不足以单独证明 loop 挂载必然导致宿主故障，但它是高风险且不必要的变量。因此：

- `v3probe5` 已证明可正常启动和使用为 data-only 工程探针；但在根因未澄清前不将它当作业务或多循环基线。
- wrapper 内的 loop/ext4 挂载实现已从当前源码删除；
- 数据盘完全交给 Android 原生 init/V3 宿主处理。

## 当前安全候选

当前未构建的 v6 源码只包含：

- 独立 `/init` wrapper 安装，不覆盖 `/system/bin/init`；
- 宿主 `syfToken` 仅传给鉴权 agent，不写入证据；
- Android 内部阶段参数原样透传；
- 无数据盘预挂载、无设备身份修改、无 RIL/GNSS 伪造。

本地编译与 Go 测试已通过。宿主当前已恢复，但新候选尚未重建或做 V3 验收。

## 后续的安全顺序

1. 只读确认坑位2-5原实例状态和坑位1所有历史实例状态；不自动启动任何历史实例。
2. 确认宿主启动原因和 Docker/控制面稳定；不立即做多循环。
3. 构建新 tag `v3probe6` 并静态校验 `/init` 为 wrapper、`/system/bin/init` 与 `/init.redroid` 哈希一致。
4. 在坑位1只启动一次，验收 Android/ADB/agent/截图/无 XHS/无 RIL，然后先由人工确认宿主健康。
5. 先做一次停机并观察宿主；只有宿主和坑位2-5均稳定才能继续冷启循环。
6. 即使 data-only V3 通过，也不安装或登录小红书；必须先获得授权 BSP/HAL/RIL/GNSS 或选用已审核的 phone-grade 底座。
