# A14 Clean Base 验收规范

## 目的与边界

`A14-Clean-Base` 是面向魔云腾 V3 的 Android 14 清洁、可追溯、可重复基线。它的目标是证明系统和宿主适配的基础能力可靠，供授权的应用兼容性与业务流程测试使用；不用于伪造身份、隐藏真实运行环境、绕过平台规则或规避风控。

本规范不把“能启动小红书”或一次账号操作结果称为环境正常。验收状态必须严格使用下列三个名称：

| 状态 | 可以声明的事实 | 不可以声明的事实 |
| --- | --- | --- |
| `runtime-ready` | 该镜像在指定 V3 测试实例完成一次冷启动，Android 基础能力与运行时预检合格。 | 镜像可长期复用、已经自愈、或小红书业务已验证。 |
| `self-healing-ready` | 独立的新实例、重复冷启动、一键新设备和持续运行后，仍可在**只读**复检中恢复 `runtime-ready`，全程无需人工 ADB/临时脚本修复。 | 任意账号或内容都不会受平台策略影响。 |
| `business publish-proven` | 在用户授权的测试账号、测试内容与指定实例上，完成一次可审计的正常业务链路，并保留结果证据。 | 平台已经认可所有账号、所有网络或所有后续镜像。 |

现有历史成功环境仅可作为对照样本；不得将它的 userdata、账号状态、应用缓存或多层 `super.img` 当作 A14 Clean Base 的输入。分区真相与有效层审计见 [XHS_IMAGE_LAYER_NORMAL_BASE_20260622.md](XHS_IMAGE_LAYER_NORMAL_BASE_20260622.md) 和 [XHS_IMAGE_LAYER_NEW_DEVICE_SELF_HEAL_20260622.md](XHS_IMAGE_LAYER_NEW_DEVICE_SELF_HEAL_20260622.md)。

## 总体停线规则

- 每一道门都必须有对应证据目录、时间戳、镜像 digest/分区哈希、宿主和测试实例标识；缺任一项即为未通过。
- 某门失败即停止进入下一门，先修复同一层的根因。不得用人工 ADB 改写、`/data/local/tmp` 临时脚本、旧数据恢复或换账号来掩盖失败。
- 任何依赖二进制、BSP、HAL、宿主组件均须列出来源、版本、许可证/授权范围、获取方式及 SHA-256。无法追溯的输入不得进入候选镜像。
- 测试环境必须如实暴露其实际状态；不允许为通过验收而伪造电话、位置、图形、网络或设备属性。
- 小红书账号、手机号、cookie、令牌、个人资料、IP 订单和原始抓包不写入镜像、仓库或公开报告。证据仅保留必要的脱敏摘要与受控原件路径。

## Gate 0：构建来源与静态产物

### 目标

证明这是从固定输入重新构建的 Android 14 基线，而不是旧 Q14/V3 镜像、Docker overlay 或 userdata 的重命名副本。

### 必备证据

1. 构建 manifest：AOSP 分支/tag 与 commit、device/vendor/kernel/BSP 来源、各补丁 commit、构建命令、工具链/容器 digest、构建时间与操作者。
2. `SOURCE_MANIFEST.json`：所有源码和二进制依赖的来源、授权范围、版本、SHA-256；若保留厂商 BSP/HAL，必须明确标为“受控二进制依赖”，不得声称全源码自建。
3. 产物 manifest：`boot`、`init_boot`、`vendor_boot`、`super.img`、`vbmeta*`、OCI archive 与空白 userdata 的 SHA-256、大小、分区布局和 Android 14 release 标识。
4. 单层有效分区审计：确认 Android 运行时实际挂载的 `system`、`system_ext`、`product`、`vendor`、`odm` 来自候选 `super.img`，而不是被动态分区遮蔽的 Docker `COPY`。可复用现有层审计和 `lpdump`/`lpunpack` 流程。
5. SBOM 或等价组件清单，以及可重跑的离线构建说明。

### 通过条件

- 可从 manifest 在隔离构建机重复生成同一功能产物；允许构建时间等非确定性字段不同，但必须能解释可预期的哈希差异。
- 没有继承旧账号、应用数据、历史 `modelData`、旧 `output.img.gz` 或叠加的旧 `super.img`。
- 所有 Android 分区版本、SDK、签名/构建标签和容器入口约定彼此一致；任何受控闭源依赖均在 manifest 中显式列出。

### 停线条件

- 无法证明某个分区、HAL 或启动脚本的来源；
- 发现 Docker 覆盖层被 `super.img` 隐藏，或发现多份相互竞争的动态分区；
- 静态审计发现测试账号、应用数据、密钥或隐私数据被打包进镜像。

## Gate 1：V3 导入与启动契约

### 目标

证明候选产物能作为新的 V3 云机镜像被导入、创建和冷启动，不依赖现有成功实例。

### 必备证据

