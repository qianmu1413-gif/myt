# A14 Clean Base：BSP 与外部输入契约

状态：`Phase 0 / blocked`。本契约只登记构建所需的来源与验收条件；它不导入旧镜像，不操作云机，也不表示任何输入已经取得。

## 目标与边界

目标是生成一个可重复构建、可审计的 Android 14 基线，用于验证云机系统稳定性和小红书常规使用链路。它不包含规避平台规则、隐藏虚拟化环境、伪造基带/GPS/设备信号，或改变账号风控结果的设计。

现有 Q14/A16 OCI 层、`super.img`、`output.img.gz`、`modelData`、全云机备份只能作为对照证据，不能被当成 A14 Clean Base 的未声明输入或“从零构建”来源。

| 构建口径 | 可以包含 | 不可以声称 |
| --- | --- | --- |
| `full_source`（完全源码） | 已获授权且可构建的 AOSP、内核、设备树、Vendor/HAL、RIL、GNSS、图形、启动/签名和宿主接口源码 | 任何未披露的二进制 Vendor/boot/HAL/blob；缺少任一关键源码时均不可声称完成 |
| `audited_hybrid`（可审计混合） | 源码构建的 AOSP 用户空间，加上逐项获授权、记录分区/版本/SHA-256 的最小 Vendor 二进制输入 | “完全源码”或“无黑盒”；该口径仍依赖授权 BSP/blob 和宿主契约 |

两种口径都必须从空白 userdata 开始，形成唯一的分区输出，而不是堆叠多个动态分区替换层。

## 输入状态规则

权威清单为 [a14_clean_base_inputs.json](/Users/qian/Downloads/魔云腾/configs/a14_clean_base_inputs.json)。每个外部输入都必须包含：

- `required_for`：它阻塞的构建口径；
- `status`：仅可取 `missing`、`received`、`verified`、`rejected`；
- `evidence`：来源、版本、授权与可复现获取记录；
- `sha256`：收到的固定归档/二进制或锁定源快照的 SHA-256；
- `license_or_authority`：修改、构建、部署和必要时分发的明确授权。

`missing` 不得填写来源证据或 SHA-256。`received` 只代表文件到手；只有来源、完整性、授权和最小构建/加载验证均完成后才可改为 `verified`。`verified` 必须同时满足：`evidence` 为非空记录、`sha256` 为 64 位小写十六进制值、`license_or_authority` 非空且不为 `missing`。未验证输入不能进入发布候选物。

对 `aosp14_manifest_and_revision_lock`，`verified` 的 `evidence` 必须是对象，且含 `manifest_lock_path`（相对 AOSP source root）和 `pinned_revision`。其 `sha256` 必须是该 lock 文件的 64 位 SHA-256；该文件必须与同一 source root 中 `repo manifest -r` 的原始输出逐字节一致。构建预检会重算两者哈希，并以完整 token 校验 `pinned_revision`，任一检查失败时不得使用该 manifest 构建。

其中 `reproducible_builder_toolchain_lock` 在标为 `verified` 时，其 `evidence` 必须是对象：含 `builder_image_digest`（`sha256:<64 位十六进制>`）以及 `tools` 映射。映射必须为每个必需工具登记 `expected_version`，并由构建机预检的 `--version` 输出逐项比对；只存在同名命令不构成工具链锁定。

## 阶段门禁

1. **输入门**：对应口径的每项必需输入均为 `verified`。`full_source` 不接受用 blob 替代源码；`audited_hybrid` 仅接受清单中列明、获授权且已哈希的 blob。
2. **构建门**：固定 manifest/revision、可重复 builder、受控签名和分区布局生成 `super.img`、`boot.img`、`init_boot.img`、`vendor_boot.img`、`vbmeta.img`、`userdata.img`，并保存每个输出的 SHA-256 与 SBOM。即使 V3 容器不直接以独立 boot 或 userdata 文件启动，也必须交付它们与容器启动契约的一致性证据，以及空白初始化 userdata 的哈希证据。
3. **系统门**：在隔离测试槽位冷启动，验证启动、存储、网络、电话栈、定位、图形/WebView、媒体和宿主控制接口。失败只记录为系统/BSP/宿主问题，不用运行时伪造数据“补绿”。
4. **业务门**：系统门稳定后再以全新测试数据验证标准安装、登录和正常发布流程；业务结果不反向证明某个未验证 BSP 输入正常。

在输入门未通过前，只允许准备构建基础设施和收集授权材料；不得把旧 Q14/A16 镜像的运行结果作为 A14 Clean Base 的成功证据。

## 交付物和证据

每次候选构建须交付：锁定输入清单、构建命令/环境锁、分区布局、`super.img`/`boot.img`/`init_boot.img`/`vendor_boot.img`/`vbmeta.img`/`userdata.img` 的输出哈希、SBOM、许可证/授权记录与冷启动测试证据。V3 即使不直接从独立 boot 或 userdata 文件启动，也须交付这些文件和实际容器启动链的一致性证据，以及空白初始化 userdata 的哈希。签名私钥不得写入仓库、镜像或此清单；清单只记录密钥托管方式、授权方和公钥/证书指纹。
