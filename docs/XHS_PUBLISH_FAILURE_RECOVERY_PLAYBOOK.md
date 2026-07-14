# 小红书发布异常恢复手册

固定时间：2026-06-21

这份手册用于以后遇到类似“小红书发布失败、发布后异常、账号风险、发布窗口没有正常链路、环境疑似被识别”的情况。处理目标不是猜原因，而是按证据把问题拆成三类：发布流程问题、运行时漂移问题、云机底座问题，然后选择最快的已验证恢复路线。

## 适用场景

出现下面任意情况时，先按本文处理：

- 发布后没有拿到笔记链接，或者没有进入笔记详情页。
- 页面出现账号异常、风险、区域可见、审核/限制等提示。
- 抓包缺少发布关键域名。
- `modelportrait` 没有返回，返回不是 `best`，或者分数明显异常。
- 抓包出现 `5226/7004`、`198.18/15`、`10.8.0.1`、`853/DoT` 等高风险标记。
- 清数据、换机型、一键新机、重登、AppClear、手工清理之后，原来能发的环境突然失败。
- 云机 CPU、位置、电话、HAL、虚拟化标记等环境项被怀疑影响发布。

## 总原则

1. 先保留现场，再修复。不要先清数据、换机型、删云机、换镜像。
2. 先看抓包摘要和预检摘要，再看原始 pcap/logcat。
3. 不用已经失败或受限的账号证明环境好坏；环境验证要用新号或用户确认的新鲜账号备份。
4. 不把 `xhs_ctf_audit.py analyze --mode publish-window` 的单个 `fail` 当最终结论，要看 fail 是硬网络泄漏、缺发布域名，还是普通 logcat/本机面关键词。
5. 不把 A16/25019 这次成功链路说成严格全绿底座。它是实测成功链路，不是所有深层项都完美。
6. 复用成功环境优先用整机备份；App 备份只迁移账号状态。
7. 普通预检只证明运行时基础状态恢复，不等于发布成功；最终仍要用发布窗口抓包、笔记详情页或有效链接收尾。
8. strict/deep 预检红项只判定 `deep-base-risk`，不自动推翻已有 `business-normal/publish-proven`。用户确认成功且发布窗口硬证据干净时，按业务成功链路记录，同时保留底座 caveat。

## 第一阶段：固定取证

如果用户正在手动发布，先抓发布窗口：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 tools/xhs_ctf_audit.py capture \
  --serial SERIAL \
  --label publish_recovery_$(date +%Y%m%d_%H%M%S) \
  --duration 360 \
  --device-pcap \
  --su
```

发布窗口结束后分析：

```bash
python3 tools/xhs_ctf_audit.py analyze \
  --input run-logs/xhs-ctf-audit/对应抓包目录 \
  --mode publish-window
```

同时保存只读预检：

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial SERIAL \
  --require-xhs \
  --read-only \
  --json
```

如果用户怀疑是云机底座问题，再跑深度门槛。苏州环境用：

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial SERIAL \
  --require-xhs \
  --read-only \
  --strict-reusable \
  --expected-location-lat 31.2989 \
  --expected-location-lon 120.5853 \
  --expected-location-radius-km 150 \
  --json
```

优先读取顺序：

1. `analysis_summary.json`
2. `analysis_report.md`
3. `preflight*.json`
4. 原始 `pcap`、`logcat`、截图或窗口 XML

## 第二阶段：按证据分类

### A. 发布链路没有真正走完

典型证据：

- `upload.rnote.com`、`mediacloud.xiaohongshu.com`、`modelportrait.xiaohongshu.com`、`s4.xiaohongshu.com` 缺失。
- logcat 没有 `NoteDetailActivity`。
- 自动发布没有拿到 `published_link` / `note_link`。
- 页面停在发布页、首页、草稿页或权限弹窗。

处理：

1. 不先换云机，不先换账号。
2. 检查素材路径和媒体权限，尤其是 `/storage/emulated/0/Download/ks.sr0` 这类残留。
3. 重新跑运行时修复，再做普通预检。
4. 自动发布只使用固定入口：
   - `xiaohongshu_post_note.py`
   - `run_xhs_register_publish_fixed.py`
   - 内部固定链路 `backend/app/services/xhs_note_publish_runner.py`
5. 重新抓一次发布窗口，必须看到发布关键域名和详情页/有效链接。

### B. 运行时漂移

常见触发：

- AppClear
- 清小红书数据
- 重新登录
- 一键新机
- 手工清理文件
- 切机型或刷新设备身份
- 云机重启后 push/component 状态漂移

典型证据：

- `xhs_media_runtime_permissions=false`
- `xhs_context_runtime_permissions=false`
- `xhs_publish_media_residue_clean=false`
- `xhs_push_components_default=false`
- Private DNS 不是 off
- 网络时间异常
- XHS 关键域名解析失败

处理：

```bash
adb -s SERIAL shell "su -c '/data/local/tmp/myt-v3-runtime-fix.sh once'"
```

如果 `/data/local/tmp/myt-v3-runtime-fix.sh` 不存在，但 `/dev/myt-v3-runtime/myt-v3-runtime-fix.sh` 存在，则使用 staged 脚本：

```bash
adb -s SERIAL shell "su -c '/system/bin/sh /dev/myt-v3-runtime/myt-v3-runtime-fix.sh once'"
```

修复后立刻做普通预检：

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial SERIAL \
  --require-xhs \
  --read-only \
  --json
```

