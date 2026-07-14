# 自建镜像小红书测试复用手册

这份文档记录当前已经跑通的自建 Android 16 V3 基线、环境要求、导入/创建步骤和每次测试前的验收方法。这里的“通过”只指在授权测试环境中完成小红书发码/登录/发布烟测；不用于账号身份绕控、设备标识伪造或规避平台规则。

## 当前推荐基线

优先使用已经验证过的 A16 V3 自建基线，不再使用纯 Redroid/no-RIL 底座。

### 2026-06-18 深度云机门槛更新

2026-06-14 的 slot3 成功发布基线现在主要当历史对照和回归样本，不能单独当作 `deep-base-clean` 或镜像自愈证明。2026-06-18 对 `192.168.2.125` 坑位 1-5 做了只读深度预检，当时的运行环境没有通过可复用底座门槛；旧 slot3 虽然严格 XHS 权限/推送检查可以为绿，但底座仍存在位置、虚拟化标记、分区一致性、telephony、modem、HWC/gralloc 等深层风险。已有发布窗口成功证据的样本仍可记录为 `business-normal/publish-proven`，strict/deep 红项只作为 `deep-base-risk` caveat。

以后判断“自建镜像/云机底座是否可复用”，必须使用严格可复用门槛：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 tools/xhs_android_env_preflight.py \
  --serial 192.168.2.125:目标ADB端口 \
  --require-xhs \
  --read-only \
  --strict-reusable \
  --expected-location-lat 31.2989 \
  --expected-location-lon 120.5853 \
  --expected-location-radius-km 150 \
  --json
```

这个门槛会把以下深度项从告警升为硬失败：Android 位置与目标城市一致、`ro.boot.dobox_*`/hypervisor 标记不泄漏、system/vendor/boot/dlkm 分区 release/sdk/tags 一致、telephony cell 信息不使用占位值、移动网络 subId 一致、CPU sysfs 不靠 `/data` overmount、runtime fix 内嵌或 staged、WebView 初始化正常、modem activity 不全零 UNKNOWN、HWC/gralloc 不连续异常。它用于判定 `deep-base-clean` 和长期复用风险；失败不自动推翻已有发布窗口成功证据。

### 2026-06-14 固定发布复用基线

以后需要复用“这次发笔记成功的版本”时，默认使用这一套，除非后面有新的成功基线明确替换它。

- 宿主：`192.168.2.125`
- 坑位：`3`
- 实例：`codex-125-sm-f7660-xhs-pass-slot3-132720`
- 状态：`running`
- Android 类型：`V3`
- 机型：`SM-F7660_16`
- 镜像：`registry.cn-guangzhou.aliyuncs.com/mytos/dobox:selfbuilt-a16-xhs-pass-xhsapp-latest`
- 运行 IP：`10.6.157.3`
- ADB：`192.168.2.125:30200`
- API：`http://192.168.2.125:30201`
- 投屏端口：`30203`
- 分辨率：`1080x2340`，dpi `480`，fps `24`
- 小红书：`9.33.4 / 9334801`
- 结果：用户确认发笔记成功。

固定备份包：

- 当前机器可读指针：`/Users/qian/Downloads/魔云腾/configs/xhs_publish_reuse_current.json`
- 备份包：`/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/fixed-publish-slot3-20260614/all_clouds_20260614_144057/codex-125-sm-f7660-xhs-pass-slot3-132720-2026061414-KKZ7Cq.tar.gz`
- manifest：`/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/fixed-publish-slot3-20260614/all_clouds_20260614_144057/manifest.json`
- 大小：`1533172468` bytes，约 `1.43GB`
- sha256：`9f5ea94753362874d6a21fed6675f3686dd678caa184fb779fe44a5824f2d521`
- 说明：导出备份后已重新启动原 slot3 成功实例，当前仍作为发布复用基线使用。

证据目录：

- 抓包与 logcat：`/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot3_register_to_publish_20260614_135454/slot3_register_to_publish_20260614_135454`
- 分析报告：`/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot3_register_to_publish_20260614_135454/analysis/analysis_report.md`
- 分析 JSON：`/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot3_register_to_publish_20260614_135454/analysis/analysis_summary.json`
- 发布后预检：`/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot3_register_to_publish_20260614_135454/preflight_after_success.json`

本次固定结论：

