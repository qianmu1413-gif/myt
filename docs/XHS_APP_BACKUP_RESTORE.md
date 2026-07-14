# 小红书应用数据备份/恢复

当前项目已新增一个独立脚本，可直接对 `com.xingin.xhs` 做应用级备份、大小预估与恢复。

**默认策略已经改成“精简完整备份”**：现在默认只保留真正和恢复、登录态、设备一致性相关的内容，尽量做到**包更小、恢复更稳、风控更低**。默认会排除大缓存、运行库、素材目录和外置缓存。

当前这版又额外补了几层稳态优化：

- 备份时会把 **MMKV `.crc`**、数据库 `-journal` / `-wal` / `-shm` 这些伴生文件一起带上
- 备份时会额外记录一层 **device overlay**：尽量采集 `IMEI / IMSI / ICCID / Android ID / Serial / Build Fingerprint / 运营商 / 时区` 等设备字段
- 备份时会额外记录 **运行时权限状态**（如 `READ_MEDIA_* / CAMERA / RECORD_AUDIO / POST_NOTIFICATIONS` 等已授予权限），恢复时会按源机状态尽量回放
- 备份前会做一次 **登录校验**：优先用只读快照做低侵入判断；只有快照不够确定时，才会主动拉起小红书并导出 UI 层级。如果明确看到“账号下线 / 重新登录 / 风险设备”之类提示，会直接中止备份
- 备份时会额外生成一份 **source_xhs_snapshot**，用于恢复后和目标机做账号资料比对
- 下载归档时改成**流式落盘**，避免大包直接整块读进内存
- 本地落盘后会再做一次 **tar 完整性校验**
- 恢复前会先校验**目标小红书版本是否与备份源一致**
- 恢复前会先校验**WebView / 安全补丁 / 分辨率/DPI / GMS / 镜像环境**是否与备份源过度偏离
- 恢复后会按 manifest 对**关键账号文件做存在性/大小校验**
- 对旧版 `app-state` 恢复，脚本仍会**主动重置小红书的 app-specific external 目录**（`Android/data/com.xingin.xhs`），并让系统在首启时自动重建，避免目录 label / metadata 异常
- 恢复后如果回放了代理，会先等待**代理 ready**，再拉起小红书；避免无代理首启
- 恢复默认会优先回放**原生 device info + explicit device overlay + 代理**，**不会默认切 MYT 主机机型**
- 恢复后会做 **外置目录健康检查**；如果观察到 `Android/data/com.xingin.xhs` label 异常或存储错误日志，会先尝试一次自动自愈
- 恢复后会额外做 **目标机只读快照比对 + 活体验收**；如果明确看到“重新登录 / 设备异常”等提示，会直接判失败
- 恢复 CLI 现在支持 `--restore-mode auto|standard|minimal`
  - `auto`（默认）：公网新云机优先走更快的 `minimal`
  - `standard`：完整恢复 + 深度验收
  - `minimal`：只做“上传 / 解包 / 关键文件校验 / 可选轻量拉起”，适合公网新云机
- manifest / restore 结果里会固定带一份 **cutover_guidance**，要求“源机下线、目标机单点上线、先观察后重操作”
- CLI 已补一个 **`migrate` 一键 cutover**：会按“备份源机 → 停源机 → 启目标机 → 等 API 就绪 → 恢复 → 验收”的顺序跑完整流程
- CLI 已补一个 **`verify` 校验命令**，可把“恢复”和“验收”拆开执行
- `size / backup / restore / migrate` 结果里都会返回 **started_at / finished_at / duration_seconds**，`migrate` 还会返回各阶段耗时

## 固定流程（默认按风控更小的方式走）

从现在开始，默认固定成下面这套：

1. **备份默认走“精简完整备份”**
2. **备份默认开启 strict clone 字段采集**
3. **恢复默认走 `standard`**
4. **恢复默认开启 strict clone**
5. **优先恢复原代理**
6. **原代理不可用时，只允许切换同市代理**
7. **代理 ready 之前，不启动目标机上的小红书**
8. **源机先下线，目标机单点上线**

如果确实要兼容旧包或排障，可以手工关闭 strict clone：

- `--no-strict-clone`

正常正式迁移，建议都保持默认。

## 能备份什么

默认会打包的是：

