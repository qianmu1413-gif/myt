# 小红书内容工坊一体化设计方案（可直接落地版）

> 迁移说明（2026-05-06）：本文保留为历史产品设计参考。正式前端已统一迁移到 `mytxt-ui`，文中的 `frontend/*.vue` 路径只代表旧 Vue 实现线索，不再作为生产入口或新增开发目标。

> 目标：把你现有的「找对标 → 分析为什么会爆 → 创新生成新笔记 → AI 生图/封面 → 指定账号发布 → 复盘」整成 **一条连续工作流**，而不是散落在多个页面和旧原型里。

---

## 1. 设计结论

### 1.1 一句话结论

在现有魔云腾主系统内新增一个统一的 **内容工坊 Content Studio**，将：

- 旧项目 `/Users/qian/Downloads/魔云腾/xiaohongshu-creator`
  - 里的 **对标导入、人设提取、AI 写笔记、移动端预览、单账号指派体验**
- 与主系统已有能力
  - `/Users/qian/Downloads/魔云腾/backend/app/api/v1/covers.py`
  - `/Users/qian/Downloads/魔云腾/backend/app/api/v1/account_ops.py`
  - `/Users/qian/Downloads/魔云腾/frontend/src/views/ContentStudio.vue`

合并成一个面向内容运营的统一工作台。

### 1.2 最重要的落地原则

1. **不继续维护独立 React 原型作为正式生产系统**  
   旧项目只迁移：
   - prompt 设计
   - 交互流程
   - 草稿预览思路
   - 对标分析思路  
   不迁移：
   - 前端直连数据库
   - 前端保存密钥
   - Supabase 独立数据体系

2. **发布链路继续复用现有魔云腾单账号发布机制**  
   即继续使用：
   - `note_publish_dispatches`
   - `/api/v1/account-ops/publish-direct`
   - `/api/v1/account-ops/publish-direct/status`

3. **封面/生图复用现有 covers 能力**  
   即继续使用：
   - `/api/v1/covers/strategy/generate`
   - `/api/v1/covers/analyze-image`
   - `/api/v1/covers/generate-images`
   - `/api/v1/covers/render`
   - `/api/v1/covers/export`

4. **新增的内容工坊只补“内容资产层”和“创作编排层”**  
   不重复造已存在的发布/封面轮子。

---

## 2. 现状盘点与复用映射

## 2.1 旧项目里值得复用的能力

### A. 对标链接提取 + 笔记拉取

- `/Users/qian/Downloads/魔云腾/xiaohongshu-creator/services/xhsService.ts`

可复用思路：

- 从一段文本中抽取小红书链接
- 拉取笔记标题、正文、图片、作者信息
- 支持批量导入参考笔记

### B. 风格提取 / 人设提取

- `/Users/qian/Downloads/魔云腾/xiaohongshu-creator/components/PersonaTrainer.tsx`
- `/Users/qian/Downloads/魔云腾/xiaohongshu-creator/services/geminiService.ts`
- `/Users/qian/Downloads/魔云腾/xiaohongshu-creator/constants.ts`

可复用思路：

- 从多篇样本里抽取
  - 语气
  - 高频词
  - emoji 习惯
  - 结构模板
  - 写作规则

### C. AI 写笔记 + 多方案

- `/Users/qian/Downloads/魔云腾/xiaohongshu-creator/components/Workstation.tsx`

可复用思路：

- 结合资料、风格、人设生成 1/3/5 个方案
- 自动把最佳方案塞进预览区

### D. 移动端预览 + 单账号发布体验

- `/Users/qian/Downloads/魔云腾/xiaohongshu-creator/components/MobilePreview.tsx`
- `/Users/qian/Downloads/魔云腾/xiaohongshu-creator/services/moyuntengPublishService.ts`

可复用思路：

- 标题字数/正文字数约束
- 预览态
- 选择唯一账号
- 失败重试原账号

## 2.2 主系统里已经存在的能力

### A. 单账号指派发布能力

- 后端：`/Users/qian/Downloads/魔云腾/backend/app/api/v1/account_ops.py`
- 前端：`/Users/qian/Downloads/魔云腾/frontend/src/views/ContentStudio.vue`（发布与预览 Tab）

已具备：

- 获取可发布账号
- 单笔记单账号指派
- 状态回写
- 失败重试
- 记录列表