- 发布窗口硬网络标记为 0：`198.18/15=0`、`10.8.0.1=0`、DoT `853=0`。
- 发布域名齐全：`upload.rnote.com=3`、`mediacloud.xiaohongshu.com=12`、`modelportrait.xiaohongshu.com=7`、`s4.xiaohongshu.com=64`。
- JPush/EasyMessage 只作为上下文告警：`7004=0`、`5226=0`，`19000=27` 单独出现不判死。
- 发布后预检关键项通过：ADB、Android 16、Samsung `SM-F7660`、SIM/订阅、Radio HAL/LTE、`MOBILE[LTE] / rmnet0 / VALIDATED`、Private DNS off、网络时间、小红书安装。
- 发布后预检仍有两个非发布阻断项：`cpufreq_regular_files=false`、`xt_qtaguid_stats_available=false`。前者继续优化，后者只当告警。
- 2026-06-18 更新：这套样本没有通过严格可复用深度门槛，不能作为 `deep-base-clean` 或镜像自愈的最终证明；它的历史发布窗口仍可作为 `business-normal/publish-proven` 对照样本，并附 deep-base-risk caveat。

复用规则：

1. 用户说“用上次成功发笔记的版本”时，默认指这套 `192.168.2.125 slot3`。
2. 自动化优先读取 `configs/xhs_publish_reuse_current.json`，不要从旧样本标题或历史 slot 猜测。
3. 不要用 slot2 做成功证据；slot2 仍保持隔离。
4. 这里的“slot5 淘汰”只指 2026-06-14 的旧 idle 样本，不适用于 2026-06-21 新成功实例 `codex-a16-25019-best-slot5-005101`；新 slot5 A16/25019 以其发布窗口证据和整机备份手册为准。
5. 如果要重建同款环境，使用相同镜像、机型、分辨率、dpi、fps 和 DNS，再跑预检和发布窗口抓包。
6. 发布成功后如果要评论，先等待 30-60 秒，从个人页重新打开笔记并等待评论区加载完成，再发评论；这属于评论模块稳定性规则，不影响本次发布基线成立。

### 成功基线做对了什么

2026-06-12 通过样本不是靠纯 Redroid 修补出来的，而是保留了魔云腾官方 V3 电话/移动网络底座，只叠加很小的自建层：

- 保留官方 V3 的 RIL、Radio HAL、SIM、订阅、LTE 和 `rmnet0` 默认网络。
- 保持 `ro.radio.noril=false`。
- 启动后持续关闭 Android Private DNS / DoT，并必要时刷新移动数据。
- 启动后刷新 Android 网络时间。
- 在可安全挂载的情况下补 cpufreq 可读性。
- 创建云机时固定 DNS `223.5.5.5`，使用 `1080x2340 / dpi480 / fps24`。
- 小红书固定为 `9.33.4 / 9334801`，通过 ADB 安装或整机模板备份复用。
- 发布前后都跑 `tools/xhs_android_env_preflight.py --require-xhs --json`；镜像/云机底座复用验收还必须加 `--strict-reusable` 和目标城市位置门槛。
- 抓包确认没有 `198.18.0.0/15` Fake-IP、没有 `10.8.0.1 <-> 198.18.x.x`、没有 DoT `:853`。

### 已验证镜像

- 稳定 tag：`local/myt-dobox:selfbuilt-a16-xhs-pass-latest`
- 日期 tag：`local/myt-dobox:selfbuilt-a16-xhs-pass-20260612`
- 镜像 ID：`sha256:1aeb517e7bcc7bb6955726723f45a3ffd7bb9f1c59673d671d44d548d1a7182c`
- 镜像包：`/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/pass-20260612/selfbuilt-a16-xhs-pass-latest.tar`
- sha256：`dd88e7b29f4b316df9b8e51551e7e4982d9354430a5ebb0c42e14e4fa84e3926`

这类包是“系统镜像包”，适合在目标宿主上 `docker load` 后用 `imageUrl` 创建云机。

### 已安装小红书的整机备份

- 备份包：`/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/xhsapp-20260612/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs.tar.gz`
- sha256：`cad9b6e7085fadd0d54bca9794b992d8bb912414d2739794363b62dd0a8f7e6d`
- 小红书版本：`9.33.4`
- versionCode：`9334801`
- APK：`/Users/qian/Downloads/魔云腾/selfbuilt-myt-image/preload-apks/Xiaohongshu-9.33.4-9334801.apk`
- APK sha256：`4cdb0f70db42f51a4569fe8f64436c9908b17c9d591dd02b33f558de2ce215d6`

这类包是“整机备份包”，适合直接导入云机。以后想快速复用小红书已安装状态，优先用这个。

### 当前推荐 25019PNF3C_16 直导包

这是 2026-06-13 按 2026-06-12 最早发笔记成功路径重新整理出的当前首选包。它使用 `25019PNF3C_16`，不是三星机型；小红书已经安装在整机备份里。

