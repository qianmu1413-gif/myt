# 小红书成功环境最快固定方案

固定日期：2026-06-23

## 当前结论

最快、最稳的固定方式不是继续推 Q14 v7 的 13GB 镜像包，而是把已经成功的整机包作为首选可复用基线。

用户确认目前正常的两个实例：

- `codex-a16-25019-best-slot5-005101`
- `xhs-regbackup-slot2`

这两个样本不要用 strict/deep 预检红项直接判失败。小红书业务正常的优先证据是：用户确认、发布窗口域名齐全、`modelportrait > 0`、硬网络标记干净、`5226/7004` 干净，以及详情页或有效链接。

## 首选 artifacts

### 1. slot5 源成功整机包

```text
/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/slot5-a16-25019-success-20260621/all_clouds_20260621_022200/codex-a16-25019-best-slot5-005101-2026062102-MBgZO2.tar.gz
```

- 大小：`6160019124` bytes，约 `5.74GB`
- sha256：`bd9ca1a34c185e9389e835ff90662bfccd8b416df5efd44682992827322c7f26`
- 镜像：`docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-base-25019-20260613`
- 机型：`25019PNF3C_16`
- Android：`16`
- 小红书：`9.33.4 / 9334801`
- 复用指针：`/Users/qian/Downloads/魔云腾/configs/xhs_slot5_a16_25019_success_reuse_20260621.json`
- 详细手册：`/Users/qian/Downloads/魔云腾/docs/XHS_SLOT5_A16_25019_SUCCESS_REUSE_20260621.md`

### 2. slot2 当前正常态整机包

2026-06-23 已给用户确认正常的 `xhs-regbackup-slot2` 补了一份独立整机备份：

```text
/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/slot2-xhs-regbackup-success-20260623/all_clouds_20260623_134829/xhs-regbackup-slot2-2026062313-WaDOrf.tar.gz
```

- 大小：`6401176800` bytes，约 `5.96GB`
- sha256：`f19106451dcb40d9031981ff57d3c9663e943ce38c093b51097f94de9c5abfe7`
- manifest：`/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/slot2-xhs-regbackup-success-20260623/all_clouds_20260623_134829/manifest.json`
- 备份对象：`xhs-regbackup-slot2`
- 宿主：`192.168.2.125`
- 坑位：`2`
- 备份时状态：`running`
- 备份结果：`success`
- 归档快速校验：可正常列出 `output.img.gz` 和 `modelData`

## 两个成功实例的关系

`codex-a16-25019-best-slot5-005101` 是源成功链路，有发布窗口和整机备份证据。

`xhs-regbackup-slot2` 最早有一次把同一份 5.74GB 整机包导入到 slot2 的恢复样本。导入记录：

```text
/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/manual-imports/20260621_190831_xhs-regbackup-slot2/report.json
```

该记录显示：

- `status=success`
- 目标实例：`xhs-regbackup-slot2`
- 目标坑位：`2`
- 宿主：`192.168.2.125`
- 来源包就是上面的 `codex-a16-25019-best-slot5-005101-2026062102-MBgZO2.tar.gz`
- 导入后云机状态：`created`

2026-06-23 又补齐了 `xhs-regbackup-slot2` 当前正常态自己的整机备份。因此当前最快复用路线是：优先使用这两份整机包作为固定点，而不是把 Q14 v7 胖包当主线。

## 2026-06-23 slot2 当前态恢复测试

已把 `slot2` 当前正常态整机包导入到一台新测试云机：

```text
目标实例：xhs-slot2-restore-slot1-20260623-1510
宿主：192.168.2.125
坑位：1
ADB：192.168.2.125:30000
API：http://192.168.2.125:30001
```

导入报告：

```text
/Users/qian/Downloads/魔云腾/run-logs/cloud-backups/manual-imports/20260623_150933_xhs-slot2-restore-slot1-20260623-1510/report.json
```

结果：

- `status=success`
- 导入来源：`xhs-regbackup-slot2-2026062313-WaDOrf.tar.gz`
- 导入方式：V3 `POST /android/import` 上传整包
- 总耗时：约 `806s`
- 导入阶段：约 `728s`
- 启动后状态：`running`
- 设备 API 探活：通过
- 小红书版本：`9.33.4 / 9334801`
- 机型：`25019PNF3C_16`
- 镜像：`docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-base-25019-20260613`

注意：当前 `192.168.2.125:83` 的 Super SDK 口不通，`/android/import` 也不支持 `local=备份名` 参数。因此虽然 `/backup` 能列出服务器已有同名包，这次可用的实际导入路径仍是 `http://192.168.2.125:8000/android/import` 上传整包。不要再为了“本地备份池导入”在 83 口不可用时空等。

## 操作优先级

