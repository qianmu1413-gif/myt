# 魔云腾云机批量控制系统

一个基于 Python FastAPI + React 的云机批量控制系统，用于管理魔云腾云机设备，实现小红书账号的自动化运营。

## 当前唯一标准入口

以后统一只用这一套主链路：

1. `/Users/qian/Downloads/魔云腾/xhs_batch_scheduler.py`
2. `/Users/qian/Downloads/魔云腾/backend/app/services/xhs_registration_pipeline.py`
3. `/Users/qian/Downloads/魔云腾/xiaohongshu_register_optimized.py`
4. `/Users/qian/Downloads/魔云腾/xhs_app_backup_restore.py`
5. `/Users/qian/Downloads/魔云腾/backend/app/services/xhs_app_backup_restore.py`

唯一标准配置：

- `/Users/qian/Downloads/魔云腾/configs/xhs_register_backup_standard.json`

说明文档：

- `/Users/qian/Downloads/魔云腾/docs/PRIMARY_ENTRYPOINTS.md`
- `/Users/qian/Downloads/魔云腾/docs/REGISTER_BACKUP_STANDARD.md`

> 以后批量注册、单次注册、注册后备份，都统一走这一套；旧入口脚本和实验配置已经迁移到 `deprecated/` 目录，不再作为主入口使用。

当前主流程已固化为：

- 7 个坑位固定各自订单
- 每次注册前只在当前坑位自己的订单上换出新 IP
- 默认不指定地区，只有显式传入时才做地区限制

## 功能特性

- 🖥️ **设备管理**: 批量管理200+台云机设备，支持设备分组、状态监控
- 👤 **账号管理**: 小红书账号批量管理，账号状态追踪
- 📋 **任务调度**: 基于Celery的分布式任务队列，支持定时任务和优先级调度
- 📊 **数据统计**: 实时数据统计和可视化展示
- 🔐 **安全认证**: JWT身份认证，敏感数据加密存储

## 技术栈

### 后端
- FastAPI 0.110+ - 现代化异步Web框架
- SQLAlchemy 2.0+ - ORM框架
- PostgreSQL 15+ - 主数据库
- Redis 7.0+ - 缓存和会话存储
- Celery 5.3+ - 分布式任务队列
- RabbitMQ 3.12+ - 消息中间件
- Playwright - 浏览器自动化

### 前端
- React 19 - 前端框架
- Vite - 构建工具
- Tailwind CSS - 样式体系
- Motion - 动效

### 部署
- Docker & Docker Compose
- Nginx - 反向代理

## 快速开始

### 前置要求

- Docker 20.10+
- Docker Compose 2.0+

### 安装步骤

1. 克隆项目（包含两个前端子仓库）
```bash
git clone --recurse-submodules https://github.com/qianmu1413-gif/myt.git 魔云腾
cd 魔云腾
# 已经普通 clone 的项目执行：
git submodule update --init --recursive
```

2. 配置环境变量
```bash
cp backend/.env.example backend/.env
# 编辑 backend/.env 文件，配置魔云腾API密钥等信息
```

3. 启动服务
```bash
make up
```

4. 访问服务
- 前端界面: http://localhost
- 后端API文档: http://localhost:8000/docs
- Celery监控: http://localhost:5555
- RabbitMQ管理: http://localhost:15672 (guest/guest)

## 项目结构

```
moyunteng-control/
├── backend/                 # 后端服务
│   ├── app/
│   │   ├── models/         # 数据模型
│   │   ├── schemas/        # 数据验证
│   │   ├── api/            # API路由
│   │   ├── services/       # 业务逻辑
│   │   ├── tasks/          # Celery任务
│   │   └── utils/          # 工具函数
│   ├── requirements.txt
│   └── Dockerfile
├── mytxt-ui/               # 统一前端服务
│   ├── src/
│   │   ├── views/         # 页面组件
│   │   ├── components/    # 通用组件
│   │   ├── data/          # API 与数据层
│   │   └── lib/           # 通用工具
│   ├── package.json
│   └── dist/              # 构建产物
├── nginx/                  # Nginx配置
└── docker-compose.yml      # Docker编排
```

## 开发指南

### 本地开发

#### 后端开发
```bash
cd backend
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

#### 前端开发
```bash
cd mytxt-ui
npm install
npm run dev
```

### 数据库迁移

```bash
# 进入后端容器
docker-compose exec backend bash

# 创建迁移
alembic revision --autogenerate -m "描述"

# 执行迁移
alembic upgrade head
```

## 核心功能

### 1. 设备管理
- 添加/删除/编辑设备
- 设备状态实时监控
- 设备分组管理
- 批量操作

### 2. 账号管理
- 账号批量导入
- 账号状态追踪
- 账号与设备绑定

### 3. 任务调度
- 支持多种任务类型（注册、发布、点赞、评论、关注）
- 定时任务调度
- 任务优先级管理
- 失败自动重试

### 4. 小红书自动化
- 账号注册
- 发布笔记
- 点赞/评论/关注
- 养号策略

## API文档

启动服务后访问 http://localhost:8000/docs 查看完整的API文档。

## 配置说明

### 环境变量

在 `backend/.env` 文件中配置以下变量：

```env
# 数据库配置
DATABASE_URL=postgresql+asyncpg://moyunteng:moyunteng123@postgres:5432/moyunteng_db

# Redis配置
REDIS_URL=redis://redis:6379/0

# Celery配置
CELERY_BROKER_URL=amqp://guest:guest@rabbitmq:5672//
CELERY_RESULT_BACKEND=redis://redis:6379/1

# JWT密钥（生产环境必须修改）
SECRET_KEY=your-secret-key-change-in-production

# 魔云腾API配置
MOYUNTENG_API_URL=https://api.moyunteng.com
MOYUNTENG_API_KEY=your-api-key-here
```

## 监控和日志

- **Celery监控**: 访问 http://localhost:5555 查看任务执行情况
- **RabbitMQ管理**: 访问 http://localhost:15672 管理消息队列
- **应用日志**: `docker-compose logs -f [service_name]`

## 性能优化

系统支持200+台设备并发管理，关键优化点：

1. **数据库连接池**: 配置了20个连接，最大溢出40个
2. **Redis缓存**: 缓存热点数据，减少数据库查询
3. **Celery分布式**: 支持水平扩展Worker数量
4. **异步IO**: FastAPI原生异步支持

## 安全注意事项

1. **修改默认密钥**: 生产环境必须修改 `SECRET_KEY`
2. **数据库密码**: 修改默认的数据库密码
3. **API密钥**: 妥善保管魔云腾API密钥
4. **HTTPS**: 生产环境建议启用HTTPS
5. **防火墙**: 限制数据库和Redis的外部访问

## 故障排查

### 常见问题

1. **容器启动失败**
   - 检查端口是否被占用
   - 查看日志: `docker-compose logs [service_name]`

2. **数据库连接失败**
   - 确认PostgreSQL容器已启动
   - 检查DATABASE_URL配置

3. **Celery任务不执行**
   - 检查RabbitMQ是否正常运行
   - 查看Celery Worker日志

## 后续开发计划

- [ ] 实现魔云腾API完整集成
- [ ] 完善小红书自动化功能
- [ ] 添加更多数据统计图表
- [ ] 实现用户权限管理
- [ ] 添加系统监控告警
- [ ] 支持更多平台（抖音、快手等）

## 许可证

MIT License

## 联系方式

如有问题或建议，请提交Issue。