- 源实例：`codex-25019v23-xhs-pass-slot2-230131`
- 源宿主：`192.168.2.125`
- 源坑位：`2`
- 源 ADB：`192.168.2.125:30100`
- 机型：`25019PNF3C_16`
- Android：`16`
- 小红书：`9.33.4 / 9334801`
- CNB 底座镜像：`docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-base-25019-20260613`
- 镜像 manifest digest：`sha256:c5ec7c2c77169faa5c0f6a2a137f35bc26c9246146daaef126ef17cc02e9c888`
- 原始整机备份包：`/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/25019-xhs-pass/all_clouds_20260613_230455/codex-25019v23-xhs-pass-slot2-230131-2026061323-yEknsT.tar.gz`
- 原始包 sha256：`ba1363a3d3dd214803f7b20c2bb4bb983edc40b275afcc9b800bf7a2336ef7b0`
- 可直导备份包：`/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/25019-xhs-pass/importable-20260613/codex-25019v23-xhs-pass-slot2-230131-2026061323-yEknsT-cnb-importable.tar.gz`
- 可直导包 sha256：`11db7bb47fd135a20cc47b7b847375547a510c401b841ae4b3f31547afb4b36a`
- 源机全绿预检：`/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/25019-slot2-clean-20260613_230431/preflight.json`
- 直导验证实例：`codex-25019-xhs-pass-import-slot1-231341`
- 直导验证报告：`/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/manual-imports/20260613_231343_codex-25019-xhs-pass-import-slot1-231341/report.json`
- 导入后健康修复全绿预检：`/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/25019-import-slot1-fixed-20260613_231618/preflight_after_import_fix.json`

直导包已在 `192.168.2.125` 坑位 1 验证成功。导入后小红书、25019 机型、LTE/rmnet0、Private DNS、网络时间都能保留；CPU 频率兼容树是运行时挂载，导入或重启后需要再执行一次健康修复。

以后最快复用：

```bash
cd "/Users/qian/Downloads/魔云腾"
HOST_API_URL="http://192.168.2.125:8000" \
TARGET_INDEX=1 \
TARGET_CLOUD_NAME="xhs-25019-pass-slot1" \
selfbuilt-myt-image/scripts/import_25019_xhs_pass_backup.sh
```

坑位 2-5 只改 `TARGET_INDEX` 和 `TARGET_CLOUD_NAME`。脚本会自动导入备份、拉取/确认 CNB 镜像、执行导入后健康修复，并保存预检 JSON。

### 旧三星直导包

这是 2026-06-13 已经在 `192.168.2.125` 坑位 2 验证成功的推荐包。它和上面的原始整机备份不同：备份内的 `myt.json -> config.Image` 已经指向 CNB 上真实可拉取的镜像，所以目标宿主可以先拉镜像再导入。

- CNB 镜像：`docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-xhsapp-20260613`
- 镜像 manifest digest：`sha256:d2d2f5aac7553402ce0a9e4b39e979667c51753c940aa7d78f4dbb21c1df012d`
- 可直导备份包：`/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/xhsapp-20260613/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-cnb-importable-20260613.tar.gz`
- 备份包 sha256：`607f01346e6f4e4134481a307dcbdb860889db0ce75bad043ddf3ca7aab58d95`
- 小红书版本：`9.33.4 / 9334801`
- 已验证导入目标：`192.168.2.125` 坑位 2
- 已验证实例：`codex-xhs-cnb-importable-slot2-183325`

这个包保留作三星路径对照。当前首选仍是上面的 `25019PNF3C_16` 直导包。

### 可复现证据

- 通过证据目录：`/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot3_selfbuilt_publish_20260612_212139`
- 测试结果：验证码/登录/发布烟测通过
- 网络形态：`MOBILE[LTE] / rmnet0 / VALIDATED`
- Fake-IP 命中：`198.18.x.x = 0`
- 透明代理标记：`10.8.0.1 = 0`
- DoT 命中：`:853 = 0`
- 发布窗口 JPush/EasyMessage 强连接命中：`7004 = 0`、`5226 = 0`；少量 `19000` 单独出现不判死
- 画像接口结果：`modelportrait` 返回 `score=784, level=best`

## 必须满足的环境要求

每次测试前先看这些要求，不满足就不要继续发码或发布。

