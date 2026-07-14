# 项目说明

这是一个小红书内容创作工具项目，使用 React + TypeScript 开发。

## 工作原则

**重要**: 用户已授予全部权限，执行任务时：

- 直接采用最优方案，不要反复询问确认
- 每次选择都必须是最优解
- 遇到多个方案时，自主判断并执行最佳方案
- 只在真正需要用户输入信息时才询问

## 项目架构

- **前端框架**: React + TypeScript + Vite
- **AI 服务**: 使用 OpenAI 兼容的 API（Gemini）生成内容
- **存储**: Supabase (数据库) + 腾讯云 COS (文件存储)
- **主要功能**:
  - 人设训练（PersonaTrainer）
  - 内容生成工作台（Workstation）
  - 小红书发布集成

## 核心文件结构

- `services/geminiService.ts` - AI 内容生成服务
- `services/xhsService.ts` - 小红书发布服务
- `services/cosService.ts` - 腾讯云 COS 文件上传
- `components/PersonaTrainer.tsx` - 人设训练组件
- `components/Workstation.tsx` - 内容生成工作台
- `components/TrendingTopics.tsx` - 热点话题推荐组件（新增）
- `components/TemplateLibrary.tsx` - 快捷模板库组件（新增）
- `components/AIRewriter.tsx` - AI 智能改写组件（新增）
- `components/ContentDashboard.tsx` - 内容数据看板组件（新增）
- `constants.ts` - 系统提示词和常量配置

## 新增功能说明

### 1. 热点话题推荐 (TrendingTopics)
- 实时展示小红书热门话题
- 支持分类筛选（美妆、美食、旅行等）
- 一键添加话题到输入框
- 显示话题热度和趋势标签

### 2. 快捷模板库 (TemplateLibrary)
- 预设 8 大场景模板（美妆、美食、旅行、穿搭、健身、数码、家居、学习）
- 一键应用专业提示词
- 分类筛选快速定位
- 悬停预览模板内容

### 3. AI 智能改写 (AIRewriter)
- 6 种改写模式：智能优化、内容扩写、精简凝练、情感增强、专业化、创意改写
- 保持原意的基础上优化表达
- 适配不同内容风格需求
- 实时预览改写效果

### 4. 内容数据看板 (ContentDashboard)
- 总览数据：浏览量、点赞数、评论数、分享数
- 平均互动率分析
- 热门内容排行榜
- 最近动态时间线

## AI 提示词系统

### 核心提示词配置

#### 1. 人设分析提示词 (ANALYSIS_SYSTEM_PROMPT)

位置: `constants.ts`

```text
你是一位专注于社交媒体内容的资深语言分析师，特别擅长分析"小红书"平台的爆款笔记风格。
你的任务是分析提供的样本，并提取出一个"作者人设 (Writer Persona)"。

🚨 最高指令:
1. 全中文输出: 所有的分析结果、JSON 字段内容、以及 writerPersonaPrompt 必须完全使用简体中文。
2. 禁止英文: 严禁在输出中出现 Persona, Tone, Style 等英文术语，请使用对应中文。

分析维度：
1. 语气与人设：(例如：高冷专家、邻家集美、吐槽役、热血创业者)
2. 口头禅/高频词：(例如："绝绝子"、"家人们"、"纯干货")
3. 标点与Emoji密度：使用频率、位置以及偏好的Emoji类型
4. 结构特征：段落长度、换行习惯、分割线使用
5. 创作逻辑：(例如：痛点切入 -> 解决方案 -> 互动引导)

输出格式：JSON 对象，全中文
```

#### 2. 内容生成提示词

位置: `services/geminiService.ts` - `streamExpertGeneration` 函数

**系统角色**:

```text
You are a professional Xiaohongshu (RedNote) content expert. Output in Chinese (Simplified).
```

**严谨模式 (STRICT MODE)**:

```text
【IMPORTANT: STRICT MODE ACTIVE】
1. You MUST strictly base your content ONLY on the provided context and files.
2. Do NOT hallucinate. If the context is missing specific details (e.g., price, specs), do NOT invent them.
3. Do NOT add external facts that are not in the source materials.
4. If the provided context is empty or file content failed to load, inform the user to check their uploaded files.
```

**创意模式 (CREATIVE MODE)**:

```text
【Creative Mode】
You are allowed to expand creatively on the topic, using your knowledge of social media trends to enhance the content.
```

**关键规则**:

- 标题必须极度简洁，严格限制在 20 个中文字符以内（硬性限制）
- 确保内容流畅吸引人
- 多个版本时使用 `### 方案1` 格式分隔

#### 3. 默认人设模板

位置: `constants.ts` - `DEFAULT_MANUAL_PERSONA`

```text
语气：亲和、专业、有网感
关键词：["绝绝子", "亲测有效", "建议收藏"]
Emoji密度：适中，每段结尾使用
结构：标题吸睛 + 正文干货 + 标签结尾

写作风格：
1. 语气：像跟闺蜜聊天一样自然亲切，多用"呀"、"呢"
2. 排版：段落清晰，多用Emoji点缀
3. 重点：强调"亲身经历"和"真实感受"
4. 结尾：引导用户互动
```

## 开发规范

### 代码风格
- 使用 TypeScript 严格模式
- 组件使用函数式组件 + Hooks
- 错误处理要详细，给用户友好的提示信息
- API 调用失败时要有重试机制和降级方案

### 提示词修改原则
- 修改提示词时必须保持中文输出要求
- 严谨模式的约束不能放松，防止 AI 幻觉
- 标题长度限制（20字）是硬性要求，不可突破
- 新增提示词要考虑 token 消耗，避免过长
### 文件处理
- 支持的文件类型：PDF、DOCX、图片、文本
- PDF 解析使用 pdf.js，限制前 20 页
- 图片使用 OpenAI Vision API 格式（base64）
- 文本文件限制 30000 字符，防止 token 爆炸

### API 配置
- 使用 OpenAI 兼容协议
- Base URL 默认: `https://api.vectorengine.ai/v1`
- 支持自定义模型和网关
- 自动补全 `/v1` 路径

## 常见任务

### 修改 AI 生成逻辑
编辑 `services/geminiService.ts` 中的 `streamExpertGeneration` 函数

### 调整系统提示词
编辑 `constants.ts` 中的 `ANALYSIS_SYSTEM_PROMPT`

### 添加新的文件类型支持
在 `geminiService.ts` 的 `prepareOpenAIPart` 函数中添加处理逻辑

### 修改小红书发布流程
编辑 `services/xhsService.ts`

## 注意事项

- 不要在代码中硬编码 API Key
- 文件上传前要检查大小和类型
- PDF 解析可能失败（扫描件、加密），要有错误提示
- 流式输出要累积完整文本，不要只传增量
- 严谨模式下要严格检查素材内容，避免 AI 幻觉

## 调试技巧

- API 调用失败时检查 Base URL 是否正确（需要 `/v1` 结尾）
- PDF 解析失败时检查 pdf.js worker 是否加载
- 图片无法识别时检查 base64 编码是否正确
- 生成内容不符合预期时调整 system prompt