### B. AI 封面 / 生图能力

- 后端：`/Users/qian/Downloads/魔云腾/backend/app/api/v1/covers.py`
- 服务：`/Users/qian/Downloads/魔云腾/backend/app/services/cover_manager.py`
- 模型：`/Users/qian/Downloads/魔云腾/backend/app/models/cover.py`

已具备：

- 项目
- 参考图分析
- 标题策略
- 底图生成
- 渲染
- 导出

---

## 3. 目标产品形态

## 3.1 新增统一入口

### 前端路由

新增：

- `/content-studio`

兼容旧入口：

- `/ai-publish` 保留，但重定向到 `/content-studio?tab=publish`
- `/ai-publish-legacy` 保留，但重定向到 `/content-studio?tab=publish`

### 左侧导航文案调整

当前统一入口：

- `内容工坊`

说明文案：

- `对标分析、AI写笔记、AI封面、账号指派、复盘沉淀`

## 3.2 页面结构

统一一个大页面，内部使用顶部 Tab：

1. **项目**
2. **对标库**
3. **创作台**
4. **封面工坊**
5. **发布记录**
6. **复盘**

---

## 4. 核心工作流

```mermaid
flowchart LR
A["新建内容项目"] --> B["导入对标笔记"]
B --> C["AI分析为什么会爆"]
C --> D["形成本次创新简报"]
D --> E["AI生成多版笔记"]
E --> F["选中一版并人工改稿"]
F --> G["生成正文配图 / 封面"]
G --> H["移动端预览校验"]
H --> I["选择唯一账号指派发布"]
I --> J["回写发布状态"]
J --> K["效果复盘与模板沉淀"]
K --> B
```

---

## 5. 业务对象设计

## 5.1 项目 Project

一个项目对应一次内容主题或一个系列主题。

例子：

- 减脂早餐系列
- AI 副业系列
- 护肤避坑系列

项目下挂：

- 对标笔记
- 分析结果
- 人设
- 创新简报
- 草稿
- 封面
- 发布记录

## 5.2 对标笔记 Reference Note

不是单纯存 URL，而是结构化存：

- 原始链接
- 笔记 ID
- 作者
- 标题
- 正文
- 配图
- 互动指标
- 原始返回 payload

## 5.3 对标分析 Reference Analysis

分析目标不是“复刻”，而是提炼：

- 爆点钩子
- 受众命中点
- 情绪触发点
- 信任建立方式
- 文案结构
- 视觉结构
- 可借鉴元素
- 禁止照搬元素
- 创新方向

## 5.4 人设 Persona

来源：

- 手工创建
- 从多篇爆文样本提取
- 从项目内沉淀

## 5.5 创新简报 Creative Brief

这是整个内容工坊的关键中间层。

它把：

- 对标分析
- 人设
- 目标人群
- 变现目标
- 期望风格

统一收敛成 AI 可执行的创作输入。

## 5.6 草稿 Draft

一条草稿就是一篇可发布笔记，必须有稳定业务 ID：

- `client_note_id`

这个 ID 与现有 `note_publish_dispatches.client_note_id` 对齐，作为内容工坊和发布中心的贯通主键。

## 5.7 发布记录 Dispatch Record

继续复用现有 `note_publish_dispatches`。

内容工坊里不重复建发布主表，只在草稿里保存：

- 当前状态快照
- 关联的 `client_note_id`

---

## 6. 数据库设计

> 新增表只覆盖“内容资产层”。  
> 发布表继续复用现有 `note_publish_dispatches`。

## 6.1 新增表总览

建议新增 6 张表：

1. `content_projects`
2. `content_reference_notes`
3. `content_reference_analyses`
4. `content_personas`
5. `content_creative_briefs`
6. `content_drafts`

如需版本管理，再加：

7. `content_draft_versions`

## 6.2 表结构建议

### A. `content_projects`

| 字段 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 主键 |
| name | VARCHAR(120) | 项目名 |
| platform | VARCHAR(32) | 默认 `xiaohongshu` |
| status | VARCHAR(32) | draft/active/archived |
| track | VARCHAR(100) | 赛道 |
| target_audience | VARCHAR(255) | 目标人群 |
| goal | VARCHAR(255) | 目标，如涨粉/转化 |
| brand_config_json | JSON | 品牌配置 |
| strategy_config_json | JSON | 默认创作策略 |
| created_at | DATETIME | 创建时间 |
| updated_at | DATETIME | 更新时间 |

