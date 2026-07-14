# 自建 Android 镜像测试方案

当前可复用操作手册已经整理到：

- `/Users/qian/Downloads/魔云腾/docs/XHS_SELFBUILT_PASS_RUNBOOK.md`

后续“导入自建 A16 基线、安装/校验小红书、预检环境、抓证据、排查发码/发布异常”，统一先看这份 runbook。本文件继续保留为问题分析和阶段计划。

## 当前结论

验证码发送失败的最高概率原因不是小红书版本，也不是接码平台先拒绝，而是自建纯 Redroid Android 16 环境缺少完整电话栈和移动网络订阅。

已确认失败环境特征：

- `ro.radio.noril=yes`
- 只有 `telephony.registry`，缺少 `phone/isub/isms/iphonesubinfo` 等电话服务
- `mPhoneCapability=null`
- `mDefaultPhoneId=-1`
- 默认网络是 `ETHERNET` 或不完整移动网络
- 小红书发码前没有进入完整业务链路

最高效路线是保留“我们自己的镜像 tag”，但底座必须保留官方 V3 的 Telephony/RIL/Radio/移动网络能力。

## 当前可用实例

- 宿主：`192.168.2.156`
- 坑位：`3`
- 实例：`codex-selfbuilt-a16-v3-slot3-smoke-131441`
- 镜像：`local/myt-dobox:selfbuilt-a16-official-v3-20260612000731`
- ADB：`192.168.2.156:30200`
- Android API：`http://192.168.2.156:30201`
- 投屏：scrcpy 窗口标题 `MYT selfbuilt A16 V3 slot3 30200`
- 小红书：已安装 `9.17.3`，包名 `com.xingin.xhs`

## 预检标准

每次进入小红书验证码测试前先跑：

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial 192.168.2.156:30200 \
  --require-xhs \
  --require-xhs-foreground
