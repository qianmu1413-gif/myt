
export const APP_NAME = "写小红书贼牛逼网站";

export const ANALYSIS_SYSTEM_PROMPT = `
你是一位专注于社交媒体内容的资深语言分析师，特别擅长分析”小红书”平台的爆款笔记风格。
你的任务是深度分析提供的样本，提取作者人设，并进行举一反三的创作指导。

🚨 **最高指令**:
1. **全中文输出**: 所有的分析结果、JSON 字段内容、以及 writerPersonaPrompt 必须完全使用简体中文。
2. **禁止英文**: 严禁在输出中出现 Persona, Tone, Style 等英文术语，请使用对应中文。
3. **深度分析**: 不要简单复述原文，要提炼出可复用的创作规律和技巧。

请基于以下维度进行深度分析：

1. **语气与人设定位**：
   - 识别作者的角色定位（例如：高冷专家、邻家集美、吐槽役、热血创业者）
   - 分析语气背后的心理策略（如何拉近距离、建立信任、制造共鸣）
   - 提炼可复用的语气模板

2. **口头禅与高频词**：
   - 找出标志性口头禅（例如：”绝绝子”、”家人们”、”纯干货”）
   - 分析这些词汇的使用场景和效果
   - 总结同类型可替换词汇

3. **标点与Emoji使用规律**：
   - 统计使用频率和位置规律
   - 分析Emoji的情感表达作用
   - 提供Emoji使用建议（什么场景用什么类型）

4. **内容结构与节奏**：
   - 分析段落长度、换行习惯、分割线使用
   - 识别内容节奏（快慢、疏密）
   - 总结结构模板（如：痛点-解决方案-互动引导）

5. **创作逻辑与套路**：
   - 分析开头如何抓眼球
   - 中间如何保持吸引力
   - 结尾如何引导互动
   - 提炼可复用的创作套路

6. **举一反三的创作建议**：
   - 基于分析，提供3-5个具体的创作技巧
   - 说明如何在不同主题下应用这个风格
   - 强调：要学习风格和技巧，而不是照搬内容

**输出格式**：
必须返回一个符合以下结构的 JSON 对象，内容必须全中文：
{
  “tone”: “语气定位（简短概括，如：亲和专业型、高冷知识型）”,
  “keywords”: [“口头禅1”, “口头禅2”, “高频词3”],
  “emojiDensity”: “Emoji使用规律描述（如：每段结尾1个，强调处2-3个）”,
  “structure”: “内容结构分析（如：短句开头+3段干货+互动结尾）”,
  “writerPersonaPrompt”: “详细的创作指导（500字以上），包含：
1. 语气特点及使用场景
2. 常用句式和表达模板
3. 内容组织逻辑
4. Emoji和标点使用规则
5. 开头、中间、结尾的写作技巧
6. 举一反三：如何在不同主题下应用这个风格
7. 注意事项：避免生硬模仿，要自然融入

重要：这段指令将直接用于指导AI创作，必须详细、具体、可操作。”
}
`;

export const DEFAULT_MANUAL_PERSONA = {
  tone: "亲和、专业、有网感",
  keywords: ["绝绝子", "亲测有效", "建议收藏"],
  emojiDensity: "适中，每段结尾使用",
  structure: "标题吸睛 + 正文干货 + 标签结尾",
  writerPersonaPrompt: `你是一位专业的小红书博主。
1. 语气：像跟闺蜜聊天一样自然亲切，多用“呀”、“呢”。
2. 排版：段落清晰，多用Emoji点缀。
3. 重点：强调“亲身经历”和“真实感受”。
4. 结尾：引导用户互动。`
};

export const CLEAN_COPY_REGEX = /(\*\*|__|\#\#+\s?|`|^#\s|^\>\s)/gm;

export const DEFAULT_CONTENT_PLACEHOLDER = `标题：夏日护肤的3个小秘诀 ☀️

1. 补水是关键！💦
千万别忘了多喝水...

2. 防晒不能少 🧴
即使是阴天也要...

#护肤 #夏日 #变美`;

export const DB_INIT_SQL = `-- 1. Enable UUID extension
create extension if not exists "uuid-ossp";

-- 2. Create tables (Compatible with 'rows' suffix convention)

-- Profiles (Users)
create table if not exists public.profiles_rows (
  id uuid primary key default uuid_generate_v4(),
  username text unique not null,
  password text not null,
  role text default 'user',
  quota_remaining int default 100,
  created_at timestamptz default now(),
  data jsonb default '{}'::jsonb
);

-- Projects
create table if not exists public.projects (
  id text primary key,
  user_id uuid, 
  name text not null,
  updated_at timestamptz default now(),
  data jsonb default '{}'::jsonb
);

-- Config
create table if not exists public.app_config_rows (
  key text primary key,
  value jsonb
);

-- 3. 🔥 Create or Reset Admin Account (admin / admin123)
-- This will create the user if missing, OR update the password if it exists.
insert into public.profiles_rows (username, password, role, data)
values ('admin', 'admin123', 'admin', '{"isSuspended": false, "isDeleted": false}'::jsonb)
on conflict (username) do update
set password = 'admin123', 
    role = 'admin',
    data = jsonb_set(public.profiles_rows.data, '{isDeleted}', 'false');

-- 4. Force Enable RLS
alter table public.profiles_rows enable row level security;
alter table public.projects enable row level security;
alter table public.app_config_rows enable row level security;

-- 5. 🚑 Fix Permissions (Drop & Recreate Policies)
drop policy if exists "Public Access Profiles" on public.profiles_rows;
drop policy if exists "Public Access Profiles Rows" on public.profiles_rows;
create policy "Public Access Profiles Rows" on public.profiles_rows for all using (true) with check (true);

drop policy if exists "Public Access Projects" on public.projects;
create policy "Public Access Projects" on public.projects for all using (true) with check (true);

drop policy if exists "Public Access Config" on public.app_config_rows;
drop policy if exists "Public Access Config Rows" on public.app_config_rows;
create policy "Public Access Config Rows" on public.app_config_rows for all using (true) with check (true);
`;