- OCI archive 的 SHA-256、镜像 tag/digest、导入记录和目标宿主返回结果；
- 新建的专用测试实例标识、模型配置、分辨率/DPI/FPS、宿主 API 记录和 ADB 连接记录；
- 从关机到 `sys.boot_completed=1` 的启动日志、耗时和失败重试记录；
- Android 14 build properties、已挂载动态分区、`logcat`/`dmesg` 的脱敏摘要。

### 通过条件

- 从空坑位/新实例导入和创建成功，首次冷启动后 framework 与 V3 控制接口可用。
- 不需要从旧云机复制 userdata、应用目录或临时热修才能达到可连接状态。
- 启动链路只使用 Gate 0 已登记的入口、服务和分区；任何异常重启、分区挂载失败或服务持续崩溃均记录为失败。

### 停线条件

- 只能在已运行的旧实例上工作；
- 需要导入旧 userdata 才能开机，或动态分区/启动镜像与产物 manifest 不匹配；
- V3 创建、冷启动、ADB 或 framework 任一项不稳定。

## Gate 2：`runtime-ready` 基础能力

### 目标

在不登录业务账号前，证明 Android 14 的基础运行能力真实、连贯且可观测。

### 验收矩阵

| 能力 | 必须证明 | 推荐证据 |
| --- | --- | --- |
| Android 与分区 | Android 14、framework、SELinux、动态分区和启动镜像版本一致；无循环崩溃。 | Gate 0 manifest、`getprop`、挂载信息、启动日志。 |
| V3 控制面 | 创建、启动、停止、ADB 和必要的宿主控制接口可用，且参数来源可追溯。 | 宿主 API 摘要、实例元数据、启动记录。 |
| 电话与网络 | Radio/订阅服务存在；SIM/订阅状态、默认数据订阅与移动网络状态彼此一致；网络可解析、可校时且状态真实。 | `tools/xhs_android_env_preflight.py` JSON、连接性与电话服务摘要。 |
| 位置 | 系统位置服务按其真实来源工作，应用可读取一致的位置状态；不得用 mock provider 或伪造最后定位结果通过验收。 | `dumpsys location` 脱敏摘要、预检 JSON、宿主配置来源。 |
| 图形与媒体 | SurfaceFlinger、HWC/gralloc、媒体栈、显示与存储稳定，无持续性严重错误。 | `logcat` 摘要、图形服务状态、启动后稳定性记录。 |
| WebView | 系统 WebView provider 可用、可启动且无反复 provider/渲染错误。 | 预检 JSON、包与 provider 信息、日志摘要。 |

### 命令与证据

安装授权测试应用前，可先保存 Android 基础诊断；安装后以只读方式复验完整矩阵：

```bash
python3 tools/xhs_android_env_preflight.py \
  --serial SERIAL \
  --require-xhs \
  --read-only \
  --strict-reusable \
  --require-q14-identity \
  --expected-location-lat LAT \
  --expected-location-lon LON \
  --expected-location-radius-km 150 \
  --json
```

`--require-xhs` 仅验证安装和运行依赖，不代表账户、发布或平台策略结果。A14 专用启动/运行证据可由 [tools/xhs_q14_reusable_env_runner.py](../tools/xhs_q14_reusable_env_runner.py) 生成；最终确认必须再运行上述 `--read-only` 复检，不能把 runner 的修复动作当作通过证据。

### 通过条件

- 验收矩阵中所有硬失败为零；工具标识为 warning 的项目仅能作为风险记录，不能被人工篡改为绿。
- 无需人工执行 ADB 修复、临时脚本、数据挂载替换或修改应用数据。
- 使用的测试应用为正式来源安装包，版本、签名和 SHA-256 已登记。

### 停线条件

- 电话/移动网络、位置、图形、WebView、时间或动态分区任一硬项失败；
- 以 mock、临时覆写、`/data` 兼容挂载或伪造属性取得“绿色”读数；
- 只能在应用先启动、登录或人工干预后才恢复基础能力。

## Gate 3：`self-healing-ready` 可复用与自愈

### 目标

证明镜像自身和声明的数据模板可在正常生命周期内恢复到 Gate 2，而不是由操作者记忆或一次性的控制命令维持。

### 必做场景

1. 两个相互独立的空白新实例分别通过 Gate 1 和 Gate 2；不得共享 userdata、账号、应用缓存或运行时目录。
2. 每个实例至少完成三次完整冷启动；每次 framework 就绪后立即运行只读严格预检。
3. 在一个新实例执行平台提供的“一键新设备”/等价重新初始化流程后，重新冷启动并运行只读严格预检。
4. 至少持续运行 24 小时，期间记录服务重启、网络变化、位置/图形/电话栈错误；结束时再次只读严格预检。
5. 若镜像声明自愈服务，必须从新建实例的启动链路自动触发，且其代码、输入和日志均在 Gate 0 manifest 中登记；不得依赖人工 ADB 或 `data/local/tmp` 外置脚本。

### 通过条件

- 上述每个节点均复得 `runtime-ready`，并且每份最终 JSON 的 required failures 为空。
- 启动、重置、24 小时运行期间没有人工修复、手工挂载、应用数据恢复或由旧实例拷贝状态。
- 每次验证的镜像 digest、分区哈希、机型配置和宿主版本可比较；出现差异时必须重新进入 Gate 0 或 Gate 1。