### B. `content_reference_notes`

| 字段 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 主键 |
| project_id | INTEGER FK | 所属项目 |
| source_url | VARCHAR(1000) | 原始链接 |
| source_note_id | VARCHAR(64) | 原笔记 ID |
| author_name | VARCHAR(255) | 作者昵称 |
| author_id | VARCHAR(100) | 作者 ID |
| title | VARCHAR(255) | 标题 |
| body_text | TEXT | 正文 |
| cover_image_url | VARCHAR(1000) | 封面图 |
| image_urls_json | JSON | 图片列表 |
| engagement_json | JSON | 点赞/收藏/评论 |
| tags_json | JSON | 识别标签 |
| raw_payload_json | JSON | 原始数据 |
| created_at | DATETIME | 创建时间 |

索引建议：

- `idx_content_reference_notes_project_id`
- `idx_content_reference_notes_source_note_id`

### C. `content_reference_analyses`

| 字段 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 主键 |
| project_id | INTEGER FK | 所属项目 |
| reference_note_id | INTEGER FK | 对标笔记 |
| analysis_type | VARCHAR(32) | boom/style/innovation |
| summary | VARCHAR(255) | 摘要 |
| analysis_json | JSON | 结构化分析 |
| created_at | DATETIME | 创建时间 |

`analysis_json` 建议结构：

```json
{
  "hook_type": "数字型/避坑型/对比型/情绪型/反差型",
  "target_audience": "谁会被打动",
  "emotional_trigger": "焦虑/希望/反差/省钱/效率",
  "trust_signal": "亲测/踩坑/案例/清单/数据",
  "content_structure": "开头-主体-结尾",
  "visual_traits": ["大字压图", "留白", "人物半身"],
  "explosion_hypothesis": "为什么会爆",
  "reusable_patterns": ["可借鉴点1", "可借鉴点2"],
  "forbidden_copy_points": ["不能照搬点1"],
  "innovation_angles": ["创新方向1", "创新方向2", "创新方向3"]
}
```

### D. `content_personas`

| 字段 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 主键 |
| project_id | INTEGER FK NULL | 可为空，支持共享 |
| name | VARCHAR(120) | 人设名 |
| tone | VARCHAR(120) | 语气标签 |
| keywords_json | JSON | 高频词 |
| emoji_density | VARCHAR(120) | emoji 规律 |
| structure | VARCHAR(255) | 内容结构 |
| prompt_text | TEXT | 人设写作指令 |
| source_type | VARCHAR(32) | manual/extracted |
| source_reference_id | INTEGER NULL | 来源对标 |
| is_shared | BOOLEAN | 是否共享 |
| created_at | DATETIME | 创建时间 |
| updated_at | DATETIME | 更新时间 |

### E. `content_creative_briefs`

| 字段 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 主键 |
| project_id | INTEGER FK | 所属项目 |
| name | VARCHAR(120) | 简报名称 |
| selected_reference_ids_json | JSON | 选中的对标 |
| persona_id | INTEGER NULL | 选中人设 |
| brief_json | JSON | 创新简报结构化内容 |
| created_at | DATETIME | 创建时间 |
| updated_at | DATETIME | 更新时间 |

`brief_json` 建议结构：

```json
{
  "topic": "本次选题",
  "goal": "涨粉/引流/成交",
  "audience": "目标人群",
  "innovation_strategy": "借结构不借内容/借情绪不借案例",
  "must_include": ["必须出现的卖点"],
  "must_avoid": ["不能写的内容"],
  "tone": "闺蜜感/专业感/反差感",
  "content_type": "清单/避坑/对比/经验",
  "length_target": 300,
  "cta_style": "收藏/评论/私信",
  "evidence_style": "案例/踩坑/清单/步骤"
}
```

### F. `content_drafts`

