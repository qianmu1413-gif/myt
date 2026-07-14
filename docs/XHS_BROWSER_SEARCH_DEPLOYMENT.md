# 小红书浏览器搜索部署设计

这版设计的目标不是“继续修搜索 API”，而是把已经验证可行的“真实搜索结果页抓取”做成服务器可部署能力。

## 设计原则

- 搜索走真实浏览器页，不再依赖 `Spider_XHS` 的关键词搜索接口
- 推荐流和详情补全继续复用现有 `Spider_XHS` 链路
- 一套接口，两条通道：`api`、`browser`、`hybrid`
- 默认推荐 `hybrid`
  - 频道抓取走 API
  - 关键词搜索优先走 API
  - API 被识别成 `guest / -104` 时自动切浏览器搜索

## 代码入口

- 网关调度：`/Users/qian/Downloads/魔云腾/backend/app/services/spider_xhs_gateway.py`
- 浏览器搜索：`/Users/qian/Downloads/魔云腾/backend/app/services/xhs_browser_search_service.py`
- 热点池业务：`/Users/qian/Downloads/魔云腾/backend/app/services/xhs_hotspot_service.py`
- 请求参数：`/Users/qian/Downloads/魔云腾/backend/app/schemas/content_studio.py`

## 新增配置

建议放在 `backend/.env`：

```env
XHS_HOTSPOT_SEARCH_STRATEGY=hybrid
XHS_BROWSER_SEARCH_ENABLED=true
XHS_BROWSER_BASE_URL=https://www.rednote.com
XHS_BROWSER_PROFILE_DIR=/data/xhs-browser-profile
XHS_BROWSER_HEADLESS=false
XHS_BROWSER_PROXY_URL=
XHS_BROWSER_NAV_TIMEOUT_MS=45000
XHS_BROWSER_RESULT_LIMIT=24
XHS_BROWSER_DETAIL_LIMIT=8
XHS_BROWSER_SCROLL_ROUNDS=2
XHS_BROWSER_SLOW_MO_MS=0
```

说明：

- `XHS_BROWSER_PROFILE_DIR` 是最关键的。服务器浏览器登录态、Cookie、指纹缓存都放这里
- `XHS_BROWSER_HEADLESS=false` 更稳，适合远程桌面接管和重新扫码
- `XHS_BROWSER_RESULT_LIMIT` 控制每个关键词先抓多少条列表
- `XHS_BROWSER_DETAIL_LIMIT` 控制最多补多少条详情，避免请求过多

## 推荐部署拓扑

### 1. 主应用服务

- 负责项目、任务、热点入库、热度排序、自动编排
- 保留现在的 FastAPI + 数据库结构

### 2. 浏览器采集节点

- 单独一台有状态机器，跑 Chromium 持久化 Profile
- 允许人工远程接入，专门用于首次登录和失效重登
- 固定一条稳定网络出口，不要频繁切代理

### 3. 浏览器 Profile 持久化目录

- 必须挂载持久卷
- 不建议做成每次重启都丢状态的无状态容器

## 容器构建

如果这台服务要承担浏览器搜索，需要在构建时带上 Chromium：

```bash
docker build --build-arg INSTALL_PLAYWRIGHT_BROWSER=1 -t moyunteng-backend ./backend
```

如果浏览器搜索单独部署在采集节点，也可以只给采集节点镜像开启这个参数。

## 运行流程

### 手动登录阶段

1. 启动浏览器搜索节点
2. 打开挂载到 `XHS_BROWSER_PROFILE_DIR` 的 Chromium
3. 手动登录小红书 Web
4. 搜一次关键词确认页面能正常返回结果
5. 之后服务复用同一个 profile

### 任务执行阶段

1. 热点池接口收到关键词和频道
2. 频道继续走 API 推荐流
3. 关键词先判断当前 Spider_XHS 登录态有没有搜索权限
4. 有权限就走 API
5. 没权限就切浏览器搜索页抓列表
6. 只对前几条做详情补全
7. 落库后继续沿用原有热度排序和热点生成流程

## 避免封控的运行策略

- 一账号、一浏览器目录、一固定 IP
- 同一账号同一时刻只跑一个搜索任务
- 先抓列表，再补前 `8-10` 条详情
- 做 `note_id / source_url` 去重，不重复打开同一篇笔记
- 遇到登录页、风险页、验证码页立即暂停，不要连续重试
- 不建议多账号并发、频繁换代理、频繁切浏览器指纹

## 当前这版能力边界

已经落地：

- 策略切换：`api / browser / hybrid`
- API 搜索受限时自动切浏览器搜索
- 浏览器搜索支持持久化 Profile
- 关键词搜索先抓列表，再按上限补详情

后续增强建议：

- 给热点池前端补一个“搜索策略”开关
- 补浏览器登录状态探测接口
- 把相关词扩词也接入自动编排
- 给浏览器采集节点加暂停/恢复和风险报警
