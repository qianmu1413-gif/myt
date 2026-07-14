# 小红书 AI 封面工坊设计方案

> 迁移说明（2026-05-06）：本文保留为历史产品设计参考。正式前端已统一迁移到 `mytxt-ui`，文中的 Vue/Element Plus 和 `frontend/*.vue` 路径只代表旧实现线索，不再作为生产入口或新增开发目标。

## 1. 项目目标

在现有魔云腾控制台内新增一个面向内容运营的 **AI 封面工坊**，目标不是做一个单纯的“生图按钮”，而是做一个围绕 **选题 -> 标题 -> 视觉策略 -> 底图生成 -> 智能排版 -> 批量变体 -> 导出复用** 的完整工作台。

核心要解决 4 个问题：

1. 运营不会写稳定的高点击封面提示词。
2. 纯模型直出生图，文字、版式、留白不稳定。
3. 缺少“根据参考图反推可复用提示词”的能力。
4. 缺少模板、批量变体、历史复盘，导致每次都从零开始。

---

## 2. 产品定位

### 2.1 一句话定位

**一个能把“爆款封面经验”产品化的 AI 封面工作台。**

### 2.2 核心原则

1. **AI 负责理解与生成，程序负责确定性排版。**
2. **优先做可复用的批量能力，而不是一次性出神图。**
3. **参考图拆解不是抄图，而是提取视觉规律。**
4. **标题策略、视觉策略、排版模板必须结构化。**

---

## 3. 用户与典型场景

### 3.1 目标用户

- 小红书操盘手
- 内容运营
- IP 账号主理人
- 电商投放素材设计师
- 想低成本批量做封面的个人创作者

### 3.2 典型场景

#### 场景 A：从主题出封面
- 输入主题：如“减脂早餐”“AI副业”“护肤避坑”
- 系统输出：标题建议、视觉方向、底图候选、封面成品

#### 场景 B：拿参考图做同风格变体
- 上传一张封面参考图
- 系统拆解主体、构图、颜色、风格、留白、标签语言
- 用户选择“借鉴风格 / 借鉴结构 / 借鉴氛围 / 主题迁移”
- 输出新提示词与新的封面方案

#### 场景 C：批量做同系列封面
- 选一个账号模板
- 输入多个选题
- 批量生成系列封面

#### 场景 D：对已有封面微调
- 只改标题
- 只换配色
- 只换标签贴纸
- 只补留白区域

---

## 4. 信息架构

建议在现有前端中新增以下模块：

### 4.1 一级入口
- 路由：`/xhs-cover`
- 菜单名：`AI封面工坊`
- 建议归到“核心操作”或单独增加“内容增长”分组

### 4.2 子页面

1. **AI封面工坊** ` /xhs-cover `
   - 主工作台
   - 从主题/文案生成封面

2. **参考图拆词** ` /xhs-cover/analyze `
   - 根据图片拆生图提示词
   - 输出结构化视觉分析 + 可编辑 prompt

3. **模板中心** ` /xhs-cover/templates `
   - 查看封面模板、品牌模板、标题模板

4. **历史记录** ` /xhs-cover/history `
   - 查看项目、生成记录、导出记录、复用记录

---

## 5. 页面设计

## 5.1 AI封面工坊主页面

采用三栏布局：

### 左栏：输入与策略
分 4 个卡片区：

#### A. 内容简报
- 选题主题
- 目标人群
- 核心利益点
- 内容类型：干货 / 避坑 / 对比 / 清单 / 经验 / 种草 / 情绪
- 行业赛道
- 期望情绪：高级感 / 松弛感 / 紧迫感 / 反差感 / 信任感 / 女生感 / 专业感

#### B. 封面策略
- 标题风格
  - 数字型
  - 避坑型
  - 对比型
  - 清单型
  - 爆改型
  - 情绪型
- 视觉策略
  - 人像主导
  - 产品主导
  - 场景主导
  - 拼贴贴纸风
  - 杂志封面风
  - 极简高级风
- 留白策略
  - 上方留白
  - 左侧留白
  - 中央留白
  - 自动判断