1. 系统底座必须是保留 V3 电话/移动网络能力的自建基线。
2. `ro.radio.noril` 必须不是 `yes/true`。
3. `phone`、`isub`、`isms`、`iphonesubinfo`、Radio HAL 等电话服务必须存在。
4. SIM/订阅必须加载，`activeDataSubId` 和 `defaultDataSubId` 不能是 `-1`。
5. 默认网络必须是 `MOBILE/CELLULAR`，接口形态类似 `rmnet0`，状态必须 `VALIDATED`，不能是 `PARTIAL_CONNECTIVITY`。
6. Android Private DNS / DoT 必须关闭，避免出现 `:853` 私有 DNS 流量。
7. DNS 解析不能走 Fake-IP，抓包里不应出现 `198.18.0.0/15`。
8. 不应走全局透明代理/TUN 痕迹，抓包里不应出现 `10.8.0.1 <-> 198.18.x.x` 这类主链路。
9. Android 网络时间必须能刷新成功，不能持续出现 `No network time available`。
10. CPU 频率节点必须是真正的 regular file 且可读非零值；目录伪装文件会让本地预检误判，App 侧仍可能读成 `cpu_cur_freq=[0]`、`cpu_max_freq=[0]`、异常温度占位值。
11. 小红书必须安装并能正常拉起，当前推荐版本为 `9.33.4 / 9334801`。
12. 测试只用授权测试账号和测试坑位；不要用已经出现风控/封禁状态的账号判断新镜像。
13. 发布窗口抓包必须用 `tools/xhs_ctf_audit.py analyze --mode publish-window` 通过综合 verdict：硬网络标记为 0，发布链路域名齐全，并且不能出现 `EasyMessage/JPush/SIS/getui/gepush/apppush/config/pulse/status -> 19000 -> 7004/5226` 的注册刷新簇。若唯一告警是 `jpush_context_only`，且 `7004=0`、`5226=0`、硬网络标记为 0、发布域名齐全，可作为非致命通过记录。
14. 严格可复用门槛必须通过位置、虚拟化标记、分区一致性、telephony cell、modem activity、HWC/gralloc、WebView 和 runtime fixer 内嵌检查；普通 `ok=true` 只说明基础发布前预检通过，不等于云机底座正常。

说明：历史通过样本里也出现过 CPU 画像字段为 0/占位温度，但 `modelportrait` 返回 `score=784, level=best`，且发布 smoke test 通过。因此 CPU 字段异常不是单独判死的证据；真正发布验收优先看账号状态、公开笔记是否落地、`modelportrait` 返回等级、Fake-IP/TUN/DNS/网络时间这些硬证据。

### 2026-06-14 slot5 新账号隔离复盘

slot5 这次运行态显示为 Xiaomi / `25019PNF3C`、并使用新的 IMEI/设备资料，是为了新账号隔离而主动切换，不作为异常根因。

本次异常证据目录：

- 抓包目录：`/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot5_imported_now_20260614_20260614_174356`
- 分析报告：`/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot5_imported_now_20260614_20260614_174356/analysis/analysis_report.md`
- 关键 logcat：`17:44:20` 请求 `modelportrait.xiaohongshu.com/api/model_portrait/model_score`，`17:44:30` 返回 `UnknownHostException`。
- 关键 pcap：`17:44:20` 和 `17:44:25` 向 `223.5.5.5` 查询 `modelportrait.xiaohongshu.com`，在 App 超时前没有对应 DNS 应答。
- 同一窗口系统持续打印 `No network time available`，说明导入/切换后的网络时间源也没有稳定。
- 硬网络标记仍干净：`198.18/15=0`、`10.8.0.1=0`、DoT `853=0`、`7004=0`、`5226=0`。
- 本次抓包缺少 `upload.rnote.com`、`s4.xiaohongshu.com`，更像登录/评论窗口，不是完整发布上传窗口。

结论：slot5 当时不正常的最强证据是 DNS/网络时间在动作开始前没有稳定，导致小红书核心画像域名解析失败；不是 Xiaomi / `25019PNF3C` 或新 IMEI 本身导致。

后续复用 slot5 或其它坑位时，导入整机备份、切机型、切 IMEI 或一键新设备之后，先执行运行态健康修复，再跑严格预检。只有同时满足以下硬门槛才进入注册、登录、评论或发布：

1. `mobile_network_validated=true`
2. `private_dns_disabled=true`
3. `network_time_available=true`
4. `critical_xhs_domains_resolve=true`
5. 小红书仍是 `9.33.4 / 9334801`
6. 抓包硬标记仍为 0：`198.18/15`、`10.8.0.1`、`:853`、`7004`、`5226`

`cpufreq`、`xt_qtaguid`、少量 `19000` 单独出现只作为告警；除非它们和失败窗口的接口异常、画像低分、DNS/时间失败一起出现，否则不单独判死。