### 停线条件

- 任何一次循环后需要人工命令才能恢复；
- 只有第一台、第一次启动或带历史数据的实例通过；
- 任何自愈逻辑改写了未登记的系统状态，或以伪造底层信号作为恢复手段。

## Gate 4：小红书功能验证与 `business publish-proven`

### 前置条件

只有 Gate 3 已通过，且用户明确授权业务测试时，才进入本门。使用用户拥有或明确获授权的测试账号、测试内容和测试坑位；不得使用受限、异常或历史账号作为环境结论，也不得将账号状态写入镜像。

### 验证顺序

1. 记录测试计划：候选镜像 digest、实例 ID、测试账号的受控标识、应用版本、时间段和允许的测试动作。
2. 在动作前、动作后保存只读严格预检。安装状态可使用 `--require-xhs` 检查，但不改变账号或应用数据。
3. 验证应用能正常拉起、授权登录状态可读取、基础页面和所需业务入口可用。若服务端拒绝、限流、要求补充验证或账号本身异常，记录结果并停止，不把它当成镜像修复任务。
4. 如用户授权进行发布测试，只发布非敏感、合规的测试内容；保留用户可见的结果、详情页/有效链接或用户确认，以及发布窗口审计摘要。
5. 使用 [tools/xhs_ctf_audit.py](../tools/xhs_ctf_audit.py) 的 `analyze --mode publish-window` 分析测试窗口。该审计用于发现网络/运行异常，不能替代平台侧的业务结果或合规判断。

### 证据边界

`business publish-proven` 的最低证据是：指定镜像和实例的 Gate 3 证据、动作前后预检 JSON、脱敏发布窗口审计、用户可见结果（或用户确认）以及明确的失败/成功时间线。不得把抓包中的 cookie、令牌、手机号、内容原文或个人资料写入汇总报告。

一次成功只能证明“该账号在该时间、该实例、该内容和该网络条件下完成了该动作”；一次失败也只能证明“该组合失败”。账号历史、内容、操作频率、服务端策略、网络质量、时间段和人工交互均可能影响结果，不能仅凭一个账号或一个结果归因于环境。

如需评估环境相关性，应在用户授权范围内使用预先登记的对照方案：同一已通过镜像的独立实例、独立且合规的测试账号、相同测试步骤和明确的时间窗口。报告只陈述观察结果与未控制变量，不宣称规避或预测平台风控。

### 停线条件

- Gate 3 缺失、过期或与业务测试的镜像/实例不一致；
- 需要修改设备身份、伪造网络/位置/电话状态、绕过验证或使用未授权账号才能继续；
- 没有用户可见结果或无可审计时间线；
- 将一次账号成功或失败外推为所有环境的结论。

## 建议的证据目录与复核

每次候选镜像建立独立目录，例如 `run-logs/a14-clean-base/<candidate>/<timestamp>/`，至少包含：

```text
source_manifest.json
artifact_manifest.json
sbom.*
gate0_static_audit.md
gate1_v3_import_start.json
gate2_runtime_preflight.json
gate3_cold_boot_{1,2,3}.json
gate3_new_device.json
gate3_24h.json
gate4_business_timeline.md
gate4_preflight_{before,after}.json
gate4_publish_window_summary.json
```

原始敏感材料应放在受控访问位置，并由报告引用其路径和校验值，不复制到 Git。每个 Gate 完成后由非实施者复核：核对镜像 digest、命令、JSON、日志时间线及是否存在人工修复；复核者不得通过修改判定字段把失败改为通过。

## 关联工具与文档

- [XHS_SELFBUILT_ANDROID_IMAGE_PLAN.md](XHS_SELFBUILT_ANDROID_IMAGE_PLAN.md)：历史问题与自建镜像边界。
- [XHS_SELFBUILT_PASS_RUNBOOK.md](XHS_SELFBUILT_PASS_RUNBOOK.md)：现有 V3 导入、预检与证据保存流程。
- [XHS_IMAGE_LAYER_NORMAL_BASE_20260622.md](XHS_IMAGE_LAYER_NORMAL_BASE_20260622.md)：动态分区与有效层审计。
- [XHS_IMAGE_LAYER_NEW_DEVICE_SELF_HEAL_20260622.md](XHS_IMAGE_LAYER_NEW_DEVICE_SELF_HEAL_20260622.md)：一键新设备与镜像级修复边界。
- [tools/xhs_android_env_preflight.py](../tools/xhs_android_env_preflight.py)：运行态与严格可复用只读预检。
- [tools/xhs_q14_reusable_env_runner.py](../tools/xhs_q14_reusable_env_runner.py)：A14 启动/运行证据采集辅助；不能替代最终只读复检。
- [tools/xhs_ctf_audit.py](../tools/xhs_ctf_audit.py)：发布窗口网络与运行审计。
- [xhs_app_backup_restore.py](../xhs_app_backup_restore.py)：对应用备份/恢复的受控校验；不得作为清洁底座的输入。

