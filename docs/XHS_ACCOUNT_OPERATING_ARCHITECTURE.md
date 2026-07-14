# 小红书账号调度与私信工作台总体设计（可直接落地版）

> 迁移说明（2026-05-06）：本文保留为历史架构设计参考。正式前端已统一迁移到 `mytxt-ui`，文中的旧 Vue 页面路径只作为能力来源说明，不再作为生产入口或新增开发目标。

> 适用场景：
> - 账号规模：几十到几百个小红书账号
> - 资源形态：一个坑位（slot）可挂多台历史云机，但同一时刻只运行一台
> - 目标：账号资产可视化、私信收件箱可操作、坑位资源可调度、运行中云机实时同步、停机云机保留离线快照

---

## 1. 设计目标

### 1.1 业务目标
1. 以 **账号** 作为业务主视角，而不是以设备作为主视角。
2. 以 **坑位** 作为调度资源主视角，而不是以历史云机记录作为主视角。
3. 只把 **真实私信** 放进收件箱；通知、推荐内容、空壳内容全部分仓处理。
4. 支持几百个账号的分层调度：高优先级实时、普通账号轮询、沉默账号离线归档。
5. 云机运行时做到准实时同步；云机停止时保留最近可靠快照，不把离线数据误当实时数据。

### 1.2 技术目标
1. 明确区分：`slot`、`cloud_instance`、`active_runtime`、`xhs_account`、`conversation`、`message`。
2. 对所有同步动作建立可信来源等级：
   - L1：真实消息库
   - L2：真实系统通知
   - L3：只读缓存/资料快照
3. 所有调度动作必须具备：
   - 幂等性
   - 冷却/backoff
   - 槽位锁（同一坑位一次只跑一个动作）
   - 数据可信度标记
4. 页面显示必须明确区分：
   - 当前运行账号
   - 历史账号
   - 实时数据
   - 快照数据

---

## 2. 当前系统存在的问题（结合现状代码）

当前代码主要问题：

1. `/Users/qian/Downloads/魔云腾/backend/app/models/device.py`
   - 当前只有 `devices`，没有 `slot` / `cloud_instance` / `active_runtime` 概念。
   - 导致“同一坑位下多台历史云机”无法区分当前正在运行的是哪一台。

2. `/Users/qian/Downloads/魔云腾/backend/app/models/account.py`
   - `accounts.device_id` 当前近似为“一账号绑定一设备”，不适合表达账号在多个云机实例之间迁移的历史。

3. `/Users/qian/Downloads/魔云腾/backend/app/models/message_center.py`
   - `xhs_conversations` / `xhs_messages` 当前主要仍绑定 `device_id`，业务主键不够稳定。
   - 应该以 `account_id + peer_user_id + source_key` 为主线，`device_id/cloud_id` 只是采集上下文。

4. `/Users/qian/Downloads/魔云腾/frontend/src/views/MessageCenter.vue`
   - 当前页面已经比以前好，但仍然混合了：账号视角、设备视角、历史会话视角。
   - 对几百个账号场景不够稳定，需要明确拆分为“收件箱 / 账号池 / 坑位监控 / 通知归档”。

---

## 3. 总体架构

```mermaid
flowchart TD
    A[主机接口 /android] --> B[坑位与运行实例识别层]
    B --> C[运行中云机实时同步]
    B --> D[停机云机离线快照层]
    C --> E[账号资料同步]
    C --> F[真实私信同步]
    D --> G[离线资料归档]
    E --> H[账号资产中心]
    F --> I[私信收件箱]
    G --> H
    H --> J[调度器]
    I --> J
    J --> K[坑位任务编排]
    K --> B
```

### 核心原则
- **业务层按账号组织**
- **资源层按坑位组织**
- **采集层按运行实例组织**
- **实时与离线严格分层**

---

## 4. 领域模型设计

### 4.1 新增核心表一：`slots`

表示“坑位”。

| 字段 | 类型 | 说明 |
|---|---|---|
| id | int PK | 坑位主键 |
| slot_code | varchar(64) unique | 坑位编码，如 `slot-001` |
| slot_name | varchar(100) | 显示名，如 `坑位1` |
| host_ip | varchar(64) | 所属宿主机 IP |
| index_num | int | 主机接口中的 `indexNum` |
| enabled | bool | 是否启用 |
| active_cloud_instance_id | int nullable | 当前运行云机实例 |
| last_runtime_seen_at | datetime | 最近看到该坑位运行实例的时间 |
| last_sync_status | varchar(32) | 最近同步状态 |
| metadata_json | json | 附加信息 |
| created_at | datetime | 创建时间 |
| updated_at | datetime | 更新时间 |

