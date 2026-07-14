# 架构说明

## 真实入口

- 后端：`/Users/qian/Downloads/魔云腾/backend/app/main.py`
- 前端：`/Users/qian/Downloads/魔云腾/mytxt-ui/src/main.tsx`
- 反向代理：`/Users/qian/Downloads/魔云腾/nginx/nginx.conf`
- 容器编排：`/Users/qian/Downloads/魔云腾/docker-compose.yml`
- 一键启动：`/Users/qian/Downloads/魔云腾/start.sh`

## 分层

### 1. 前端层

- React 控制台
- 负责页面、路由、WebSocket 订阅和运营工作台交互

### 2. 后端层

- FastAPI 提供 API
- `backend/app/services/` 承载核心业务
- Celery 负责异步任务

### 3. 基础设施层

- PostgreSQL：主数据
- Redis：缓存 / 结果
- RabbitMQ：任务队列
- Nginx：统一入口

## 运行边界

主系统长期维护范围：

- `backend/`
- `mytxt-ui/`
- `nginx/`
- `docker-compose.yml`
- `start.sh`
- `start-message-center-local.sh`
- `stop-message-center-local.sh`

根目录其他大部分脚本更接近：

- 运维工具
- 云机实验脚本
- 一次性导入导出脚本
- 验证码 / 注册专项工具

## 运行产物

以下内容属于运行产物或临时目录，不作为主代码：

- `run-logs/`
- `tmp-screens/`
- `tmp-backups/`
- `tmp-codex/`
- `.cache/`
- `mytxt-ui/dist/`
- `mytxt-ui/node_modules/`
- `backend/.venv*/`
- `moyunteng.db*`
- `backend/moyunteng.db*`