| 字段 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 主键 |
| project_id | INTEGER FK | 所属项目 |
| creative_brief_id | INTEGER NULL | 来源简报 |
| persona_id | INTEGER NULL | 来源人设 |
| client_note_id | VARCHAR(191) UNIQUE | 与 dispatch 表打通 |
| title | VARCHAR(255) | 标题 |
| body_text | TEXT | 正文 |
| topics_json | JSON | 话题 |
| cover_image_url | VARCHAR(1000) | 封面 |
| image_urls_json | JSON | 配图 |
| cover_generation_meta_json | JSON | 封面生成元数据 |
| status | VARCHAR(32) | draft/ready/dispatched/published/failed/archived |
| source_type | VARCHAR(32) | ai/manual/duplicate |
| version_no | INTEGER | 当前版本号 |
| folder | VARCHAR(120) | 分类 |
| dispatch_status | VARCHAR(32) | UI 快照 |
| dispatch_account_id | INTEGER NULL | 指派账号 |
| dispatch_account_name | VARCHAR(255) NULL | 指派账号名 |
| dispatch_error | VARCHAR(1000) NULL | 错误信息 |
| note_link | VARCHAR(1000) NULL | 已发布链接 |
| created_at | DATETIME | 创建时间 |
| updated_at | DATETIME | 更新时间 |

### G. `content_draft_versions`（建议）

| 字段 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 主键 |
| draft_id | INTEGER FK | 草稿 |
| version_no | INTEGER | 版本号 |
| snapshot_json | JSON | 标题/正文/图片快照 |
| created_at | DATETIME | 创建时间 |

---

## 7. 与现有发布表的打通方式

## 7.1 关键设计

`content_drafts.client_note_id` = `note_publish_dispatches.client_note_id`

这样可以做到：

- 草稿和发布记录天然一一对应
- 不需要再造一张新的 dispatch 主表
- 内容工坊内部的发布与预览 Tab 可直接共享发布状态

## 7.2 规则

1. 一条草稿第一次指派时，生成或使用已有 `client_note_id`
2. 调用现有：
   - `/api/v1/account-ops/publish-direct`
3. 状态刷新时调用：
   - `/api/v1/account-ops/publish-direct/status`
4. 回写到：
   - `note_publish_dispatches`
   - `content_drafts.dispatch_status/dispatch_error/note_link`

## 7.3 账号绑定规则

继续保持当前规则：

- 一篇笔记 **只能绑定一个账号**
- 若已绑定 A 账号，不允许直接改派 B 账号
- 如需改派：
  - 复制为新草稿
  - 生成新的 `client_note_id`
  - 再派新账号

---

## 8. API 设计

> 新增 API 只覆盖内容资产层。  
> 封面与发布依旧复用现有接口。

## 8.1 新增后端文件

建议新增：

- `/Users/qian/Downloads/魔云腾/backend/app/models/content_studio.py`
- `/Users/qian/Downloads/魔云腾/backend/app/schemas/content_studio.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/content_studio_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/content_reference_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/content_ai_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/api/v1/content_studio.py`

## 8.2 API 列表

### A. Bootstrap

#### `GET /api/v1/content-studio/bootstrap`

返回：

- 项目列表
- 共享人设
- 最近草稿
- 最近发布状态
- 默认配置

### B. 项目

#### `POST /api/v1/content-studio/projects`
#### `GET /api/v1/content-studio/projects`
#### `GET /api/v1/content-studio/projects/{project_id}`
#### `PATCH /api/v1/content-studio/projects/{project_id}`

### C. 对标导入

#### `POST /api/v1/content-studio/references/import`

请求：

```json
{
  "project_id": 1,
  "raw_text": "多条小红书链接或笔记链接文本"
}
```

后端职责：

1. 提取链接
2. 调小红书解析服务
3. 存入 `content_reference_notes`

#### `POST /api/v1/content-studio/references/{id}/analyze`

返回结构化爆点分析。

#### `POST /api/v1/content-studio/references/analyze-batch`

把多篇对标聚合分析，产出：

- 共性爆点
- 差异点
- 可创新方向

### D. 人设

#### `POST /api/v1/content-studio/personas/extract`

输入多篇样本或 reference ids，返回人设。

#### `POST /api/v1/content-studio/personas`
#### `GET /api/v1/content-studio/personas`
#### `PATCH /api/v1/content-studio/personas/{persona_id}`

### E. 创新简报

#### `POST /api/v1/content-studio/briefs/generate`

输入：

- 选中的对标
- 目标人群
- 人设
- 内容目标

输出：

- 创新简报 JSON

#### `POST /api/v1/content-studio/briefs`
#### `GET /api/v1/content-studio/projects/{project_id}/briefs`