只有预检恢复后，才重新发布验证。普通预检不能单独作为发布成功证据；最终仍要重新抓发布窗口，并确认发布域名、`modelportrait`、硬网络标记、`5226/7004`、笔记详情页或有效链接。

### C. 硬网络泄漏

典型证据：

- `198.18/15 > 0`
- `10.8.0.1 > 0`
- `853/DoT > 0`

处理：

1. 立即停止把这次发布作为成功证据。
2. 检查云机实际网络和代理，不以后台库存显示为准，必须看云机 runtime `/proxy`。
3. 关闭 Private DNS，确认 DNS 和网络时间。
4. 如果是代理订单问题，在当前坑位自己的订单上换同省新 IP，再验证。
5. 重新抓发布窗口，硬网络标记必须全部为 0。

### D. XHS 强推送端口泄漏

典型证据：

- `5226 > 0`
- `7004 > 0`
- `19000` 单独出现只当上下文，不直接判死。

处理：

1. 重置小红书 JPush/Getui/pushproxy 相关 component override。
2. 运行 runtime fix。
3. 确认强端口 guard 或至少发布窗口没有 `5226/7004`。
4. 重新抓发布窗口。

验收时必须满足：

- `5226=0`
- `7004=0`
- 发布关键域名存在
- `modelportrait` 有返回

### E. `modelportrait` 异常

典型证据：

- `modelportrait.xiaohongshu.com=0`
- 返回不是 `best`
- 分数明显低于历史成功基线

处理：

1. 先确认发布流程有没有真正走到 modelportrait 请求。
2. 如果发布域名也缺失，按“发布链路没有真正走完”处理。
3. 如果发布域名完整但 modelportrait 差，切到已验证环境复用路线。
4. 不把 HTTPS 正文没解密的 pcap 说成明确服务端封控原因；只能说抓包元数据和可见日志显示异常。

历史成功参考：

- 坑位 5 A16/25019：`score=786, level=best`
- 旧坑位 3 Samsung A16 历史成功：`score=784, level=best`

### F. 云机底座问题

典型证据：

- app-readable `ro.boot.dobox_*` / hypervisor 标记泄漏。
- 位置与目标区域偏差大。
- 电话/基站是占位值。
- subId 不一致。
- CPU sysfs 被 `/data` overmount。
- modem activity 无效。
- HWC/gralloc/WebView 大量异常。

处理：

1. 不继续用受限账号测试。
2. 跑 `--strict-reusable` 深度门槛。
3. 如果只是普通运行时漂移，先修当前实例。
4. 如果是底座/HAL 类红项，优先恢复已验证整机备份或换到已验证镜像，不继续盲测同类 `_16` 机型。
5. 恢复分三类判定：发布窗口恢复可判定 `business-normal/publish-proven`；镜像或一键新机能自然恢复可判定 `self-healing-image-ready`；strict/deep 门槛通过才判定 `deep-base-clean`。deep 红项只进入 `deep-base-risk`，不自动否定已有发布成功链路。

## 已验证恢复路线：坑位 5 A16/25019

当当前环境反复异常，且需要快速恢复到一条已经实测成功的链路时，优先使用坑位 5 A16/25019 成功链路。

固定资料：

- 宿主：`192.168.2.125`
- 坑位：`5`
- 成功实例：`codex-a16-25019-best-slot5-005101`
- Android：`16`
- 机型：`25019PNF3C_16 / 25019PNF3C`
- 镜像：`docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-base-25019-20260613`
- ADB：`192.168.2.125:30400`
- API：`http://192.168.2.125:30401`
- 小红书：`9.33.4 / 9334801`

成功证据：

- 用户确认成功。
- `modelportrait score=786, level=best`。
- 发布域名齐全：`upload.rnote.com=5`、`mediacloud.xiaohongshu.com=9`、`modelportrait.xiaohongshu.com=1`、`s4.xiaohongshu.com=82`。
- 硬网络标记干净：`198.18/15=0`、`10.8.0.1=0`、`853=0`。
- 强推送端口干净：`5226=0`、`7004=0`。
- logcat 出现 `NoteDetailActivity`。

固定指针：