#### 设计规则
- `(host_ip, index_num)` 唯一。
- 一个坑位可以有多台历史云机实例。
- 同一时刻 `active_cloud_instance_id` 只允许指向一台运行中云机。

---

### 4.2 新增核心表二：`cloud_instances`

表示坑位下的“云机实例历史”。

| 字段 | 类型 | 说明 |
|---|---|---|
| id | int PK | 云机实例主键 |
| slot_id | FK slots.id | 所属坑位 |
| cloud_provider_id | varchar(128) unique | 主机接口返回的实例 id |
| cloud_name | varchar(255) | 云机名 |
| api_version | varchar(16) | v2/v3 |
| api_port | int | API 端口 |
| adb_port | int | ADB 端口 |
| runtime_ip | varchar(64) | 云机内部 IP |
| host_ip | varchar(64) | 宿主机 IP |
| status | varchar(32) | running/exited/error |
| is_running | bool | 当前是否运行 |
| model_name | varchar(128) | 机型 |
| image_name | varchar(255) | 母镜像 |
| created_at_provider | datetime | 主机侧创建时间 |
| started_at_provider | datetime | 主机侧启动时间 |
| finished_at_provider | datetime | 主机侧停止时间 |
| last_seen_at | datetime | 最近同步到主机信息时间 |
| metadata_json | json | 原始接口字段 |
| created_at | datetime | 创建时间 |
| updated_at | datetime | 更新时间 |

#### 设计规则
- `cloud_provider_id` 作为实例真主键。
- `slot_id + cloud_name` 建索引。
- `api_port` 仅表示当前映射的端口，不作为业务唯一主键。

---

### 4.3 新增核心表三：`account_runtime_bindings`

表示“账号在某时段跑在哪个坑位/哪台云机上”。

| 字段 | 类型 | 说明 |
|---|---|---|
| id | int PK | 主键 |
| account_id | FK accounts.id | 小红书账号 |
| slot_id | FK slots.id | 所属坑位 |
| cloud_instance_id | FK cloud_instances.id | 所属云机实例 |
| bind_reason | varchar(32) | register/import/manual/sync_detected |
| is_current | bool | 是否当前绑定 |
| confidence | int | 0-100 可信度 |
| started_at | datetime | 绑定开始时间 |
| ended_at | datetime nullable | 绑定结束时间 |
| metadata_json | json | 来源细节 |
| created_at | datetime | 创建时间 |
| updated_at | datetime | 更新时间 |

#### 设计规则
- 同一账号只能有一个 `is_current = true`。
- 同一运行实例通常只对应一个“当前账号”，但允许保留历史切换记录。

---

### 4.4 扩展现有 `accounts`

保留现有 `/Users/qian/Downloads/魔云腾/backend/app/models/account.py`，但建议补充以下字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| account_state | varchar(32) | `new/warming/active/pending_reply/cooldown/risk_hold/archived` |
| last_message_at | datetime | 最近私信时间 |
| unread_message_count | int | 当前未读条数 |
| last_runtime_slot_id | int nullable | 最近运行所在坑位 |
| last_runtime_cloud_id | int nullable | 最近运行实例 |
| data_freshness | varchar(16) | realtime/cached/offline/stale |
| profile_source | varchar(32) | mmkv/prefs/db/manual |
| last_profile_source_at | datetime | 最近资料来源时间 |

#### 账号状态机定义
- `new`：新注册成功，待首轮资料确认
- `warming`：养号阶段
- `active`：正常运营
- `pending_reply`：存在待处理私信
- `cooldown`：低频轮询
- `risk_hold`：风险暂停
- `archived`：长期不活跃，仅保留快照

---

### 4.5 调整现有 `xhs_conversations`

保留表名，但补强语义：

新增字段建议：

| 字段 | 类型 | 说明 |
|---|---|---|
| slot_id | FK slots.id nullable | 采集时所属坑位 |
| cloud_instance_id | FK cloud_instances.id nullable | 采集时所属云机实例 |
| conversation_type | varchar(32) | private_message / notification / archive |
| source_confidence | int | 0-100 |
| is_realtime | bool | 是否来自实时链路 |
| is_archived | bool | 是否归档 |
| queue_state | varchar(32) | inbox/pending_reply/overdue/followup/archive |
| last_operator_action_at | datetime | 最近处理时间 |
| reply_needed | bool | 是否待回复 |
| reply_deadline_at | datetime | 超时阈值 |