- `shared_prefs` 全量
- `files/mmkv` 全量
- `databases` 全量（含 `-wal` / `-shm` / `-journal`）
- 登录相关小目录（如 `files/login`）
- WebView 登录状态相关文件：
  - `Cookies`
  - `Web Data`
  - `Local Storage/leveldb`
  - `shared_proto_db`

默认**不会**打包这些大块但对恢复登录态意义不高的内容：

- 动态运行库 / 下载组件（如 `dynamic_so` / `app_jniLibs` / `app_petal`）
- 图片/视频/素材缓存
- 外置 `cache`
- 外置 `files` 下的大资源目录

默认行为：

- 备份前会先 `force-stop` 小红书，减少数据库不一致
- 如果备份前小红书正在运行，完成后会尝试重新拉起
- 默认开启 **strict clone 字段采集**
- 会在本地同时生成一个 `.manifest.json` 说明文件

## 备份命令

```bash
cd /Users/qian/Downloads/魔云腾
python3 xhs_app_backup_restore.py backup \
  --cloud-name 你的云机名
```

如果你确实要“连外置目录也一起带上”：

```bash
python3 xhs_app_backup_restore.py backup \
  --cloud-name 你的云机名 \
  --with-external
```

指定输出目录：

```bash
python3 xhs_app_backup_restore.py backup \
  --cloud-name 你的云机名 \
  --output-dir /Users/qian/Downloads/魔云腾/tmp-backups/xhs-app
```

只备份私有目录：

```bash
python3 xhs_app_backup_restore.py backup \
  --cloud-name 你的云机名 \
  --no-external
```

## 先看备份有多大

如果你想先看最终压缩包大概多大，可以先跑：

```bash
cd /Users/qian/Downloads/魔云腾
python3 xhs_app_backup_restore.py size \
  --cloud-name 你的云机名
```

它会返回：

- 应用状态原始大小
- 合计原始大小
- **估算后的 `.tar.gz` 压缩包大小**

如果你想看“带外置目录”会有多大：

```bash
python3 xhs_app_backup_restore.py size \
  --cloud-name 你的云机名 \
```

## 恢复命令

```bash
cd /Users/qian/Downloads/魔云腾
python3 xhs_app_backup_restore.py restore \
  --cloud-name 目标云机名 \
  --archive /绝对路径/xxx-xhs-app-时间戳.tar.gz
```

如果你要显式指定恢复模式：

```bash
python3 xhs_app_backup_restore.py restore \
  --cloud-name 目标云机名 \
  --archive /绝对路径/xxx.tar.gz \
  --restore-mode minimal
```

默认恢复行为：

- 恢复前会先关闭小红书
- 默认走 **`standard` 恢复模式**
- 默认开启 **strict clone 恢复**
- **应用状态备份默认只覆盖归档里的文件，不整目录清空**
- 只有全量备份，或你显式加 `--clear-existing`，才会更主动清理旧数据
- 对旧版 `app-state` 恢复，即使不加 `--clear-existing`，也会**重置目标机的小红书外置 app 目录**（不碰私有账号数据），让系统重建外置 `cache/files`
- 恢复前会先检查目标云机里**小红书安装层是否存在**
- 恢复前会先检查目标云机里的**小红书版本是否与备份源一致**
- 恢复前会先检查目标云机里的**系统环境是否与备份源过度偏离**
- 恢复时会尽量把源机**已授予的运行时权限**同步到目标机
- 恢复时会优先回放**原代理**；原代理不可用时，才会尝试**同市代理兜底**
- 目标代理没有 ready 之前，不会拉起小红书
- 恢复后会按 manifest 再校验一遍关键账号文件
- 恢复后会检查小红书 `Android/data/com.xingin.xhs` 的 label / cache/files 创建情况；如发现异常，会自动尝试一次“删外置目录 → 重启 app → 让系统重建”
- 恢复完成后会尝试重新拉起小红书
- 恢复完成后会额外采集目标机快照，并与源快照做账号资料比对
- **不会默认切换 MYT 主机机型**；这样更安全，避免把刚恢复的数据再冲掉

其中：

- `--restore-mode standard`：默认；走更稳的完整恢复链路
- `--restore-mode minimal`：只做最小恢复动作，**不会把深度验收塞进 restore 本体**
- `--restore-mode auto`：公网新云机优先按 `minimal` 处理