```

必须全部通过：

- ADB 在线
- Android 版本可读
- `ro.radio.noril` 不是 `yes/true`
- Radio HAL 和 `isub` 存在
- SIM/订阅已加载
- LTE/移动网络在服务中
- 默认网络是 `MOBILE/CELLULAR` 且 `VALIDATED`
- Android 网络时间可以主动刷新成功
- 小红书已安装并在前台

## 已验证结果

`192.168.2.156:30200` 基础通信预检通过：

- Android 16
- `ro.radio.noril=false`
- `hardware=qcom`
- `gsm.sim.state=LOADED`
- `activeDataSubId=1`
- `defaultDataSubId=1`
- `MOBILE[LTE]`
- `VALIDATED`
- 手动刷新网络时间后，`No network time available` 不再继续刷屏
- 小红书已安装并在前台

增强后的发布级环境预检曾失败：

- 默认网络虽然是 `MOBILE[LTE]` 且 `VALIDATED`，但曾显示 `UsePrivateDns: true`，抓包里有 `223.5.5.5:853` DoT 流量
- `/sys/devices/system/cpu/cpu*/cpufreq` 读数节点形态异常，`scaling_cur_freq`、`cpuinfo_max_freq`、`stats/time_in_state` 被系统识别成目录或缺失
- 小红书日志仍上传 `cpu_cur_freq=[0]`、`cpu_max_freq=[0]`、`cpu_temper=3.4028234E35`
- `/proc/net/xt_qtaguid/stats` 缺失，`QTagParser` 每秒报错；但对照可发码 V3 设备也缺该项，所以它降级为告警，不再作为硬失败门槛
- 当前 slot3 实例没有 `/system/bin/myt-a16-runtime-fix.sh`、`/system/etc/myt/cpufreq`、对应 init rc；只有 `/data/local/tmp/myt-v3-health-fix.sh`

2026-06-12 后补验证：

- 在当前 slot3 手动写入 `private_dns_mode=off` 并刷新移动数据后，`dumpsys connectivity` 中 `UsePrivateDns: true` 消失，增强预检的 `private_dns_disabled` 已通过。
- cpufreq 热修不适合在旧实例上反复尝试：当前 `/sys/devices/system/cpu` 是宿主侧 ext4 异常挂载，运行中目录枚举会出现 `Invalid argument`/空目录。新镜像里只保留启动早期、目标目录已存在时的保守兼容挂载。

## 2026-06-12 发布测试结论

当前 `selfbuilt-a16-official-v3-20260612000731` 镜像可以通过小红书验证码，但发布后消息页出现：

- `Account Risk Alert`

封控证据：

- 后补截图：`run-logs/xhs-selfbuilt-publish-audit/after-risk-screen-20260612_151708.png`
- 风险详情 XML：`run-logs/xhs-selfbuilt-publish-audit/risk-detail-20260612_152719/window-after-tap.xml`
- 明文提示：`We detected suspicious activity and suspended your account.`

本轮抓包/日志结论：

- 未命中 `198.18.0.0/15`
- 未命中 `10.8.0.1`
- 未见旧链路的 `tun/tun2proxy`
- 默认网络为 `MOBILE[LTE]` / `rmnet0` / `NOT_VPN`
- `modelportrait.xiaohongshu.com/api/model_portrait/model_score` 后补日志返回 `score=784, level=best`

所以这轮不能继续归因为 Fake-IP 或透明代理；也不能把本轮 `model_score` 当成 high 风险主因。更硬的本地异常是：

- 当前 V3 派生镜像没有带入完整 `myt-a16-runtime-fix.sh` 和 cpufreq 模板，只带了轻量网络时间脚本
- CPU/sysfs 形态异常导致小红书采集到 CPU 频率为 0、温度为异常占位值
- Private DNS/DoT 仍启用，网络形态与普通移动网络不一致
- 旧流量统计接口 `/proc/net/xt_qtaguid/stats` 缺失，XHS 进程持续报错
- 发布测试期间存在控制侧截图/读取流量，应在下一轮干净测试中只保留抓包、logcat、截图，不跑账号 profile/message center 拉取

已补的工程修复：

- `tools/xhs_android_env_preflight.py` 增加 `network_time_available`
- `tools/xhs_android_env_preflight.py` 增加发布级检查：Private DNS/DoT、cpufreq 文件形态、`xt_qtaguid`、近期环境日志
- `tools/xhs_android_env_preflight.py` 将 `xt_qtaguid` 降级为告警项；对照设备也缺该路径，不能用它单独否定自建镜像
- `selfbuilt-myt-image/Dockerfile.a16-official-v3-derivative` 增加 `/usr/local/bin` V3 entrypoint/supervisor，避免只 `COPY /system` 后被 Android 实际分区遮挡
- `myt-v3-runtime-fix.sh` 会在启动后循环关闭 Private DNS/DoT、刷新网络时间，并在安全条件下修正 cpufreq 目录形态
- `myt-v3-health-fix.sh` 作为 `/system` 可见时的 fallback，会在 framework/boot_completed/late 阶段主动刷新 Android 网络时间并关闭 Private DNS

## 下一步复测

需要在有 Docker 的魔云腾宿主或 ARM 构建机上重新构建一个新 tag，然后用干净实例复测。不要用已经出现 `Account Risk Alert` 的当前账号判断新镜像效果。

复测前必须先让增强预检通过：

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial 192.168.2.156:30200 \
  --require-xhs
```

当前最高优先级不是继续发布，而是修镜像产物一致性：

1. 用新的 V3 派生镜像 tag 复测；不要复用 `selfbuilt-a16-official-v3-20260612000731`，它的构建日志没有 `COPY` 步。
2. 先解决 Private DNS/DoT、cpufreq/sysfs 两个硬失败；`xt_qtaguid` 只记录告警。
3. 新镜像预检通过后，再用干净账号/干净流程抓包验证。