#### 唯一键建议
从：
- `(device_id, conversation_key)`

演进为：
- `(account_id, conversation_key, source)`

`device_id/cloud_instance_id` 只是“采集上下文”，不是业务唯一键。

---

### 4.6 调整现有 `xhs_messages`

新增字段建议：

| 字段 | 类型 | 说明 |
|---|---|---|
| slot_id | FK slots.id nullable | 采集时坑位 |
| cloud_instance_id | FK cloud_instances.id nullable | 采集时云机实例 |
| dedupe_hash | varchar(128) | 幂等去重哈希 |
| content_summary | varchar(255) | 摘要 |
| source_confidence | int | 0-100 |
| ingestion_mode | varchar(32) | realtime_notification / full_db / cache_restore |

#### 去重策略
优先使用：
- `message_key`

兜底：
- `sha256(account_id + peer_user_id + sender_user_id + sent_at + content_text)`

---

### 4.7 新增 `sync_snapshots`

统一记录资料快照与私信快照，支持停机后查看。

| 字段 | 类型 | 说明 |
|---|---|---|
| id | int PK | 主键 |
| snapshot_type | varchar(32) | account_profile / message_state / runtime_state |
| slot_id | int nullable | 坑位 |
| cloud_instance_id | int nullable | 云机实例 |
| account_id | int nullable | 账号 |
| freshness | varchar(16) | realtime/cached/offline/stale |
| source | varchar(32) | db/notification/mmkv/prefs/manual |
| snapshot_json | json | 快照内容 |
| snapshot_hash | varchar(128) | 快照去重 |
| captured_at | datetime | 采集时间 |
| created_at | datetime | 创建时间 |

#### 用途
- 云机停机后仍可展示“最近一次同步成功的账号资料/消息摘要”。
- 页面明确标记“这是离线快照，不是实时数据”。

---

## 5. 数据可信度设计

### 5.1 可信度等级
| 等级 | 分数 | 来源 | 用途 |
|---|---:|---|---|
| A | 90-100 | 真实消息库、可靠 SQLCipher 解库 | 真实收件箱 |
| B | 70-89 | 真实系统通知 + owner/account 映射成功 | 准实时提醒 |
| C | 40-69 | MMKV/prefs/缓存头像/离线快照 | 账号资料展示 |
| D | 0-39 | 文本推测/模糊匹配/杂项候选 | 不进主工作台 |

### 5.2 页面展示原则
- **收件箱**：只允许 A/B 级会话进入。
- **账号池**：允许 A/B/C 级资料展示，但要标 freshness。
- **通知归档**：B/C 级允许归档。
- **绝不把 D 级资料放进主私信工作台。**

---

## 6. 调度系统设计

### 6.1 调度目标
让几百个账号在有限坑位资源下，实现：
- 待回复账号优先
- 活跃账号次优先
- 新注册号首轮同步优先
- 沉默账号低频校准

### 6.2 调度实体

#### `scheduler_jobs`
| 字段 | 类型 | 说明 |
|---|---|---|
| id | int PK | 主键 |
| job_type | varchar(32) | reply_sync/profile_sync/warming/publish/interact/archive_scan |
| priority | int | 数值越大优先级越高 |
| account_id | int nullable | 针对账号 |
| slot_id | int nullable | 指定坑位 |
| preferred_slot_id | int nullable | 优先坑位 |
| status | varchar(32) | pending/running/success/failed/cancelled |
| dedupe_key | varchar(128) | 幂等键 |
| payload_json | json | 任务参数 |
| run_after | datetime | 允许开始时间 |
| started_at | datetime | 开始时间 |
| finished_at | datetime | 完成时间 |
| retry_count | int | 重试次数 |
| max_retry | int | 最大重试 |
| last_error | varchar(500) | 最近错误 |
| created_at | datetime | 创建时间 |
| updated_at | datetime | 更新时间 |

#### `slot_locks`
| 字段 | 类型 | 说明 |
|---|---|---|
| slot_id | PK/FK | 坑位 |
| locked_by_job_id | int | 占用任务 |
| lock_reason | varchar(64) | 锁原因 |
| lock_until | datetime | 锁过期 |
| heartbeat_at | datetime | 心跳 |

