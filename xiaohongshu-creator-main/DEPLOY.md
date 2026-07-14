# 部署指南

本指南将帮助您将小红书内容创作工具部署到云端，以便连接 Supabase 数据库。

## 🎯 推荐部署方案（按性价比排序）

### 方案一：Vercel（推荐 ⭐⭐⭐⭐⭐）
**优点：**
- ✅ 完全免费（个人项目）
- ✅ 自动 HTTPS
- ✅ 全球 CDN 加速
- ✅ 自动部署（连接 GitHub）
- ✅ 零配置，开箱即用

**部署步骤：**

1. **准备代码**
   ```bash
   # 确保代码已提交到 GitHub
   git add .
   git commit -m "准备部署"
   git push origin main
   ```

2. **登录 Vercel**
   - 访问 https://vercel.com
   - 使用 GitHub 账号登录

3. **导入项目**
   - 点击 "Add New Project"
   - 选择您的 GitHub 仓库
   - Vercel 会自动检测 Vite 项目

4. **配置环境变量（可选）**
   - 在项目设置中添加环境变量（如果需要覆盖默认配置）
   - 项目已内置 Supabase 配置，通常不需要额外配置

5. **部署**
   - 点击 "Deploy"
   - 等待构建完成（约 1-2 分钟）
   - 获得部署 URL（如：`https://your-project.vercel.app`）

6. **测试登录**
   - 访问部署的 URL
   - 使用默认账号登录：
     - 用户名：`admin`
     - 密码：`admin123`

---

### 方案二：Netlify（备选 ⭐⭐⭐⭐）
**优点：**
- ✅ 完全免费（100GB 带宽/月）
- ✅ 自动 HTTPS
- ✅ 全球 CDN
- ✅ 支持持续部署

**部署步骤：**

1. **准备代码**
   ```bash
   git add .
   git commit -m "准备部署"
   git push origin main
   ```

2. **登录 Netlify**
   - 访问 https://netlify.com
   - 使用 GitHub 账号登录

3. **导入项目**
   - 点击 "Add new site" → "Import an existing project"
   - 选择 GitHub 仓库
   - 构建设置会自动识别（使用 `netlify.toml`）

4. **部署**
   - 点击 "Deploy site"
   - 等待构建完成
   - 获得部署 URL

---

### 方案三：Cloudflare Pages（备选 ⭐⭐⭐⭐）
**优点：**
- ✅ 完全免费（无限带宽）
- ✅ 全球最快的 CDN
- ✅ 自动 HTTPS

**部署步骤：**

1. **准备代码**
   ```bash
   git add .
   git commit -m "准备部署"
   git push origin main
   ```

2. **登录 Cloudflare**
   - 访问 https://pages.cloudflare.com
   - 使用账号登录

3. **创建项目**
   - 点击 "Create a project"
   - 连接 GitHub 仓库
   - 构建配置：
     - Build command: `npm run build`
     - Build output directory: `dist`

4. **部署**
   - 点击 "Save and Deploy"
   - 等待构建完成

---

## 🔧 部署前检查清单

- [x] ✅ 代码已提交到 Git
- [x] ✅ Supabase 配置已正确（已在代码中配置）
- [x] ✅ 数据库已初始化（运行 `DB_INIT_SQL` 在 Supabase SQL Editor）
- [x] ✅ 默认管理员账号已创建（admin/admin123）

## 🌱 环境变量 & 系统配置

本项目前端使用 **Vite**，仅会暴露以 `VITE_` 开头的环境变量到浏览器端。

**建议做法：**

- **AI / XHS / 发布服务密钥**：优先在后台 `系统配置`（AdminPanel）里填写并保存到 Supabase 数据库；
- 如需通过构建环境注入（例如 Vercel 的 Environment Variables），请使用以下变量名：

```bash
# Gemini / AI 网关
VITE_GEMINI_API_KEY=你的_Gemini_或网关_Key
VITE_GEMINI_BASE_URL=https://api.vectorengine.ai/v1
VITE_GEMINI_MODEL=gemini-3-flash-preview

# 小红书解析服务
VITE_XHS_API_KEY=你的_XHS_API_Key
VITE_XHS_API_URL=https://xiaohongshu.day/api/v1/note

# COS 对象存储（如必须在前端使用，建议只保留测试项目，用完即删）
VITE_COS_SECRET_ID=你的_COS_SecretId
VITE_COS_SECRET_KEY=你的_COS_SecretKey
VITE_COS_BUCKET=你的_COS_桶名
VITE_COS_REGION=ap-shanghai

# 发布服务
VITE_PUBLISH_API_KEY=你的_发布服务_Key
VITE_PUBLISH_TARGET_URL=https://www.myaibot.vip/api/rednote/publish
VITE_PUBLISH_PROXY_URL=https://corsproxy.io/?
```

> ⚠️ 安全提示：前端代码 **无法完全隐藏** 任何放进去的 Key，正式生产环境请优先通过后端中转 / 临时签名的方式调用第三方服务。

## 📝 数据库初始化

如果您的 Supabase 数据库还没有初始化，请按以下步骤操作：

1. **登录 Supabase Dashboard**
   - 访问 https://supabase.com/dashboard
   - 选择您的项目

2. **运行 SQL 脚本**
   - 进入 "SQL Editor"
   - 复制 `constants.ts` 中的 `DB_INIT_SQL` 内容
   - 粘贴并执行

3. **验证表结构**
   - 进入 "Table Editor"
   - 确认以下表已创建：
     - `profiles_rows`（用户表）
     - `projects`（项目表）
     - `app_config_rows`（配置表）

## 🚀 部署后验证

部署完成后，请验证以下功能：

1. **访问网站**
   - 打开部署的 URL
   - 确认页面正常加载

2. **测试登录**
   - 使用 `admin` / `admin123` 登录
   - 确认能成功进入工作台

3. **测试功能**
   - 创建新项目
   - 测试内容生成
   - 测试保存功能

## 🐛 常见问题

### Q: 部署后无法登录？
**A:** 检查以下几点：
1. 确认 Supabase 数据库已初始化
2. 检查浏览器控制台是否有错误
3. 确认 Supabase URL 和 Key 配置正确

### Q: 构建失败？
**A:** 检查：
1. Node.js 版本（推荐 18+）
2. 依赖安装是否成功
3. 查看构建日志中的具体错误

### Q: 如何更新部署？
**A:** 
- **Vercel/Netlify/Cloudflare Pages**: 推送到 GitHub 后自动部署
- 或手动触发重新部署

## 💰 成本对比

| 平台 | 免费额度 | 推荐度 |
|------|---------|--------|
| Vercel | 100GB/月 | ⭐⭐⭐⭐⭐ |
| Netlify | 100GB/月 | ⭐⭐⭐⭐ |
| Cloudflare Pages | 无限 | ⭐⭐⭐⭐ |

**结论：** 对于个人项目，以上平台都完全免费，推荐使用 Vercel（最简单）。

---

## 📞 需要帮助？

如果遇到问题，请检查：
1. 浏览器控制台错误
2. 部署平台的构建日志
3. Supabase 数据库连接状态

祝部署顺利！🎉