### F. AI 草稿生成

#### `POST /api/v1/content-studio/drafts/generate`

请求：

```json
{
  "project_id": 1,
  "creative_brief_id": 3,
  "persona_id": 5,
  "variant_count": 3,
  "word_limit": 300,
  "strict_mode": true
}
```

返回：

- 多个 draft 候选
- 每条生成稳定的 `client_note_id`

#### `POST /api/v1/content-studio/drafts`
#### `PATCH /api/v1/content-studio/drafts/{draft_id}`
#### `POST /api/v1/content-studio/drafts/{draft_id}/duplicate`
#### `GET /api/v1/content-studio/projects/{project_id}/drafts`

### G. 发布桥接

> 这里不替代现有 `account-ops`，只是做内容工坊侧的便捷入口。

#### `POST /api/v1/content-studio/drafts/{draft_id}/dispatch`

服务内部实际调用现有 `publish-direct` 逻辑，或直接由前端调用现有接口，两种都可。

**V1 推荐：前端直接调用现有 `/api/v1/account-ops/publish-direct`**  
内容工坊只负责保证 `draft.client_note_id`、草稿内容、图片数据完整。

#### `GET /api/v1/content-studio/drafts/{draft_id}/dispatch-status`

查询并回写草稿状态快照。

### H. 复盘

#### `GET /api/v1/content-studio/analytics/overview`
#### `GET /api/v1/content-studio/analytics/projects/{project_id}`

V1 先做：

- 草稿数量
- 发布成功率
- 不同标题结构使用次数
- 不同封面模板使用次数

V2 再做：

- 点赞/收藏/评论回采

---

## 9. AI 输出协议设计

## 9.1 爆点分析协议

对每篇对标笔记，AI 必须输出 JSON：

```json
{
  "hook_type": "对比型",
  "target_audience": "刚开始做内容但没有起量的人",
  "emotional_trigger": "焦虑 + 希望",
  "trust_signal": "用前后对比建立可信度",
  "content_structure": "开头对比钩子 + 中段原因拆解 + 结尾行动建议",
  "visual_traits": ["左文右图", "强对比数字", "高留白"],
  "explosion_hypothesis": "兼具好奇、可复制和结果导向",
  "reusable_patterns": ["标题先给结果", "正文用 3 点拆解"],
  "forbidden_copy_points": ["不要复用具体案例和原句"],
  "innovation_angles": ["换人群", "换结果表达", "换场景"]
}
```

## 9.2 聚合分析协议

多篇对标聚合时输出：

```json
{
  "common_patterns": [],
  "outlier_patterns": [],
  "winning_combinations": [],
  "innovation_recommendations": [],
  "risk_notes": []
}
```

## 9.3 创新简报协议

```json
{
  "topic": "",
  "goal": "",
  "audience": "",
  "innovation_strategy": "",
  "must_include": [],
  "must_avoid": [],
  "tone": "",
  "content_type": "",
  "length_target": 300,
  "cta_style": "",
  "evidence_style": ""
}
```

## 9.4 草稿生成协议

每版输出：

```json
{
  "title": "",
  "body": "",
  "topics": [""],
  "reason": "为什么这版更适合",
  "style_tags": ["清单型", "轻反差", "可收藏"]
}
```

---

## 10. 前端设计

## 10.1 新增前端文件

建议新增：