如果你想显式要求“先清理再恢复”：

```bash
python3 xhs_app_backup_restore.py restore \
  --cloud-name 目标云机名 \
  --archive /绝对路径/xxx.tar.gz \
  --clear-existing
```

如果你明确要按备份里的 MYT 机型一起切回去（更激进，建议只在新云机上用）：

```bash
python3 xhs_app_backup_restore.py restore \
  --cloud-name 目标云机名 \
  --archive /绝对路径/xxx.tar.gz \
  --apply-host-model
```

如果你确实要临时关闭 strict clone：

```bash
python3 xhs_app_backup_restore.py restore \
  --cloud-name 目标云机名 \
  --archive /绝对路径/xxx.tar.gz \
  --no-strict-clone
```

## 单独验收 / Verify

恢复完成后，如果你想单独做一次校验，可以直接用：

```bash
cd /Users/qian/Downloads/魔云腾
python3 xhs_app_backup_restore.py verify \
  --cloud-name 目标云机名 \
  --archive /绝对路径/xxx.tar.gz
```

默认是轻量校验（`quick`），会检查：

- 小红书安装层是否正常
- 小红书私有目录是否存在
- 关键账号文件是否存在
- 如果传了 `--archive`，还会按 manifest 校验恢复文件

如果你要更完整的校验：

```bash
python3 xhs_app_backup_restore.py verify \
  --cloud-name 目标云机名 \
  --archive /绝对路径/xxx.tar.gz \
  --verify-mode full \
  --launch-app
```

`full` 会尽量补做：

- app 轻量拉起
- 外置目录健康检查
- 可行时的运行态校验/快照比对

## 一键迁移 / Cutover

如果你已经有“源云机”和“目标云机”，并且希望把流程固化成一次执行，可以直接用：

```bash
cd /Users/qian/Downloads/魔云腾
python3 xhs_app_backup_restore.py migrate \
  --source-cloud-name 源云机名 \
  --target-cloud-name 目标云机名 \
  --allow-identity-mismatch
```

这条命令默认会：

1. 对源云机做默认“精简完整备份”
2. 备份完成后**停掉源机**
3. 启动目标机
4. 等待目标机 API / ADB 真正 ready
5. 恢复备份到目标机（默认会清理目标旧数据）
6. 输出目标机代理状态、进程状态、活体验收结果

可选参数：

- `--no-external`：只迁移私有目录
- `--apply-host-model`：恢复时切 MYT 主机机型（更激进）
- `--restore-mode`：恢复阶段使用 `standard / auto / minimal / fast-safe`
- `--no-restart-app`：恢复完成后不自动拉起小红书
- `--keep-source-running`：迁移后不自动停源机（**不推荐**）
- `--no-clear-existing`：恢复时不主动清理目标旧数据
- `--no-strict-clone`：临时关闭严格同构迁移（默认不建议）

建议：

- **正常 cutover 推荐始终停源机**
- **正常 cutover 推荐保持 strict clone 默认开启**
- **原代理不可用时，只换同市代理**
- **只让目标机单点上线**
- 首次启动先看首页 / 消息 / 我的，不要立刻做重操作

## 输出位置

默认归档目录：

- `/Users/qian/Downloads/魔云腾/run-logs/xhs-app-backups`

每次备份会生成：

- `xxx-xhs-app-时间戳.tar.gz`
- `xxx-xhs-app-时间戳.manifest.json`

## 说明

1. 这是“小红书应用数据级”备份，不是整机备份。  
2. 默认更适合“保账号/会话 + 应用状态数据”，不是做媒体缓存搬家。  
3. 恢复时优先使用设备 API 上传；若失败，会尝试用本机 `adb push` 兜底，并校验远端文件大小。  
4. 如果目标云机里没安装小红书，或系统权限策略变化，恢复可能失败。  
5. 为了提高可恢复性，建议优先在**相同安卓代际 / 接近机型环境 / 相同小红书版本**之间恢复。  
6. 对“低痕迁移”来说，建议恢复完成后不要再启动源机上的同一个账号，只让目标机单点上线。  
7. 如果只是要保账号/会话，建议先用默认恢复；只有你确定要回放主机机型时，再显式加 `--apply-host-model`。  