### 6.3 优先级规则
| 优先级 | 任务 |
|---:|---|
| 100 | 待回复私信实时处理 |
| 90 | 新私信命中后的定向增量同步 |
| 80 | 新注册账号首轮资料确认 |
| 70 | 风险账号人工校验 |
| 60 | 普通活跃账号轮询 |
| 50 | 养号任务 |
| 30 | 离线资料校准 |
| 10 | 归档扫描 / 清理 |

### 6.4 调度策略
1. 先选可运行坑位。
2. 每个坑位同一时间只能执行一个任务。
3. 如果账号已有“最近运行坑位”，优先回到原坑位，减少切机成本。
4. 运行中云机优先复用，避免频繁启动/停止。
5. 连续失败的坑位/云机进入冷却。

### 6.5 三层同步策略

#### L1：实时层（运行中云机）
- 扫描频率：2~5 秒
- 仅针对 `running` 云机
- 优先动作：
  - 通知检测
  - 定向消息增量同步
  - WebSocket 推送

#### L2：增量层（活跃账号）
- 扫描频率：1~15 分钟
- 仅针对：
  - 最近 24 小时活跃账号
  - 资料缺失账号
  - 最近有私信账号

#### L3：校准层（全量）
- 扫描频率：1 小时 / 每天
- 功能：
  - 修正账号头像/昵称
  - 修正错绑定
  - 清理失效会话
  - 更新离线快照

---

## 7. 云机停止时是否还能获取信息

### 7.1 能获取的
1. 最近一次同步成功的账号资料
2. 最近一次同步成功的会话摘要
3. 最近一次同步成功的消息明细
4. 宿主机可导出的离线数据（如备份、导出包、缓存文件）

### 7.2 不能保证实时获取的
1. 新收到但尚未同步的私信
2. 当前前台通知状态
3. 当前运行态特有的状态信息

### 7.3 正确处理方式
- **运行中云机**：提供实时/准实时数据
- **停止云机**：只展示“最近快照 + freshness 标记”

### 7.4 freshness 标记规范
| 值 | 说明 |
|---|---|
| realtime | 运行中 + 最新同步成功 |
| cached | 运行中但本次回退缓存 |
| offline | 云机已停机，仅展示离线快照 |
| stale | 超过 freshness SLA，提示过期 |

---

## 8. 页面设计（最终版）

### 8.1 页面一：收件箱 `/inbox`

#### 目标
客服/运营处理真实私信。

#### 布局
- 左栏：账号队列
- 中栏：该账号下的私信会话
- 右栏：消息详情 + 回复区

#### 左栏账号项显示
- 头像
- 昵称
- UID
- 当前坑位
- 当前运行状态
- 未读数
- 最近消息时间
- freshness 标签

#### 中栏会话项显示
- 对方头像
- 对方昵称
- 对方 UID
- 最后一条消息摘要
- 时间
- 未读数
- 标签：待回复 / 超时 / 已归档 / 快照

#### 右栏详情显示
- 消息时间线
- 快捷回复
- 模板插入
- 客户资料
- 客户备注
- 自动回访
- 当前数据来源说明

#### 收件箱筛选器
- 只看待回复
- 只看未读
- 只看超时
- 只看实时
- 只看某坑位
- 只看某状态账号

---

### 8.2 页面二：账号池 `/accounts-pool`

#### 目标
管理所有账号资产。

#### 列表列建议
- 头像
- 昵称 / UID
- 账号状态
- 风险等级
- 当前坑位
- 当前运行云机
- 最近私信时间
- 最近同步时间
- freshness
- 标签

#### 支持操作
- 修改标签
- 修改备注
- 风险冻结
- 进入收件箱
- 查看历史运行记录
- 查看资料来源

---

### 8.3 页面三：坑位监控 `/slots`

#### 目标
看资源侧运行情况。

#### 每个坑位卡片显示
- 坑位编号
- 当前运行云机名
- 当前账号头像/昵称/UID
- 云机状态
- 最近探活时间
- 最近同步状态
- 当前占用任务
- 最近错误

#### 操作
- 启动 / 停止 / 重启当前云机
- 切换云机实例
- 绑定优先账号
- 查看坑位历史

---

### 8.4 页面四：通知归档 `/notifications-archive`

#### 目标
隔离系统通知、推荐内容、弱可信内容。

#### 规则
- 永远不进入主收件箱
- 只作审计与回溯
- 可手工提升为“待确认线索”

---

## 9. API 设计（可直接落地）