## 不能再走的失败路径

- 不要用纯 Redroid/no-RIL 底座做小红书发码测试。
- 不要把 `ETHERNET eth0` 默认网络当成合格环境。
- 不要用旧的 `local/myt-dobox:selfbuilt-a16-official-v3-latest` 当通过基线；它曾指向旧 init-wrapper 实验。
- 不要在坑位 6/7/8 上做关键判断；当前复用优先用 1-5。
- 不要跳过预检直接发码/发布。
- 不要把 APK 直接塞进 Docker 镜像的 `/product/app` 期待 Android 自动扫描；这个运行时会被动态分区遮挡。要么整机备份导入，要么 ADB 安装。

### 2026-06-13 192.168.2.125 坑位 2 状态

slot2 已重新导入并验证为当前推荐的 CNB 自建包，可以作为后续复用样本。

- 实例：`codex-xhs-cnb-importable-slot2-183325`
- 状态：`running`
- 镜像：`docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-xhsapp-20260613`
- 机型：`SM-F7660_16`
- Android：`16`
- ADB：`192.168.2.125:30100`
- API：`http://192.168.2.125:30101`
- 投屏端口：`30103`
- 小红书：`9.33.4 / 9334801`
- 导入报告：`/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/manual-imports/20260613_183326_codex-xhs-cnb-importable-slot2-183325/report.json`

现场预检结论：电话栈、SIM/订阅、LTE/rmnet0 默认网络、网络时间、小红书安装均通过。`private_dns_disabled` 和 `cpufreq_regular_files` 仍会在严格预检里报红，其中 Private DNS 是 connectivity dump 里仍显示 `UsePrivateDns: true`，CPU 是 `cpu1-cpu6` 缺少 cpufreq 节点；这两项目前记录为待优化/观察项，不作为这次导入包不可用的判定依据。

### 2026-06-13 25019PNF3C_16 修复验证

按最早发布跑通机型回到 `25019PNF3C_16` 后，在 `192.168.2.125` slot5 做了运行时修复验证：

- 实例：`codex-125-xhsapp-25019-slot5-132339`
- ADB：`192.168.2.125:30400`
- 机型：`Xiaomi 15 Ultra / 25019PNF3C`
- 小红书：`9.33.4 / 9334801`
- 全绿预检：`/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/25019-slot5-fixed-20260613_194649/preflight.json`

修复点：

- Private DNS：写入 `private_dns_mode=off`，刷新移动数据后 `UsePrivateDns: true` 消失。
- CPU 频率：启用 `myt-v3-runtime-fix.sh` 的 cpufreq 兼容树后，`cpu0-cpu7` 均能读到 `scaling_cur_freq`、`cpuinfo_max_freq`、`stats/time_in_state`。
- 预检脚本：网络时间先读取已有 `NtpTrustedTime` 成功结果，再做强制刷新，避免单次 `force_refresh` 卡住导致误判。

固化点：

- `selfbuilt-myt-image/Dockerfile.a16-xhsapp` 必须复制 `myt-v3-runtime-fix.sh`、`myt-v3-health-fix.sh` 和 init rc，并显式使用 `myt-v3-entrypoint.sh`。
- `myt-v3-runtime-fix.sh` 默认启用 whole-tree cpufreq 兼容挂载；如需禁用，可在运行时设置 `persist.myt.cpufreq_whole_tree=0`。

## 直接导入整机备份

推荐用于快速得到“已经安装小红书”的云机。

### 2026-06-13 直导测试结论

在 `192.168.2.125` 做过直导测试，结论已复测确认。slot5 曾用于上一轮测试；本轮为了不影响 1-5 已运行的成功基线，使用空闲 slot6 只验证导入机制，slot6 测完仍为空。

- 原始备份包：失败，`myt.json` 里 `Image=local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-latest`，导入器会去 Docker Hub 拉 `local/myt-dobox`，报 `registry-1.docker.io/v2/ context deadline exceeded`。
- `registry` 变体：失败，`Image=registry.cn-guangzhou.aliyuncs.com/mytos/dobox:selfbuilt-a16-xhs-pass-xhsapp-latest`，远端 tag 不存在，报 `manifest unknown`。
- `imageid` 变体：失败，导入器仍会走远端解析，不接受 `sha256:...` 作为免拉取依据，仍然访问 Docker Hub 并超时。

结论：目标宿主的 `POST /android/import` 会上传整机包，但恢复容器时必须能从远端 registry 拉到 `myt.json -> config.Image` 指向的镜像。仅目标宿主本地已有 image tag 或 image id 还不够。

