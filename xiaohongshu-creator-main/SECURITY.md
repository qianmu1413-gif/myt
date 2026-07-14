# 🔒 安全配置指南

## ⚠️ 当前安全风险

你的担心是对的！当前配置存在以下安全风险：

### 1. **数据库访问风险**
- ❌ RLS 策略过于宽松（`using (true)`）
- ❌ 任何人都能读取 `app_config_rows` 表
- ❌ API 密钥暴露在前端

### 2. **代码仓库泄露**
- ❌ `init-database.js` 包含明文密钥
- ❌ Service Role Key 暴露在代码中
- ❌ 如果推送到 GitHub，密钥会被公开

### 3. **前端暴露**
- ❌ 密钥通过 API 发送到浏览器
- ❌ 开发者工具可以查看所有密钥
- ❌ XSS 攻击可能窃取密钥

---

## ✅ 推荐的安全方案

### 方案 1：仅后端访问（最安全）⭐️

**适用场景**：生产环境，多用户系统

```sql
-- 配置表只允许 service_role 访问
create policy "Service Role Only Config"
on public.app_config_rows for all
using (auth.jwt()->>'role' = 'service_role')
with check (auth.jwt()->>'role' = 'service_role');
```

**优点**：
- ✅ 前端完全无法访问密钥
- ✅ 需要创建 Supabase Edge Functions 来代理 API 调用
- ✅ 最安全的方案

**缺点**：
- ❌ 需要额外开发后端 API
- ❌ 管理员无法在前端直接修改配置

---

### 方案 2：仅管理员访问（平衡方案）⭐️⭐️⭐️

**适用场景**：小型团队，信任的管理员

```sql
-- 只有管理员角色可以访问配置
create policy "Admin Only Config"
on public.app_config_rows for all
using (
  exists (
    select 1 from public.profiles_rows
    where id = auth.uid() and role = 'admin'
  )
)
with check (
  exists (
    select 1 from public.profiles_rows
    where id = auth.uid() and role = 'admin'
  )
);
```

**优点**：
- ✅ 普通用户无法访问密钥
- ✅ 管理员可以在前端修改配置
- ✅ 实现简单

**缺点**：
- ⚠️ 管理员浏览器可能被攻击
- ⚠️ 需要确保管理员账号安全

---

### 方案 3：环境变量（推荐用于单用户）⭐️⭐️

**适用场景**：个人项目，单管理员

将密钥存储在 Vercel 环境变量中，不存数据库：

```bash
# Vercel 环境变量
VITE_GEMINI_API_KEY=sk-xxx
VITE_XHS_API_KEY=sk_xxx
VITE_COS_SECRET_ID=AKID...
VITE_COS_SECRET_KEY=xxx
```

**优点**：
- ✅ 密钥不在数据库中
- ✅ 不会被普通用户访问
- ✅ Vercel 环境变量加密存储

**缺点**：
- ❌ 仍然会暴露在前端代码中
- ❌ 修改配置需要重新部署

---

## 🛡️ 立即采取的安全措施

### 1. 更新 RLS 策略（必须）

运行 `init-database-secure.js` 或在 Supabase SQL Editor 中执行：

```sql
-- 删除不安全的策略
drop policy if exists "Public Access Config Rows" on public.app_config_rows;

-- 创建安全策略（选择方案 1 或方案 2）
-- 方案 1：仅 service_role
create policy "Service Role Only Config"
on public.app_config_rows for all
using (auth.jwt()->>'role' = 'service_role');

-- 或方案 2：仅管理员
create policy "Admin Only Config"
on public.app_config_rows for all
using (
  exists (
    select 1 from public.profiles_rows
    where id = auth.uid() and role = 'admin'
  )
);
```

### 2. 保护敏感文件

创建 `.gitignore`：

```bash
# 敏感配置文件
init-database.js
init-api-config.js
init-database-secure.js
.env.local
.env.production
```

### 3. 更换所有密钥（强烈建议）

由于密钥已经暴露在代码中，建议立即更换：

1. **Gemini API Key** - 在 https://api.vectorengine.ai 重新生成
2. **小红书 API Key** - 在 https://xiaohongshu.day 重新生成
3. **腾讯云 COS** - 在控制台创建新的子账号密钥
4. **发布服务 API Key** - 联系服务商重新生成

---

## 📋 安全检查清单

- [ ] 更新 RLS 策略为"仅管理员"或"仅 service_role"
- [ ] 将敏感文件添加到 `.gitignore`
- [ ] 更换所有 API 密钥
- [ ] 修改默认管理员密码（admin123）
- [ ] 检查 Git 历史是否包含敏感信息
- [ ] 定期轮换 API 密钥（建议每 3 个月）

---

## 🚀 推荐做法

### 对于你的项目（小红书创作工具）

我建议使用 **方案 2：仅管理员访问**，因为：

1. ✅ 你是唯一的管理员，风险可控
2. ✅ 可以在管理面板直接修改配置
3. ✅ 普通用户完全无法访问密钥
4. ✅ 实现简单，不需要额外后端

**立即执行**：
```bash
node init-database-secure.js
```

这会更新 RLS 策略，只允许管理员访问配置表。