1. 需要复刻 slot5 成功链路时，优先导入 5.74GB slot5 源成功整机包。
2. 需要复刻当前 slot2 正常态时，优先导入 5.96GB slot2 当前整机包。
3. 需要迁移账号态时，再使用 app 级备份；app 级备份只迁移账号/应用状态，不替代整机环境。
4. 只有当整机备份无法满足目标宿主或目标形态时，再考虑镜像路线。
5. Q14 镜像路线必须先压扁/重打包，不能继续叠多个 `super.img` 大层。

## 为什么不继续 13GB v7

本地 Q14 v7 包：

```text
/Users/qian/Downloads/魔云腾/run-logs/selfbuilt-myt-image/q14-vendor-runtimehook-v7-autorun-20260623_local1/q14-v115-vendor-runtimehook-v7-autorun.tar
```

体积变成约 13GB，不是因为小红书环境需要这么大，而是 OCI 历史层里重复保留了多个约 3.4GB 的 `super.img` 替换层。

从 `manifest.json` 看，v7 累积了多个大层：

- base `super.img` 层约 `3.39GB`
- v4 替换 `super.img` 层约 `3.39GB`
- v6 替换 `super.img` 层约 `3.39GB`
- v7 替换 `super.img` 层约 `3.39GB`

运行时只看最后生效的 `super.img`，但分发包会把历史层都背上，所以体积膨胀。正式分发前必须从原始 Q14 底包重建一次，或做镜像 flatten/compact，不能直接上传这个 13GB 包。

## 验收口径

恢复整机包后的最小验收：

- 云机能启动，ADB/API 可达。
- 小红书版本为 `9.33.4 / 9334801`。
- 发布/登录/注册测试按目标任务走业务验收；不能用 idle 抓包当发布成功。
- 如要证明发布正常，必须有发布窗口证据：发布域名、`modelportrait`、硬网络标记、`5226/7004`、详情页或有效链接。

strict/deep 预检继续保留为风险诊断工具，但不能单独推翻这两个用户确认正常的成功样本。

## 2026-06-25 A16 自建镜像复验

新增 A16/25019 专用复验入口：

```bash
python3 tools/xhs_a16_reusable_env_runner.py \
  --serial 192.168.2.125:30300 \
  --api-base-url http://192.168.2.125:30301 \
  --no-require-xhs \
  --apply-host-profile
```

最新 `v14-hotfix5` 镜像在 slot4 新建实例复验后，普通 runtime readiness 可通过；首次启动时 phone-baseline 偶发补不满，本地补跑后可修复。已把 phone-baseline 默认超时放宽，并让 A16 runner 显式补跑一次。

严格 deep-base 剩余硬项为宿主/HAL 层：非 mock 的 Android last location、modem activity 全零 UNKNOWN、display identification 缺失。`mock` 测试位置不再算合格 location 证据。

2026-06-25 21:26 复跑 runner：

```text
run-logs/xhs-a16-reusable-env-runner/slot4_v14_hotfix5_after_runner_baseline_20260625_212619/runner_summary.json
```

结果：`runtime_once=0`、`phone_baseline_once=0`、`runtime_readiness_ok=true`，说明普通运行基线已经能由 runner 自动补齐，不再只是手工补跑证据。

注意：runner 的 `ok=true` 只代表普通 runtime readiness，不代表 strict/deep-base 全绿。本次 `strict_reusable_ok=false` 仍剩：

- `location_surface_plausible`：Android 非 mock last location 仍为空。
- `modem_activity_info_valid`：Radio HAL 仍返回 all-zero UNKNOWN。
- `graphics_stack_surface_clean`：SurfaceFlinger 仍缺 display identification。

下一层最小镜像只应包含已证实有效的 phone-baseline 超时更新和既有 runtime/staging 逻辑；不要把 mock location、CPU bind/whole-tree overmount、盲目 `_16` 机型扫测，或未修好的 host/HAL 项包装成“已优化好”。

## 2026-06-25 A16 v14-hotfix6 最小镜像层

已在宿主 `192.168.2.125` 本地 Docker 通过 `/docker/build` 构建 hotfix6 小层：

```text
docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-25019-normal-base-service-v14-hotfix6-phone-baseline-20260625_2131
```

构建证据：

```text
run-logs/selfbuilt-myt-image/a16-25019-v14-hotfix6-phone-baseline-20260625_2131/host_v14_hotfix6_phone_baseline_build.json
```

这层只做已证实的最小修复：