- `/Users/qian/Downloads/魔云腾/frontend/src/views/ContentStudio.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/data/contentStudio.js`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/content-studio/ProjectRail.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/content-studio/ReferenceBoard.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/content-studio/CreativeBriefPanel.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/content-studio/DraftWorkbench.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/content-studio/CoverWorkbench.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/content-studio/PublishDrawer.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/content-studio/ReviewBoard.vue`

## 10.2 页面布局

### 左侧：项目与资产导航

- 项目列表
- 人设列表
- 最近草稿
- 最近发布

### 中间：主工作区

根据 Tab 切换：

- 对标库
- 创作台
- 封面工坊
- 发布记录
- 复盘

### 右侧：实时预览与动作面板

- 移动端预览
- 字数约束
- 封面预览
- 选择账号
- 状态显示

## 10.3 关键交互

### A. 对标库

- 粘贴多个链接
- 一键导入
- 列表卡片展示
- 多选做批量分析
- 一键提取人设

### B. 创作台

- 从对标中勾选 1~5 篇
- 选择人设
- 选择内容类型
- 输入本次创新要求
- 生成 3/5 个版本
- 一键采纳到预览区

### C. 封面工坊

直接调用现有 covers API：

- 基于草稿生成封面策略
- 上传参考图做拆词
- 生成底图
- 程序排版渲染
- 导出或绑定到草稿

### D. 发布

右侧抽屉沿用现有 `MobilePreview.tsx` / `ContentStudio.vue` 发布与预览区域的交互习惯：

- 一篇笔记只选一个账号
- 已绑定记录只能重试原账号
- 改账号必须复制新稿

---

## 11. 后端服务设计

## 11.1 服务职责

### `ContentReferenceService`

负责：

- 提取链接
- 拉取小红书笔记
- 标准化存储

### `ContentAIService`

负责：

- 爆点分析
- 批量聚合分析
- 人设提取
- 创新简报生成
- 草稿生成

### `ContentStudioService`

负责：

- 项目、对标、人设、简报、草稿 CRUD
- 把 dispatch 状态同步回草稿
- 组合已有 covers/account_ops 能力

## 11.2 AI 网关建议

当前旧项目 `geminiService.ts` 是前端直接调模型，不适合生产。

建议后端统一走服务层，复用现有 AI 网关思路：

- `cover_ai_gateway.py` 已有网关接入模式

建议扩展为通用内容能力，而不是继续在浏览器里调模型。

---

## 12. 状态机设计

## 12.1 草稿状态

```text
draft -> ready -> dispatched -> published
                    \-> failed
draft -> archived
```

### 含义

- `draft`：草稿中
- `ready`：可发布
- `dispatched`：已创建指派任务
- `published`：成功发布并拿到链接
- `failed`：发布失败
- `archived`：归档

## 12.2 发布状态来源

草稿自己的 `status` 不是最终真相。  
最终发布状态仍以 `note_publish_dispatches.status` 为准。

内容工坊只做状态快照，避免页面每次都自己拼逻辑。

---

## 13. 开发实施顺序

## 13.1 第一阶段：最小可用版（推荐先做）

### 目标

先把最核心闭环打通：

- 对标导入
- 爆点分析
- AI 写 3 版笔记
- 选一版
- 指派唯一账号发布

### 开发内容

#### 后端

1. 新增内容工坊模型/表
2. 新增 `content_studio.py`
3. 实现：
   - 项目 CRUD
   - 对标导入
   - 单篇/批量分析
   - 人设提取
   - 草稿生成
   - 草稿保存

#### 前端

1. 新建 `ContentStudio.vue`
2. 左侧项目栏
3. 对标导入页
4. 创作台页
5. 右侧移动端预览
6. 直接复用现有发布接口

### 第一阶段完成标准

1. 能导入多篇对标笔记
2. 能看到结构化爆点分析
3. 能从分析结果生成创新简报
4. 能 AI 生成 3 个版本草稿
5. 能选定一篇指派给唯一账号
6. 发布状态能回写到草稿

## 13.2 第二阶段：封面与配图

### 目标

把现有 covers 能力并入内容工坊。

### 内容

1. 创作台内联调 `covers` 接口
2. 支持：
   - 参考图拆词
   - 底图生成
   - 程序排版
   - 导出成绑定封面

### 完成标准

1. 草稿能绑定封面
2. 能从草稿一键进入封面生成
3. 能把导出的封面回写草稿

## 13.3 第三阶段：复盘与沉淀

### 目标

建立长期可复用资产。

### 内容

1. 标题结构使用频次统计
2. 封面模板使用频次统计
3. 发布成功率统计
4. 对标分析与项目复盘沉淀

### V2 可选

如后续接入小红书数据回采，再补：

- 点赞
- 收藏
- 评论
- 内容效果排行

---

## 14. 实际代码改动建议

## 14.1 后端

### 必改文件

- `/Users/qian/Downloads/魔云腾/backend/app/main.py`
  - 注册新 router

- `/Users/qian/Downloads/魔云腾/backend/app/database.py`
  - 参考现有 `_ensure_note_dispatch_tables`
  - 新增 `_ensure_content_studio_tables`

### 新增文件

- `/Users/qian/Downloads/魔云腾/backend/app/models/content_studio.py`
- `/Users/qian/Downloads/魔云腾/backend/app/schemas/content_studio.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/content_reference_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/content_ai_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/content_studio_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/api/v1/content_studio.py`

## 14.2 前端

### 必改文件

- `/Users/qian/Downloads/魔云腾/frontend/src/router/index.js`
  - 新增 `/content-studio`
  - `/ai-publish` 改为跳转或兼容入口

- `/Users/qian/Downloads/魔云腾/frontend/src/components/Layout.vue`
  - 左侧导航新增/改名为“内容工坊”

### 新增文件

- `/Users/qian/Downloads/魔云腾/frontend/src/views/ContentStudio.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/data/contentStudio.js`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/content-studio/*`

