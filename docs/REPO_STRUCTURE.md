# 仓库结构

## 主目录

- `backend/`：FastAPI、业务服务、测试、迁移
- `mytxt-ui/`：统一 React 控制台
- `nginx/`：反向代理配置
- `docs/`：项目文档

## 根目录保留脚本

- `start.sh`
- `start-message-center-local.sh`
- `stop-message-center-local.sh`

## 工具脚本

根目录其余大量 Python / Shell 脚本主要分为：

- 云机创建 / 导入 / 复制
- 注册、养号、批量任务
- 代理 / 验证码 / 接码辅助
- 临时排障和一次性运维脚本

## 运行产物

- `run-logs/`
- `tmp-screens/`
- `tmp-backups/`
- `tmp-codex/`
- `.cache/`
- `mytxt-ui/dist/`
- `mytxt-ui/node_modules/`
- `moyunteng.db*`
- `backend/moyunteng.db*`