### 9.1 坑位 API
- `GET /api/v1/slots`
- `GET /api/v1/slots/{slot_id}`
- `GET /api/v1/slots/{slot_id}/history`
- `POST /api/v1/slots/{slot_id}/activate-cloud`
- `POST /api/v1/slots/{slot_id}/refresh-runtime`

### 9.2 云机实例 API
- `GET /api/v1/cloud-instances`
- `GET /api/v1/cloud-instances?slot_id=1`
- `GET /api/v1/cloud-instances/running`
- `POST /api/v1/cloud-instances/sync-official`

### 9.3 账号池 API
- `GET /api/v1/accounts-pool`
- `GET /api/v1/accounts/{account_id}/runtime-history`
- `GET /api/v1/accounts/{account_id}/snapshots`
- `POST /api/v1/accounts/{account_id}/mark-risk`
- `POST /api/v1/accounts/{account_id}/bind-preferred-slot`

### 9.4 收件箱 API
- `GET /api/v1/inbox/overview`
- `GET /api/v1/inbox/accounts`
- `GET /api/v1/inbox/conversations?account_id=...`
- `GET /api/v1/inbox/conversations/{conversation_id}/messages`
- `POST /api/v1/inbox/conversations/{conversation_id}/reply`
- `POST /api/v1/inbox/conversations/{conversation_id}/note`
- `POST /api/v1/inbox/conversations/{conversation_id}/followup`

### 9.5 调度 API
- `GET /api/v1/scheduler/jobs`
- `POST /api/v1/scheduler/jobs`
- `POST /api/v1/scheduler/jobs/{job_id}/cancel`
- `GET /api/v1/scheduler/slots-status`
- `GET /api/v1/scheduler/queue`

### 9.6 同步 API
- `POST /api/v1/sync/runtime-profiles`
- `POST /api/v1/sync/runtime-messages`
- `POST /api/v1/sync/account/{account_id}`
- `POST /api/v1/sync/slot/{slot_id}`
- `POST /api/v1/sync/running-only`

---

## 10. WebSocket 事件设计

建议统一到：`/api/v1/ws/inbox`

事件类型：
- `runtime.changed`
- `account.profile.updated`
- `conversation.updated`
- `message.new`
- `queue.changed`
- `slot.status.changed`
- `scheduler.job.changed`

事件载荷标准字段：
- `event_type`
- `occurred_at`
- `slot_id`
- `cloud_instance_id`
- `account_id`
- `conversation_id`
- `payload`

---

## 11. 服务拆分设计（后端）

### 11.1 `slot_runtime_service.py`
职责：
- 从主机 `/android` 识别当前 running 云机
- 维护 `slots.active_cloud_instance_id`
- 更新 `cloud_instances`

### 11.2 `account_binding_service.py`
职责：
- 识别当前运行云机对应哪个账号
- 维护 `account_runtime_bindings`
- 修复错绑定

### 11.3 `inbox_sync_service.py`
职责：
- 真实消息库同步
- 通知同步
- 会话/消息去重
- 收件箱入队

### 11.4 `offline_snapshot_service.py`
职责：
- 保存离线快照
- 提供停机后展示资料

### 11.5 `scheduler_service.py`
职责：
- 任务优先级排序
- 坑位锁管理
- 冷却/backoff
- 调度执行

### 11.6 `account_pool_service.py`
职责：
- 账号资产视图聚合
- 风险状态/标签/备注管理

---

## 12. 与当前代码的兼容落地方案

### 第一阶段：兼容增强（不推翻现有表）
先保留现有：
- `devices`
- `accounts`
- `xhs_conversations`
- `xhs_messages`

新增：
- `slots`
- `cloud_instances`
- `account_runtime_bindings`
- `sync_snapshots`
- `scheduler_jobs`
- `slot_locks`

同时在服务层引入“新真相源”：
- 运行中云机以主机 `/android?running=true` 为准
- `devices` 退化为兼容视图，不再作为唯一真实来源

### 第二阶段：视图切换
页面逐步从：
- `devices + accounts + conversations`

切到：
- `slots + cloud_instances + accounts + inbox`

### 第三阶段：旧接口兼容
保留旧接口给旧页面使用，但新页面改走：
- `/slots`
- `/cloud-instances`
- `/inbox`
- `/scheduler`

---

## 13. 直接可实施的数据库迁移清单

### 13.1 新增表
1. `slots`
2. `cloud_instances`
3. `account_runtime_bindings`
4. `sync_snapshots`
5. `scheduler_jobs`
6. `slot_locks`