因此，最简单、最稳的整机备份复用方式是：

1. 先把镜像包推到 CNB 或其它目标宿主可拉取的镜像仓库。
2. 用 `selfbuilt-myt-image/scripts/patch_backup_image.sh` 生成一个 `Image` 指向该仓库 tag 的导入专用备份包。
3. 用 `import_cloud_from_backup.py` 导入这个新备份包。

如果只是在已经有本地镜像的同一台宿主上复用，最快方法不是整机备份导入，而是直接从本地镜像 tag 创建云机：

- 有小红书的镜像：`local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-latest`
- 无小红书的系统底座：`local/myt-dobox:selfbuilt-a16-xhs-pass-latest`

跨宿主或需要“备份包直接导入”时，必须先把镜像推到真实可拉取的 registry，再 patch 备份包里的 `config.Image`。

当前已经验证过的不可行捷径：

- 只把 `Image` 改成 `sha256:...`：失败，导入器仍尝试远端解析。
- 只把 `Image` 改成裸镜像 ID：失败，Docker 拒绝 64 位 hex 作为仓库名。
- 只把 `Image` 改成官方 A16 底座：失败，宿主返回 `此镜像在本地不存在`，且底座不等价于自建 xhsapp 镜像。
- 目标宿主本地已有 `local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-latest` 仍不够；`/android/import` 恢复阶段不会按这个 local tag 免拉远端。

### 让备份包真正可用的最短流程

如果在魔云腾盒子上执行，优先用盒子本地已有镜像推送，避免上传 3GB 镜像 tar：

```bash
cd "/Users/qian/Downloads/魔云腾"
REMOTE_IMAGE="docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-xhsapp-20260612" \
CNB_TOKEN="你的CNB访问令牌" \
selfbuilt-myt-image/scripts/push_loaded_xhs_image_to_registry.sh
```

如果在本机执行，确保 Docker daemon 已启动并已经能 `docker login`，然后一键加载镜像包、推送、生成可导入备份包：

```bash
cd "/Users/qian/Downloads/魔云腾"
REMOTE_IMAGE="docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-xhsapp-20260612" \
CNB_TOKEN="你的CNB访问令牌" \
selfbuilt-myt-image/scripts/make_importable_xhs_backup.sh
```

如果 Docker daemon 不可用，但已有镜像 tar，可以不启动 Docker，直接用归档推送再生成导入包：

```bash
cd "/Users/qian/Downloads/魔云腾"
REMOTE_IMAGE="docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-xhsapp-20260612" \
CNB_TOKEN="你的CNB访问令牌" \
PUSH_MODE=archive \
selfbuilt-myt-image/scripts/make_importable_xhs_backup.sh
```

如果镜像已经提前推送好了，只生成导入包：

```bash
cd "/Users/qian/Downloads/魔云腾"
PUSH_IMAGE=0 \
REMOTE_IMAGE="docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-xhsapp-20260612" \
selfbuilt-myt-image/scripts/make_importable_xhs_backup.sh
```

生成的 `codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-importable.tar.gz` 才是可跨宿主导入的整机备份包。

生成导入专用备份包：

```bash
cd "/Users/qian/Downloads/魔云腾"
selfbuilt-myt-image/scripts/patch_backup_image.sh \
  /Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/xhsapp-20260612/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs.tar.gz \
  docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-xhsapp-20260612 \
  /Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/xhsapp-20260613/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-cnb.tar.gz
```

### 导入到 192.168.2.125 的坑位 1-5

先逐个检查目标坑位没有 running 云机：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 moyunteng_v3_cloud_manager.py --host-api-url http://192.168.2.125:8000 list --index 1
python3 moyunteng_v3_cloud_manager.py --host-api-url http://192.168.2.125:8000 list --index 2
python3 moyunteng_v3_cloud_manager.py --host-api-url http://192.168.2.125:8000 list --index 3
python3 moyunteng_v3_cloud_manager.py --host-api-url http://192.168.2.125:8000 list --index 4
python3 moyunteng_v3_cloud_manager.py --host-api-url http://192.168.2.125:8000 list --index 5
```

确认空闲后再逐个导入。当前推荐直接使用 25019 的一键脚本：

```bash
cd "/Users/qian/Downloads/魔云腾"
HOST_API_URL="http://192.168.2.125:8000" \
TARGET_INDEX=1 \
TARGET_CLOUD_NAME="xhs-25019-pass-slot1" \
selfbuilt-myt-image/scripts/import_25019_xhs_pass_backup.sh
```

坑位 2-5 只改 `TARGET_CLOUD_NAME` 和 `TARGET_INDEX`。建议一台导入完成并预检通过后，再导入下一台。

注意：`BACKUP` 必须是已经 patch 到真实可拉镜像地址的备份包；原始 `local/myt-dobox:...` 备份包在 `192.168.2.125` 上直导会触发 Docker Hub 拉取并失败。

## 从镜像创建云机

适合目标宿主已经有 `local/myt-dobox:selfbuilt-a16-xhs-pass-latest` 这个本地镜像 tag 的情况。

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 moyunteng_v3_cloud_manager.py \
  --host-api-url http://192.168.2.125:8000 \
  create xhs-selfbuilt-a16-pass-slot1 local/myt-dobox:selfbuilt-a16-xhs-pass-latest \
  --index 1 \
  --local-model SM-F7660_16 \
  --dns 223.5.5.5 \
  --width 1080 \
  --height 2340 \
  --dpi 480 \
  --fps 24
```