---

## 15. 不建议的做法

1. **不要继续把旧 React 原型当正式生产系统**
2. **不要前端直接持有 AI Key / 三方解析 Key**
3. **不要再单独做一套发布主表**
4. **不要把封面工坊和内容工坊拆成完全割裂的两个系统**
5. **不要把“对标分析结果”只存成一段大文本**
   - 必须存结构化 JSON

---

## 16. 风险与对应方案

## 16.1 风险：小红书链接解析不稳定

### 对策

- 后端统一封装解析服务
- 原始 payload 落库
- 失败时保留错误信息，支持重试

## 16.2 风险：AI 输出不稳定

### 对策

- 所有关键 AI 中间结果都要求 JSON 输出
- 后端做 schema normalize
- 失败时降级为 fallback 模板

## 16.3 风险：发布状态与草稿状态不同步

### 对策

- 以 `client_note_id` 贯通
- 页面进入时批量刷新 dispatch 状态
- 草稿只保存快照，不保存真相

## 16.4 风险：内容工坊做太大，一期拖慢

### 对策

- 一期只做闭环
  - 导入 → 分析 → 生成 → 指派
- 封面和复盘分到二、三期

---

## 17. 验收清单

上线前必须满足：

- [ ] 能创建内容项目
- [ ] 能批量导入对标链接
- [ ] 能查看结构化爆点分析
- [ ] 能从多篇对标提取人设
- [ ] 能生成创新简报
- [ ] 能一键生成 3~5 个草稿版本
- [ ] 能在移动端样式中改标题、改正文、看字数
- [ ] 能选择唯一账号发出
- [ ] 能回写发布状态
- [ ] 能在同一页面回看历史草稿和发布记录
- [ ] 已接入现有封面 API（第二阶段）
- [ ] 有基础复盘面板（第三阶段）

---

## 18. 推荐最终命名

### 产品名

- **内容工坊**

### 英文内部名

- **Content Studio**

### 路由

- `/content-studio`

### 页面分组

- 核心操作 → 内容工坊

---

## 19. 最终落地建议

如果只允许选一个方向，建议按下面顺序做：

1. **先做内容工坊 V1**
   - 对标导入
   - 爆点分析
   - AI 生成草稿
   - 指派发布

2. **再把 covers 并进来**
   - 这样能最短时间形成“从内容到发布”的完整闭环

3. **最后做复盘**
   - 没有稳定生产闭环前，复盘意义不大

---

## 20. 本方案与现有代码的对应关系

### 复用

- 对标导入思路：`/Users/qian/Downloads/魔云腾/xiaohongshu-creator/services/xhsService.ts`
- 人设/风格提取思路：`/Users/qian/Downloads/魔云腾/xiaohongshu-creator/components/PersonaTrainer.tsx`
- AI 写笔记交互思路：`/Users/qian/Downloads/魔云腾/xiaohongshu-creator/components/Workstation.tsx`
- 移动端预览与单账号发布体验：`/Users/qian/Downloads/魔云腾/xiaohongshu-creator/components/MobilePreview.tsx`
- 主系统发布能力：`/Users/qian/Downloads/魔云腾/backend/app/api/v1/account_ops.py`
- 主系统封面能力：`/Users/qian/Downloads/魔云腾/backend/app/api/v1/covers.py`

### 不复用

- `xiaohongshu-creator` 的前端 Supabase 存储与配置方式
- 浏览器端直接调用模型的方式

---

这份方案的重点不是“再做一个 AI 页面”，而是把你现在已经有的 **创作能力、封面能力、发布能力** 真正串起来，变成一条稳定的生产链路。