#### C. 模型与生成参数
- 生成模式：快速 / 标准 / 精修
- 参考模型：Gemini / Imagen（适配层）
- 比例：3:4 / 4:5 / 9:16 / 1:1
- 生成数量：1 / 4 / 8
- 风格强度：低 / 中 / 高
- 相似度：创意发散 / 平衡 / 更贴近参考

#### D. 品牌资产
- 品牌色
- Logo 上传
- 固定角标
- 固定口头禅标签
- 账号专属模板

### 中栏：画布与候选图

#### 画布区
- 当前主预览图
- 安全区蒙层
- 可切换显示：成品 / 纯底图 / 文本层 / 标注层

#### 候选图区
- 4 宫格/8 宫格候选图
- 支持“设为主稿”“加入对比”“再次变体”

#### 编辑区
- 拖拽标题
- 切换字体层级
- 修改标签文案
- 开关阴影/描边/毛玻璃底
- 调整字距、行距、块背景、圆角、透明度

### 右栏：智能建议与操作
- AI 标题建议列表
- AI 风险提示
  - 文字太多
  - 焦点不清晰
  - 留白不足
  - 对比不够强
  - 颜色层级混乱
- 快捷操作
  - 一键换色
  - 一键换标题结构
  - 一键重生底图
  - 仅重排版
  - 导出 PNG
  - 导出工程

---

## 5.2 参考图拆词页面

这是本项目的重要差异化能力。

### 页面布局

#### 左侧：图片输入区
- 上传图片
- 拖拽上传
- 从历史项目选择
- 输入图片 URL（后期）

#### 中间：分析结果可视化
- 原图展示
- 焦点热区
- 文本区框选
- 主体框选
- 配色条
- 层级说明

#### 右侧：输出结果区
按 Tab 展示：

1. **结构化拆解**
2. **Prompt 结果**
3. **排版蓝图**
4. **复刻策略**
5. **风险提醒**

### 拆解结果内容

#### A. 结构化视觉拆解
- 主体类型：人像 / 产品 / 场景 / 拼贴 / 插画
- 主体数量
- 镜头景别：近景 / 半身 / 全身 / 俯拍 / 平拍 / 仰拍
- 构图方式：居中 / 三分法 / 左实右虚 / 上实下虚 / 大字压图
- 背景类型：纯色 / 家居 / 办公 / 户外 / 摄影棚 / 杂志纸感
- 光线类型：自然光 / 柔光 / 强对比 / 高曝光 / 电影感
- 色彩风格：高饱和 / 低饱和 / 奶油感 / 莫兰迪 / 黑金 / 糖果色
- 情绪标签：专业 / 轻松 / 高级 / 反差 / 紧张 / 热门 / 可信
- 视觉钩子：夸张表情 / 数字 / 对比 / 手势 / 标记框 / 箭头 / 贴纸
- 留白区位置与面积
- 可复用元素
- 不建议复用元素

#### B. 文本层拆解
- 标题位置
- 标题字数建议
- 副标题位置
- 标签贴纸样式
- CTA 样式（如“码住”“收藏”“直接抄”）
- 文本密度评估

#### C. 可复用 Prompt 输出
输出 3 类 prompt：

1. **精准还原型**
   - 尽量还原构图与风格，但替换主题内容
2. **风格借鉴型**
   - 保留风格，不保留具体画面元素
3. **主题迁移型**
   - 复用结构与节奏，替换主体、场景、赛道

#### D. 额外输出
- negative prompt / 避免项
- 程序化排版建议
- 推荐模板 ID
- 推荐标题结构
- 推荐封面比例

### 拆词页面关键交互
- 点击“生成同结构新图”
- 点击“用这个风格继续生成”
- 点击“转为模板”
- 点击“加入品牌模板”
- 点击“复制 prompt”

---

## 6. 核心能力设计

## 6.1 标题策略引擎

### 输入
- 主题
- 人群
- 利益点
- 风格偏好

### 输出
- 标题候选 6~12 条
- 每条标题的类型标签
- 建议使用场景
- 风险提示（夸张、空泛、信息不足）

### 推荐标题结构库

#### 数字型
- 3步搞定
- 7天见效
- 10个避坑点

#### 避坑型
- 千万别这样做
- 新手最容易踩的坑
- 90%的人都忽略了

#### 对比型
- 做前 vs 做后
- 普通版 vs 高级版
- 手动做 vs AI做