如果目标宿主没有这个 tag，先把镜像包传到目标宿主并 `docker load`，或者把镜像推到目标宿主能拉取的私有仓库后再创建。

### 按官方 CNB 仓库方式分发镜像

魔云腾官方文档 `https://dev.moyunteng.com/docs/MYTOS/docker-img` 讲的是这一条路线：把 `.tar` 格式 Docker 镜像包加载到 Docker，重新打 tag，然后推送到 CNB 公有云镜像仓库。适用于“镜像包”分发，不适用于“整机备份包”。

在有镜像包的机器或魔云腾盒子上执行：

```bash
cd "/Users/qian/Downloads/魔云腾"
IMAGE_TAR="/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/pass-20260612/selfbuilt-a16-xhs-pass-latest.tar"

docker load -i "$IMAGE_TAR"
docker tag local/myt-dobox:selfbuilt-a16-xhs-pass-latest docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-20260612
docker login -u 你的CNB令牌用户名 docker.cnb.cool
docker push docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-20260612
```

如果只有 tar 且 Docker daemon 不可用，可以走 Python 归档推送：

```bash
cd "/Users/qian/Downloads/魔云腾"
CNB_TOKEN="你的CNB访问令牌" \
python3 selfbuilt-myt-image/scripts/push_oci_archive_to_registry.py \
  --archive /Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/pass-20260612/selfbuilt-a16-xhs-pass-latest.tar \
  --image docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-20260612
```

推送成功后，创建云机时把 `image_url` 换成 CNB tag：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 moyunteng_v3_cloud_manager.py \
  --host-api-url http://192.168.2.125:8000 \
  create xhs-selfbuilt-a16-pass-slot1 docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-20260612 \
  --index 1 \
  --local-model SM-F7660_16 \
  --dns 223.5.5.5 \
  --width 1080 \
  --height 2340 \
  --dpi 480 \
  --fps 24
```

如果目标是“新云机一启动就已经有小红书”，仍然优先用上面的整机备份包导入；镜像仓库方式创建出来的是系统底座，必要时还要再安装小红书 APK。

## 安装或校验小红书

如果走整机备份导入，通常已经内置小红书；仍然要验证版本：

```bash
adb connect 192.168.2.125:目标ADB端口
adb -s 192.168.2.125:目标ADB端口 shell pm path com.xingin.xhs
adb -s 192.168.2.125:目标ADB端口 shell dumpsys package com.xingin.xhs | grep -E "versionName|versionCode" | head
```

如果是从纯镜像创建的新云机，安装内置 APK：

```bash
cd "/Users/qian/Downloads/魔云腾"
ADB_SERVER_PORT=5038 selfbuilt-myt-image/scripts/install_preloaded_xhs.sh 192.168.2.125:目标ADB端口
```

## 每次测试前预检

目标 ADB 端口以云机列表里 `5555/tcp` 的 HostPort 为准。

普通注册/发布前预检：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 tools/xhs_android_env_preflight.py \
  --serial 192.168.2.125:目标ADB端口 \
  --require-xhs \
  --json
```

镜像/整机备份/云机底座可复用验收：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 tools/xhs_android_env_preflight.py \
  --serial 192.168.2.125:目标ADB端口 \
  --require-xhs \
  --read-only \
  --strict-reusable \
  --expected-location-lat 31.2989 \
  --expected-location-lon 120.5853 \
  --expected-location-radius-km 150 \
  --json