- 基于 `v14-hotfix5`。
- 复制新版 `myt-phone-baseline.sh` 到 `/usr/local/bin/myt-phone-baseline.sh`。
- 保持 `MYT_PHONE_BASELINE_SRC=/usr/local/bin/myt-phone-baseline.sh`，让 init-wrapper 写入 `/data/local/myt-phone-baseline.sh` 时拿到新版脚本。
- 标签明确 `not_claimed=host-location-provider,modem-hal,display-identification,5g-nr,kernel-cpufreq-driver,xt-qtaguid`。

fresh slot4 验证：

```text
实例：codex-a16-25019-v14-hotfix6-slot4-20260625_214400
ADB：192.168.2.125:30300
API：http://192.168.2.125:30301
证据：run-logs/xhs-a16-reusable-env-runner/slot4_v14_hotfix6_after_waitfix_20260625_215512/runner_summary.json
```

结果：

- `runtime_readiness_ok=true`
- `image_runtime_required=[]`
- `phone_surface_wait.ok=true`
- `strict_reusable_ok=false`

仍未修好的严格项只剩宿主/HAL：

- `location_surface_plausible`
- `modem_activity_info_valid`
- `graphics_stack_surface_clean`

runner 已增加 `phone_surface_wait`，避免开机后台 phone-baseline 还没跑完时过早预检，导致把竞态误报成镜像失败。

## 2026-06-25 slot3/156 新黄金发布基线

新增当前首选“业务正常/发布证明”整机基线：

```text
实例：xhs-regbackup-slot3-a16-backup-20260625
宿主：192.168.2.156
坑位：1
ADB：192.168.2.156:30000
API：http://192.168.2.156:30001
机型：25019PNF3C_16
镜像：docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-base-25019-20260613
小红书：9.33.4 / 9334801
```

本次默认发布链路已跑通，不使用 `--skip-environment-gate`：

```text
标题：日常测试记录7
链接：http://xhslink.com/o/7cIYbB8xqhF
发布证据：run-logs/xhs-ctf-audit/slot1_156_golden_publish7_defaultgate_20260625_231752_20260625_231752/publish_command.stdout.log
抓包分析：run-logs/xhs-ctf-audit/analysis_publish7_defaultgate_20260625_232453/analysis_report.md
```

成立证据：

- stdout 有 `success=true`、`note_link/publish_link=http://xhslink.com/o/7cIYbB8xqhF`。
- 发布后焦点到 `com.xingin.matrix.notedetail.NoteDetailActivity`。
- 固定流程确认已点赞、已收藏。
- `modelportrait.xiaohongshu.com` 返回 HTTP 200。
- 抓包硬网络标记干净：`198.18/15=0`、`10.8.0.1=0`、`853/DoT=0`。
- 发布窗口强端口干净：`7004=0`、`5226=0`。
- 发布窗口有 `mediacloud.xiaohongshu.com`、`s4.xiaohongshu.com`；本次 pcap 未列出 `upload.rnote.com`，但 NoteDetail + 有效链接已经证明笔记落地。

本次修复的直接原因：

- 之前失败窗口里，发布过程中会出现小红书包状态被运行态守护反复 default/appops/reset，触发 `PACKAGE_CHANGED` / `PackageUpdatedTask`，并打断发布页或前台进程。
- 默认发布门禁已改成：发布前做一次运行态修复，然后停止 `xhs-narrow-guard`，设置 `persist.myt.xhs_narrow_guard=0`，重置 XHS push 组件到 default，`am force-stop com.xingin.xhs`，等待包状态稳定后再进入发布。
- 发布后普通只读预检仍可能只剩 `xhs_push_components_default=false`，这是小红书发布后自身又写回组件状态；下次发布前由默认门禁再次一次性重置，不让持续守护进程进入发布窗口。

新整机备份包：

```text
run-logs/cloud-backups/slot3-156-golden-defaultgate-success-20260625/all_clouds_20260625_232719/xhs-regbackup-slot3-a16-backup-20260625-2026062523-BQA7SA.tar.gz
```

- 大小：`7077262029` bytes，约 `6.59GB`
- sha256：`3ff1cb93885e78ece40e29b7d7af127001361f10016c628e4fdf9931d549ccf3`
- manifest：`run-logs/cloud-backups/slot3-156-golden-defaultgate-success-20260625/all_clouds_20260625_232719/manifest.json`
- 归档可读性：`tar -tzf` 已能列出 `modelData/`、`output.img.gz` 所在整机目录结构。

最快复用建议：

1. 优先恢复这份 `192.168.2.156 slot1` 新整机包，目标坑位先用干净 slot。
2. 恢复后先不要打开小红书；先确认 ADB/API、代理/runtime、XHS 私有数据和 owner/MMKV 快照。
3. 每次发布前走默认 `xiaohongshu_post_note.py`，不要跳过 environment gate。
4. 如果发布后预检只剩 `xhs_push_components_default=false`，不要把它当成发布失败；下次发布前默认门禁会重置。
