# 坑位 5 A16 / 25019 成功环境复用链路

固定时间：2026-06-21 02:30 CST

这条链路来自用户确认成功后的坑位 5 测试。它是 `Android 16 + 25019PNF3C_16` 的成功链路，不替换旧的 slot3 历史默认发布基线；后续要复用坑位 5 这次成功环境时，优先按本文操作。

## 当前结论

- 宿主：`192.168.2.125`
- 坑位：`5`
- 成功实例：`codex-a16-25019-best-slot5-005101`
- 备份后状态：`exited`
- Android：`16`
- 机型：`25019PNF3C_16 / 25019PNF3C`
- 镜像：`docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-base-25019-20260613`
- ADB：`192.168.2.125:30400`
- API：`http://192.168.2.125:30401`
- 小红书：`9.33.4 / 9334801`
- 账号：`小红薯6A3771E6 / 95884211757`

这次成功的硬证据：

- 用户确认环境成功。
- 小红书 `modelportrait` 返回 `score=786, level=best`。
- 发布链路域名齐全：`upload.rnote.com=5`、`mediacloud.xiaohongshu.com=9`、`modelportrait.xiaohongshu.com=1`、`s4.xiaohongshu.com=82`。
- 硬网络标记为 0：`198.18/15=0`、`10.8.0.1=0`、`853/DoT=0`。
- 强推送端口为 0：`5226=0`、`7004=0`；`19000=1` 仅作为上下文告警。
- logcat 出现 `NoteDetailActivity`，备份时前台“我的”页账号资料与备份快照一致。

判定口径：这是 `business-normal/publish-proven` 成功链路，不是 `deep-base-clean` 全绿底座。strict/deep 预检 caveat 只能作为长期底座风险和镜像自愈诊断线索，不能单独推翻这次发布成功证据。

## 固定指针

机器可读指针：

```text
/Users/qian/Downloads/魔云腾/configs/xhs_slot5_a16_25019_success_reuse_20260621.json
```

证据摘要：

```text
/Users/qian/Downloads/魔云腾/run-logs/xhs-ctf-audit/slot5_a16_direct_user_test_20260621_015139_summary.md
```

## 首选复用：整机备份

整机备份会保留云机数据、镜像/profile、XHS 安装层和当前成功环境形态，是这次最稳的复用方式。

```text
/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/slot5-a16-25019-success-20260621/all_clouds_20260621_022200/codex-a16-25019-best-slot5-005101-2026062102-MBgZO2.tar.gz
```

- 大小：`6160019124` bytes，约 `5.74GB`
- sha256：`bd9ca1a34c185e9389e835ff90662bfccd8b416df5efd44682992827322c7f26`
- manifest：

```text
/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/slot5-a16-25019-success-20260621/all_clouds_20260621_022200/manifest.json
```

导入新云机时使用：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 import_cloud_from_backup.py \
  --host-api-url http://192.168.2.125:8000 \
  --backup-file "/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/slot5-a16-25019-success-20260621/all_clouds_20260621_022200/codex-a16-25019-best-slot5-005101-2026062102-MBgZO2.tar.gz" \
  --target-cloud-name "slot5-a16-25019-success-restore-$(date +%Y%m%d_%H%M%S)" \
  --target-index 5 \
  --allow-identity-mismatch
```

如果只是继续用原成功实例：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 moyunteng_v3_cloud_manager.py \
  --host-api-url http://192.168.2.125:8000 \
  start codex-a16-25019-best-slot5-005101
```

用完后建议停回去，避免源机和目标机同时在线：

```bash
python3 moyunteng_v3_cloud_manager.py \
  --host-api-url http://192.168.2.125:8000 \
  stop codex-a16-25019-best-slot5-005101
```

## 账号状态备份

应用级备份用于迁移小红书账号/登录态到已经准备好的匹配环境。因为这台成功云机没有主机层代理配置，严格同构字段里缺 `proxy.ip/proxy.port`，所以这份应用包是非 strict clone；账号迁移时应显式按非严格模式处理，并优先放到 A16/25019/XHS 9.33.4 匹配环境。

```text
/Users/qian/Downloads/魔云腾/run-logs/xhs-app-backups/slot5_after_success_20260621_021820/小红薯6A3771E6-95884211757-xhs-app-20260621_021929.tar.gz
```

- 大小：`2787903` bytes
- sha256：`a553eea3f109406c2e8e6c2b819087f8f2dce87511cf5829a8189c5eddb55620`
- 文件数：`352`
- 归档校验：通过
- manifest：

```text
/Users/qian/Downloads/魔云腾/run-logs/xhs-app-backups/slot5_after_success_20260621_021820/小红薯6A3771E6-95884211757-xhs-app-20260621_021929.manifest.json
```

恢复到目标云机时：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 xhs_app_backup_restore.py \
  --host-api-url http://192.168.2.125:8000 \
  restore \
  --cloud-name 目标云机名 \
  --archive "/Users/qian/Downloads/魔云腾/run-logs/xhs-app-backups/slot5_after_success_20260621_021820/小红薯6A3771E6-95884211757-xhs-app-20260621_021929.tar.gz" \
  --restore-mode standard \
  --no-strict-clone
```

恢复后校验：

```bash
python3 xhs_app_backup_restore.py \
  --host-api-url http://192.168.2.125:8000 \
  verify \
  --cloud-name 目标云机名 \
  --archive "/Users/qian/Downloads/魔云腾/run-logs/xhs-app-backups/slot5_after_success_20260621_021820/小红薯6A3771E6-95884211757-xhs-app-20260621_021929.tar.gz" \
  --verify-mode full
```

## 复用后必须验收

启动或导入后，先做只读预检：

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 tools/xhs_android_env_preflight.py \
  --serial 192.168.2.125:30400 \
  --require-xhs \
  --read-only \
  --json
```

如果是重新证明发布链路，必须重新抓发布窗口：

```bash
python3 tools/xhs_ctf_audit.py capture \
  --serial 192.168.2.125:30400 \
  --label slot5_a16_25019_reuse_publish \
  --duration 360 \
  --device-pcap \
  --su
```

验收重点：

- `modelportrait` 有返回，且 `level=best` 或至少不是失败。
- 发布域名出现：`upload.rnote.com`、`mediacloud.xiaohongshu.com`、`modelportrait.xiaohongshu.com`、`s4.xiaohongshu.com`。
- `198.18/15=0`、`10.8.0.1=0`、`853=0`。
- `5226=0`、`7004=0`。
- 页面能打开新笔记详情或拿到有效笔记链接。

## 已知边界

- 这次 A16 成功链路不是“严格可复用底座全绿”。它能成功，但仍有 A16 深层告警。
- 成功后预检位置约为 `38.564615,120.313767`，不在苏州预期范围。
- 成功后仍有发布残留 `/storage/emulated/0/Download/ks.sr0` 和 push component override 红项；但这次 pcap 中 `5226/7004` 没有泄漏。
- 源云机没有主机层代理，`live_proxy_profile.status=未启动`。不要为了让 strict clone 变绿而随便补假代理。
- 应用包适合账号状态迁移；完整环境复用优先用整机备份。