#### 情绪型
- 后悔没早点知道
- 真的太省了
- 被问爆了

#### 清单型
- 直接抄作业
- 保姆级步骤
- 收藏备用

---

## 6.2 视觉策略引擎

### 作用
把“内容简报”转成适合封面的视觉语言，而不是直接把用户原话塞给生图模型。

### 输出结构
- 主体建议
- 场景建议
- 构图建议
- 视觉钩子建议
- 留白建议
- 色彩建议
- 风格关键词
- 负向约束词

### 示例
输入：`AI 做小红书封面`

输出：
- 主体：年轻女性内容创作者 / 笔记本 / 手机
- 场景：桌面工作台 + 半身人物
- 构图：右侧人物，左侧留白给大标题
- 色彩：奶白 + 亮红点缀
- 钩子：大数字标签 + 手写感贴纸
- 负向：不要复杂背景、不要多余人物、不要密集杂物

---

## 6.3 图片拆词引擎（重点）

### 设计原则
不要只输出一段长 prompt，而要输出 **“结构化视觉语言 + 多档 prompt + 排版蓝图”**。

### 输入
- 图片文件
- 可选：用户说明（想学什么）
- 可选：模式选择
  - 精准复刻
  - 风格借鉴
  - 商业改写
  - 主题迁移

### 输出 JSON 建议结构

```json
{
  "summary": "一张偏小红书爆款风格的人像封面，左上留白明显，主标题采用大字压图。",
  "subject": {
    "type": "person",
    "count": 1,
    "pose": "half-body facing camera",
    "expression": "surprised and energetic"
  },
  "composition": {
    "layout": "right_subject_left_text",
    "camera_angle": "eye_level",
    "shot_size": "medium_close_up",
    "white_space": {
      "position": "left_top",
      "coverage_ratio": 0.34
    }
  },
  "style": {
    "genre": "xiaohongshu_cover",
    "visual_mood": ["high contrast", "bright", "friendly"],
    "render_style": ["photographic", "clean", "social-media-commercial"]
  },
  "colors": {
    "dominant": ["#F8F4EE", "#E8352E", "#1F1F1F"],
    "temperature": "warm"
  },
  "text_layers": {
    "headline_zone": "left_top",
    "headline_density": "medium",
    "sticker_elements": ["burst label", "rounded tag", "arrow"]
  },
  "hooks": ["large number", "facial expression", "bold headline block"],
  "prompt_variants": {
    "recreate": "...",
    "inspired": "...",
    "transfer": "..."
  },
  "negative_prompt": ["messy background", "extra hands", "tiny unreadable text"],
  "layout_blueprint": {
    "headline_box": [0.06, 0.08, 0.44, 0.28],
    "subheadline_box": [0.08, 0.31, 0.34, 0.12],
    "badge_box": [0.08, 0.46, 0.22, 0.1]
  },
  "risk_flags": ["text in source image should be recreated programmatically"]
}
```

### 分析维度
1. 主体识别
2. 构图识别
3. 色彩识别
4. 风格识别
5. 版式识别
6. 钩子识别
7. 可复用性判断
8. 版权/过度相似风险提醒

### 模式设计

#### 精准复刻
- 尽量保留结构
- 强提醒避免直接照搬人物、商标、文案

#### 风格借鉴
- 保留氛围和语言
- 不保留具体主体与构图细节

#### 商业改写
- 转成更适合投放/品牌内容的专业版本

#### 主题迁移
- 例：把“护肤封面”迁移为“AI工具封面”

---

## 6.4 封面合成引擎

### 为什么要程序化排版
当前图像模型即使能出带文字的图，也不适合作为稳定的业务交付路径。对于小红书封面这种强排版场景，推荐：

- 模型生成 **底图**
- 前端/后端 canvas 程序叠加 **标题与标签**
- 最终导出 **高清 PNG**

### 排版层组成
- 背景底图层
- 遮罩层
- 标题层
- 副标题层
- 数字标签层
- 贴纸层
- Logo 层
- 品牌角标层
- 装饰层

### 模板参数
- 标题框坐标
- 标签框坐标
- 最大字数
- 推荐字号
- 字重
- 描边
- 阴影
- 主副色
- 圆角
- 毛玻璃底板