```

Q14 / `CQR14-V3-ALL-v1.15.0` 镜像候选优先用一键 runner 复验。它会等待 ADB 和 Android framework 就绪，使用镜像内已 staging 的 `/dev/myt-v3-runtime/myt-v3-runtime-fix.sh` 走 `su -c` 等价 shell 跑一次，并强制保持 Q14 安全 CPU 策略：`persist.myt.cpufreq_profile=0`、`persist.myt.cpufreq_whole_tree=0`、`MYT_DISABLE_CPUFREQ_WHOLE_TREE=1`。随后它会保存严格可复用预检 JSON 和失败项汇总：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 tools/xhs_q14_reusable_env_runner.py \
  --serial 192.168.2.125:30000
```

如果当前候选已经安装小红书，需要把 XHS 也纳入门禁：

```bash
python3 tools/xhs_q14_reusable_env_runner.py \
  --serial 192.168.2.125:30000 \
  --require-xhs
```

runner 只证明包装层和底座门禁，不做注册、不做发布、不替代 fresh-account publish proof。`runner_summary.json` 里的 `strict_reusable_ok=false` 或 `deep_base_required_failures` 表示仍有 `deep-base-risk`，不能称为 `deep-base-clean`；但它不评价 `business-normal/publish-proven`，不能单独否定已有发布窗口成功链路。

必须通过的项目：

- `adb_device`
- `android_version`
- `radio_not_disabled`
- `telephony_services`
- `active_subscription`
- `radio_in_service`
- `mobile_network_validated`
- `recent_environment_log_clean`
- `network_time_available`
- `xhs_installed`
- 严格可复用验收时还必须通过所有 deep cloud-phone gate 项，不能只看基础 XHS 权限/网络项目。

`xt_qtaguid_stats_available` 目前只当告警项；对照可发码 V3 设备也可能缺这个路径。

## 抓证据方式

每轮测试至少保存：

- 预检 JSON：发码前一次、发布后一次。
- 抓包：确认 DNS 没有 Fake-IP，业务域名解析到真实公网/CDN IP。
- 抓包分析：发布窗口用 `tools/xhs_ctf_audit.py analyze --mode publish-window` 生成 `analysis_summary.json` 和 `analysis_report.md`。优先看综合 `verdict.status`；若只有 `jpush_context_only` 且 `7004/5226=0`，按非致命告警归档。
- logcat：保留 `modelportrait`、网络、RKPD/keystore、电话栈相关日志。
- 截图：发码成功页、发布完成页、消息页状态。

如果出现异常，先归档证据目录，再清理/重建环境，不要在同一异常账号上反复判断镜像。

## 失败时优先排查

### 验证码发送失败

优先看电话栈和默认网络：

- `ro.radio.noril=yes`
- `mDefaultPhoneId=-1`
- `mDefaultSubId=-1`
- 默认网络是 `ETHERNET`
- `PARTIAL_CONNECTIVITY`

出现这些就是底座不合格，先换回 A16 V3 pass 基线或整机备份包。

### 发布后异常

先分清是内容结果、账号状态还是环境问题。环境侧优先看：

- 普通预检是否仍为 `ok=true`，以及严格可复用门槛是否通过；普通预检绿不代表云机底座正常
- DNS 是否出现 `198.18.x.x`
- 是否出现 `10.8.0.1 <-> 198.18.x.x`
- 发布窗口是否出现 `easytomessage.com`、`sis-ipv6.jpush.cn`、`sis.jpush.io`、`s.jpush.cn` 后接 `7004/5226` 的 JPush/EasyMessage 注册刷新簇
- `modelportrait` 是否返回非通过等级
- logcat 是否重新出现网络时间不可用、DNS 失败、RKPD/keystore 大量失败
- CPU 画像字段为 0 时继续记录并优化，但若 `modelportrait` 仍返回 `best`，不要把它单独当作封控主因

### 投屏/ADB 看不到

先查云机状态和端口，再连接 ADB：

```bash
python3 moyunteng_v3_cloud_manager.py --host-api-url http://192.168.2.125:8000 list --index 目标坑位
adb connect 192.168.2.125:目标ADB端口
```

确认 ADB 正常后再开投屏，不要用浏览器页面判断设备是否活着。

## 维护规则

- 新的通过基线必须记录镜像 tag、镜像 ID、备份包路径、sha256、宿主、坑位、ADB 端口和证据目录。
- 每次替换小红书 APK，必须记录版本名、versionCode 和 APK sha256。
- 整机备份包和镜像包都保留，不覆盖旧包。
- 成功路径更新后，同步更新：
  - `docs/XHS_SELFBUILT_PASS_RUNBOOK.md`
  - `selfbuilt-myt-image/docs/XHS_PASS_BASELINE_20260612.md`
  - `selfbuilt-myt-image/docs/XHSAPP_PACKAGE_20260612.md`
