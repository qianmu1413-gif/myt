# 小红书正常底座镜像处理方案

日期：2026-06-22

## 目标口径

“创建后小红书正常”不是指镜像必须自带或预装小红书，而是指新云机创建完成后，Android 底座、网络、电话栈、定位、时间、权限和本地手机表面已经处在可以支撑小红书安装、注册、登录、发布的正常状态。

如果小红书没有被预装，后续通过标准安装/注册链路安装后，也不应再额外手动跑优化命令。预装小红书、保留账号态、保留发布态，只是整机模板的可选能力，不是系统底座正常的必要条件。

## 当前结论

- V3 镜像存在真实 `super.img` 动态分区；普通 Docker layer 里追加 `/system/...`、`/vendor/...`、`/product/...` 等路径会被 Android 启动后的动态分区挂载覆盖，不能当成镜像本体已修改。
- 要改 Android system/vendor/init 相关能力，必须 patch 真实 `super.img` 分区，或放在不会被动态分区遮挡的真实根层/宿主启动链路。
- 小红书安装态、账号态、settings/appops、本地通讯录/媒体等属于 userdata/data 或整机模板；只有目标是“创建出来就已经安装好小红书或保留账号态”时，才走 `output.img.gz`/`modelData` 模板。
- 旧的 `newdevice-selfheal` v2 包只保留为失败证据，不再作为推荐路线。

## 验收标准

先验新云机系统底座，这一步不要求小红书已经安装：

```bash
python3 tools/xhs_android_env_preflight.py --serial SERIAL --json
```

如果本轮测试已经通过镜像模板或标准链路安装了小红书，再验小红书相关状态：

```bash
python3 tools/xhs_android_env_preflight.py --serial SERIAL --require-xhs --json
```

验证必须证明“不是人工优化出来的”：

1. 用候选镜像创建干净云机。
2. 不手工执行 `/data/local/tmp/myt-v3-runtime-fix.sh once` 或任何临时 ADB 修复命令。
3. Android framework 稳定后跑系统底座预检。
4. 执行一键新机或标准注册链路中的新机动作。
5. 新机动作完成、系统重新稳定后，再跑同一套预检。
6. 只有发布窗口证据满足发布域名齐全、`modelportrait > 0`、`5226/7004/198.18/10.8.0.1/853=0`、打开 `NoteDetailActivity` 或拿到有效笔记链接，才算发小红书成功。

## 详细证据

详细审计、失败包记录和历史纠偏说明见：

- `docs/XHS_IMAGE_LAYER_NEW_DEVICE_SELF_HEAL_20260622.md`
- `run-logs/selfbuilt-myt-image/audit_base_25019_effective_layers_20260622.json`
- `run-logs/selfbuilt-myt-image/audit_a16_25019_v2_effective_layers_20260622.json`
- `run-logs/selfbuilt-myt-image/audit_a16_25019_vendorhook6_effective_layers_20260622.json`