---

## 6.5 批量变体引擎

### 变体维度
- 标题变体
- 视觉变体
- 配色变体
- 构图变体
- 标签变体

### 推荐批量组合
- 4 张快速版：同标题，不同底图
- 4 张标题版：同底图，不同标题
- 8 张矩阵版：2 标题 × 2 风格 × 2 配色

### 评分维度
- 信息密度
- 焦点清晰度
- 留白可用性
- 对比强度
- 点击感
- 可读性

---

## 7. 用户流程

```mermaid
flowchart TD
  A[输入主题或上传参考图] --> B{入口模式}
  B -->|从主题生成| C[生成标题策略与视觉策略]
  B -->|参考图拆词| D[分析图片结构与风格]
  C --> E[生成底图候选]
  D --> F[输出可编辑 prompt 与排版蓝图]
  F --> E
  E --> G[程序化叠加标题与标签]
  G --> H[预览与微调]
  H --> I[导出 PNG / 保存模板 / 继续变体]
```

---

## 8. 推荐技术方案

## 8.1 总体架构

### 前端
- Vue 3 + Vite + Element Plus（沿用当前项目）
- Canvas：优先 `fabric.js` 或 `konva`（二选一）
- 图片比较与拖拽编辑：前端完成

### 后端
- FastAPI
- 图片任务与生成记录：数据库存储
- 生图适配层：统一封装 Gemini / Imagen
- 文件存储：本地 + 可扩展对象存储

### 模型分工建议

#### 文案与结构化分析
- `gemini-2.5-flash` 或当前可用通用 Gemini 文本/多模态模型
- 用于：
  - 标题生成
  - 封面策略生成
  - 图片拆词
  - JSON 结构化输出

#### 图像生成
- 默认标准模式：`gemini-3.1-flash-image-preview`
- 快速低成本模式：`gemini-2.5-flash-image`
- 高精模式/后续升级位：
  - `gemini-3-pro-image-preview`
  - Vertex AI Imagen

### 为什么这样分工
- 通用 Gemini 做“理解”和“结构化”更灵活。
- `gemini-3.1-flash-image-preview` 当前更适合作为默认图像生成主力，官方文档将其定位为兼顾效果、智能和成本/延迟平衡的通用首选。
- `gemini-2.5-flash-image` 适合作为快速批量草稿模式。
- 排版交给程序，结果更稳定。

---

## 8.2 模型适配器设计

定义统一接口：

```text
CoverLLMProvider
  - generate_titles(brief)
  - analyze_reference_image(image)
  - build_visual_strategy(brief)
  - rewrite_prompt(strategy)

CoverImageProvider
  - generate_base_images(prompt, config)
  - edit_base_image(image, prompt, mask)
  - upscale_image(image)
```

### Provider 实现
- `GeminiTextProvider`
- `GeminiImageProvider`
- `ImagenProvider`

这样后续如果要切模型，不需要重写业务层。

---

## 8.3 图片拆词技术链路

### MVP 方案
1. 上传图片
2. 后端转 base64 或 File API 上传
3. 调用 Gemini 多模态理解接口
4. 要求结构化 JSON 输出
5. 后端校验 JSON
6. 再由后端把 JSON 转为：
   - 人类可读分析
   - prompt 版本
   - 排版蓝图

### 增强方案
- 加 OCR 抽取原图文字
- 加目标检测辅助定位主体和文本区
- 加颜色聚类提取品牌色/主色
- 加相似度判断，做“过度相似提醒”

### 为什么需要结构化输出
因为你后续不是只展示 prompt，而是要：
- 直接回填到生成表单
- 自动选择模板
- 直接生成排版蓝图
- 做历史检索和复用

---

## 9. 前端实现建议

## 9.1 推荐新增文件

### 路由
- `/Users/qian/Downloads/魔云腾/frontend/src/router/index.js`
  - 新增路由：
    - `/xhs-cover`
    - `/xhs-cover/analyze`
    - `/xhs-cover/templates`
    - `/xhs-cover/history`

### 视图
- `/Users/qian/Downloads/魔云腾/frontend/src/views/AICoverStudio.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/views/AICoverAnalyze.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/views/AICoverTemplates.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/views/AICoverHistory.vue`