```text
/Users/qian/Downloads/魔云腾/configs/xhs_slot5_a16_25019_success_reuse_20260621.json
```

详细复用手册：

```text
/Users/qian/Downloads/魔云腾/docs/XHS_SLOT5_A16_25019_SUCCESS_REUSE_20260621.md
```

首选整机备份：

```text
/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/slot5-a16-25019-success-20260621/all_clouds_20260621_022200/codex-a16-25019-best-slot5-005101-2026062102-MBgZO2.tar.gz
```

sha256：

```text
bd9ca1a34c185e9389e835ff90662bfccd8b416df5efd44682992827322c7f26
```

App/账号状态备份：

```text
/Users/qian/Downloads/魔云腾/run-logs/xhs-app-backups/slot5_after_success_20260621_021820/小红薯6A3771E6-95884211757-xhs-app-20260621_021929.tar.gz
```

sha256：

```text
a553eea3f109406c2e8e6c2b819087f8f2dce87511cf5829a8189c5eddb55620
```

注意：App 备份不是 strict clone，因为源云机没有主机层代理字段 `proxy.ip/proxy.port`。恢复账号状态时用 `--no-strict-clone`，完整环境复用优先用整机备份。

## 坑位 5 复用后验收

启动或导入后，先做普通预检：

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial 192.168.2.125:30400 \
  --require-xhs \
  --read-only \
  --json
```

如果要重新证明发布能力，必须抓发布窗口：

```bash
python3 tools/xhs_ctf_audit.py capture \
  --serial 192.168.2.125:30400 \
  --label slot5_a16_25019_reuse_publish \
  --duration 360 \
  --device-pcap \
  --su
```

验收标准：

- `upload.rnote.com` 出现。
- `mediacloud.xiaohongshu.com` 出现。
- `modelportrait.xiaohongshu.com` 出现。
- `s4.xiaohongshu.com` 出现。
- `modelportrait` 返回 `best`，或至少不是失败。
- `198.18/15=0`。
- `10.8.0.1=0`。
- `853=0`。
- `5226=0`。
- `7004=0`。
- 打开新笔记详情页，或拿到有效笔记链接。

## 成功与失败的判定

### 可以判定恢复成功

满足下面全部条件：

- 用户发布操作完成，或自动发布返回成功。
- 发布关键域名齐全。
- `modelportrait` 有有效返回。
- 硬网络标记为 0。
- `5226/7004` 为 0。
- 打开新笔记详情页或拿到有效链接。
- 当前账号不是已知失败/受限账号。

### 不能判定发布已验证成功

出现下面任意情况，都不能当作发布已验证成功环境：

- 只有登录成功，没有发布窗口证据。
- 只有普通预检通过，没有发布证据。
- 用已经失败或受限的账号继续测试。
- 缺 `modelportrait`，但声称环境没问题。
- 抓包只有 idle/baseline，没有真实发布动作。
- HTTPS 正文没解密，却声称看到了明确服务端封控返回。
- 整机备份没验证，就只用 App 备份迁移账号后直接判断环境稳定。

## 后续记录格式

每次修复类似问题后，都要在对应总结里记录：

- 宿主、坑位、实例名。
- Android 版本、机型、镜像。
- ADB/API 地址。
- 小红书版本。
- 使用的是整机备份、App 备份、原实例修复，还是新镜像。
- `analysis_summary.json` 路径。
- `preflight*.json` 路径。
- `modelportrait` 分数和等级。
- 发布域名计数。
- `198.18/15`、`10.8.0.1`、`853`、`5226`、`7004` 计数。
- 是否到达 `NoteDetailActivity` 或拿到笔记链接。
- 仍存在的 caveat，不要省略。

## 快速决策表

| 证据 | 优先判断 | 处理 |
| --- | --- | --- |
| 发布域名缺失 | 发布流程没走完 | 修素材/权限/流程，重跑发布窗口 |
| `198.18/15`、`10.8.0.1`、`853` 非 0 | 硬网络泄漏 | 查 runtime `/proxy`、Private DNS、代理订单 |
| `5226/7004` 非 0 | 强推送泄漏 | 重置 push component，运行 runtime fix，重抓 |
| `modelportrait=0` 且发布域名缺失 | 不是环境评分失败，可能没走到评分 | 先修发布流程 |
| `modelportrait` 返回差且发布域名齐全 | 环境/账号风险 | 换已验证环境或新鲜账号验证 |
| 预检 media/context/residue/push 红 | 运行时漂移 | 运行 runtime fix 后复检，再重抓发布窗口 |
| 深度门槛底座项红 | deep-base-risk | 记录 caveat；没有发布成功证据时优先恢复整机备份或换已验证镜像；已有 publish-proven 时不一票否决业务正常 |
| 用户确认成功且抓包硬指标干净 | 可记录成功链路 | 立即备份并写入 runbook |