### 13.2 现有表新增字段
#### `accounts`
- `account_state`
- `last_message_at`
- `unread_message_count`
- `last_runtime_slot_id`
- `last_runtime_cloud_id`
- `data_freshness`
- `profile_source`
- `last_profile_source_at`

#### `xhs_conversations`
- `slot_id`
- `cloud_instance_id`
- `conversation_type`
- `source_confidence`
- `is_realtime`
- `is_archived`
- `queue_state`
- `last_operator_action_at`
- `reply_needed`
- `reply_deadline_at`

#### `xhs_messages`
- `slot_id`
- `cloud_instance_id`
- `dedupe_hash`
- `content_summary`
- `source_confidence`
- `ingestion_mode`

---

## 14. 页面可直接实施的功能清单

### 14.1 收件箱 MVP
- [ ] 左侧账号队列
- [ ] 中间会话列表
- [ ] 右侧消息详情
- [ ] 只显示真实私信
- [ ] 只显示当前运行账号
- [ ] 实时未读刷新
- [ ] 快捷回复框
- [ ] 备注功能
- [ ] 客户资料抽屉

### 14.2 账号池 MVP
- [ ] 账号卡片/表格
- [ ] 头像/昵称/UID
- [ ] 当前坑位
- [ ] 当前运行实例
- [ ] freshness 标记
- [ ] 风险等级/标签/备注

### 14.3 坑位监控 MVP
- [ ] 坑位列表
- [ ] 当前运行云机
- [ ] 当前账号
- [ ] 最近同步状态
- [ ] 启停控制

### 14.4 调度中心 MVP
- [ ] 任务队列
- [ ] 坑位锁状态
- [ ] 任务优先级
- [ ] 冷却中状态
- [ ] 最近失败原因

---

## 15. 实施顺序（推荐）

### Phase 1：资源真相层
1. 建 `slots`
2. 建 `cloud_instances`
3. 建 `slot_runtime_service`
4. 把当前 running 云机识别稳定下来

### Phase 2：账号绑定层
1. 建 `account_runtime_bindings`
2. 把账号资料同步改成绑定到 `slot + cloud_instance`
3. 修复当前账号归属逻辑

### Phase 3：收件箱重构
1. 改 `xhs_conversations/xhs_messages` 语义
2. 新建 `/inbox` API
3. 重做收件箱三栏 UI

### Phase 4：调度器
1. 建 `scheduler_jobs`
2. 建 `slot_locks`
3. 实现优先级队列 + 槽位锁
4. 支持几百账号分层调度

### Phase 5：离线快照
1. 建 `sync_snapshots`
2. 运行中实时更新
3. 停机后展示最近快照

---

## 16. 验收标准

### 数据层
- 一个坑位可以挂多个云机实例
- 但系统任意时刻只能识别一个 `active runtime`
- 账号绑定历史可追踪
- 私信/消息去重稳定

### 页面层
- 收件箱中不出现非真实私信
- 停机云机不会伪装成实时在线
- 账号、坑位、云机对应关系可一眼看懂

### 调度层
- 同一坑位一次只跑一个任务
- 几百账号下不会全量乱扫
- 高优先级账号能抢占低优先级轮询

### 运行层
- 实时同步只针对运行中的云机
- 停机云机只展示快照
- 所有页面都能标识 freshness 和 source_confidence

---

## 17. 结论

最适合当前业务的最终形态是：

**账号驱动 + 坑位调度 + 云机实例承载 + 实时/离线分层同步。**

不是“设备管理系统”，而是“账号运营与私信调度系统”。

---

## 18. 下一步直接开发建议

下一步开发顺序严格建议：

1. 先做 `slots` / `cloud_instances` / `account_runtime_bindings`
2. 再做新的 `/inbox` 收件箱接口
3. 再重做前端收件箱三栏页
4. 最后做调度器与离线快照

如果继续开发，应直接从以下文件开始新增/修改：
- `/Users/qian/Downloads/魔云腾/backend/app/models/slot.py`
- `/Users/qian/Downloads/魔云腾/backend/app/models/cloud_instance.py`
- `/Users/qian/Downloads/魔云腾/backend/app/models/account_runtime_binding.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/slot_runtime_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/account_binding_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/inbox_sync_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/api/v1/inbox.py`
- `/Users/qian/Downloads/魔云腾/frontend/src/views/InboxWorkbench.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/views/SlotMonitor.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/views/AccountPool.vue`