### 组件
- `/Users/qian/Downloads/魔云腾/frontend/src/components/cover/CoverBriefForm.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/cover/CoverStrategyPanel.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/cover/CoverCanvasEditor.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/cover/CoverVariantGrid.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/cover/ReferenceImageUploader.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/cover/PromptAnalysisPanel.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/cover/LayoutBlueprintPanel.vue`
- `/Users/qian/Downloads/魔云腾/frontend/src/components/cover/TitleSuggestionList.vue`

### 数据访问层
- `/Users/qian/Downloads/魔云腾/frontend/src/data/covers.js`

---

## 10. 后端接口设计

## 10.1 封面项目

### `POST /api/v1/covers/projects`
创建一个封面项目。

请求：
- 名称
- brief
- 品牌配置
- 目标平台

返回：
- project_id
- 默认模板
- 默认策略

### `GET /api/v1/covers/projects`
获取项目列表。

### `GET /api/v1/covers/projects/{id}`
获取项目详情。

---

## 10.2 标题与策略

### `POST /api/v1/covers/strategy/generate`
根据 brief 生成：
- 标题建议
- 视觉策略
- 推荐模板
- 推荐配色

---

## 10.3 参考图拆词

### `POST /api/v1/covers/analyze-image`
根据图片输出：
- 结构化视觉分析
- prompt_variants
- negative_prompt
- layout_blueprint
- risk_flags

请求示例：

```json
{
  "mode": "inspired",
  "focus": ["composition", "headline_zone", "color_palette"],
  "platform": "xiaohongshu"
}
```

返回示例：
- analysis JSON
- prompt cards
- 建议模板

---

## 10.4 底图生成

### `POST /api/v1/covers/generate-images`
根据策略或拆词结果生成底图。

请求：
- project_id
- prompt
- negative_prompt
- model
- aspect_ratio
- image_count
- style_strength
- reference_image_id（可选）

返回：
- generation_id
- images[]
- token/cost metadata

---

## 10.5 合成与导出

### `POST /api/v1/covers/render`
将底图与文本层合成为成品图。

### `POST /api/v1/covers/export`
导出 PNG/JPG。

### `POST /api/v1/covers/save-template`
将当前版式保存为模板。

---

## 10.6 历史与复用

### `GET /api/v1/covers/history`
获取生成历史。

### `POST /api/v1/covers/variants`
基于某条生成记录继续生成变体。

---

## 11. 数据模型建议

### 11.1 `cover_projects`
- id
- name
- platform
- brief_json
- brand_config_json
- status
- created_at
- updated_at

### 11.2 `cover_templates`
- id
- name
- category
- layout_json
- style_json
- brand_scope
- created_at

### 11.3 `cover_reference_analyses`
- id
- source_image_path
- mode
- analysis_json
- prompt_variants_json
- layout_blueprint_json
- risk_flags_json
- created_at

### 11.4 `cover_generations`
- id
- project_id
- provider
- model_name
- prompt_text
- negative_prompt_text
- config_json
- result_json
- cost_json
- status
- created_at

### 11.5 `cover_assets`
- id
- project_id
- asset_type
- file_path
- meta_json
- created_at

### 11.6 `cover_exports`
- id
- project_id
- generation_id
- export_path
- export_format
- width
- height
- created_at

---

## 12. Prompt 设计策略

## 12.1 生图 prompt 不直接等于标题

封面最终成品建议拆成三层：

1. **内容层**：讲什么
2. **视觉层**：画什么
3. **排版层**：字怎么放

### 示例

#### 内容层
- 主题：AI 生成小红书封面
- 人群：做内容运营的新手
- 核心价值：快速做出高点击感封面

#### 视觉层
- 年轻女性内容创作者，桌面场景，半身，右侧主体，左侧留白，大面积奶白背景，红色贴纸点缀，商业社媒封面摄影感

#### 排版层
- 主标题 8~12 字，左上大字块，数字标签在下方，底部加小 CTA

---

## 12.2 Prompt 模板

### A. 底图 prompt 模板

```text
为小红书封面生成一张高点击感底图。
主题：{topic}
目标人群：{audience}
核心卖点：{benefit}
主体：{subject}
场景：{scene}
构图：{composition}
情绪：{mood}
色彩：{colors}
风格：{style}
留白要求：{whitespace}
请不要在图中生成复杂难读的文字，仅保留适合后续程序化排版的大面积可用留白。
```

### B. 图片拆词 prompt 模板

```text
请分析这张图片，并以结构化 JSON 输出：
1. 主体类型、数量、姿态、表情
2. 构图方式、镜头角度、景别、留白位置
3. 背景类型、光线类型、色彩风格
4. 文本区位置、标签区位置、画面钩子
5. 适合复用的视觉规律
6. 基于此图输出三套可复用的生图 prompt：精准还原型、风格借鉴型、主题迁移型
7. 输出避免项和版权/相似风险提醒
请严格按给定 JSON Schema 输出。
```

---

## 13. 风险控制

### 13.1 产品风险
- 用户误以为可以一键稳定生成完整高质量文字封面
- 过度依赖模型导致成片不稳定
- 参考图复刻过头带来相似风险

### 13.2 设计策略
- 默认使用“底图 + 程序排版”
- 参考图分析默认展示“借鉴结构，不建议直接复刻”
- 对人物、商标、品牌元素给出风险提醒
- 对生成失败和不符合版式的结果做质量过滤

### 13.3 质量门槛
- 主体完整性检查
- 人脸/手部异常检查
- 留白区域足够性检查
- 文本可读性检查
- 色彩冲突检查

---

## 14. MVP 范围

### 第一版必须做
1. AI封面工坊主页面
2. 参考图拆词页面
3. 标题建议
4. 视觉策略生成
5. Gemini 底图生成（默认 `gemini-3.1-flash-image-preview`，快速模式可切 `gemini-2.5-flash-image`）
6. 模板化排版
7. 导出 PNG
8. 历史记录

### 第一版不必做
- 团队协作
- 高级品牌资产库
- 自动发布到平台
- 多账号权限体系
- 复杂 A/B 实验分析

---

## 15. 开发优先级建议

### Phase 1：骨架验证
- 新增路由与页面骨架
- 假数据完成界面布局
- 定义接口契约

### Phase 2：核心能力接通
- 标题策略接口
- 图片拆词接口
- 底图生成接口
- 画布排版与导出

### Phase 3：可运营化
- 模板中心
- 历史记录
- 品牌模板
- 批量变体

### Phase 4：提效增强
- OCR
- 颜色提取
- 自动评分
- 相似度风险提醒

---

## 16. 我对落地方案的最终建议

### 推荐主路径
**不要把产品定义成“AI 一步出封面”，而要定义成“AI 辅助封面生产系统”。**

最稳的交付方式是：

1. 结构化 brief
2. AI 标题策略
3. AI 底图生成
4. 程序化排版
5. 批量变体
6. 人工快速挑选

### 推荐差异化能力
真正能拉开差距的不是“能生图”，而是这三项：

1. **参考图拆词**
2. **封面结构模板化**
3. **批量变体与复用**

---

## 17. 与当前项目的结合建议

当前项目已有统一工作台风格，建议直接接入现有控制台框架，不单独新开一套站点：

- 前端沿用 `/Users/qian/Downloads/魔云腾/frontend/src/components/Layout.vue`
- 路由沿用 `/Users/qian/Downloads/魔云腾/frontend/src/router/index.js`
- 后端入口沿用 `/Users/qian/Downloads/魔云腾/backend/app/main.py`
- API 前缀建议统一：`/api/v1/covers/*`

这样可以复用现有：
- 导航结构
- 页面视觉语言
- API 风格
- 部署方式

---

## 18. 参考资料

以下资料用于本方案的模型与能力设计判断：

- Gemini 图像生成文档：<https://ai.google.dev/gemini-api/docs/image-generation>
- Gemini 图像理解文档：<https://ai.google.dev/gemini-api/docs/image-understanding>
- Gemini Structured Output 文档：<https://ai.google.dev/gemini-api/docs/structured-output>
- Vertex AI Imagen Prompt Guide：<https://cloud.google.com/vertex-ai/generative-ai/docs/image/img-gen-prompt-guide>
- Vertex AI Imagen Prompt Rewriter：<https://cloud.google.com/vertex-ai/generative-ai/docs/image/use-prompt-rewriter>
