# 魔云腾云机控制系统 - 快速开始指南

## 当前统一使用说明

以后统一只用这一套标准入口：

- 主调度入口：`/Users/qian/Downloads/魔云腾/xhs_batch_scheduler.py`
- 标准配置：`/Users/qian/Downloads/魔云腾/configs/xhs_register_backup_standard.json`

配套说明：

- `/Users/qian/Downloads/魔云腾/docs/PRIMARY_ENTRYPOINTS.md`
- `/Users/qian/Downloads/魔云腾/docs/REGISTER_BACKUP_STANDARD.md`

> 其它注册/备份入口脚本与实验配置已经迁移到 `deprecated/`，以后不要再从那些入口启动。

## 项目已完成的功能

### ✅ 已实现
1. **基础框架**
   - FastAPI 后端应用
   - Vue 3 + Element Plus 前端
   - Docker Compose 容器编排
   - PostgreSQL + Redis + RabbitMQ

2. **魔云腾API集成**
   - 完整的API客户端封装 (`services/moyunteng_api.py`)
   - 支持50+个官方API接口
   - 设备信息管理、应用管理、ADB命令、文件管理、代理设置等

3. **设备管理**
   - 设备CRUD操作
   - 设备状态监控
   - 设备心跳检测
   - 批量操作支持
   - 设备统计信息

4. **任务调度系统**
   - Celery分布式任务队列
   - 定时任务（检查离线设备、更新统计）
   - 异步任务执行
   - 任务失败重试机制

5. **前端界面**
   - 仪表盘
   - 设备管理页面
   - 账号管理页面
   - 任务管理页面
   - 数据统计页面

## 快速启动

### 1. 配置环境变量

```bash
cd "/Users/qian/Downloads/魔云腾"
cp backend/.env.example backend/.env
```

编辑 `backend/.env` 文件，配置魔云腾API信息：
```env
MOYUNTENG_API_URL=https://api.moyunteng.com
MOYUNTENG_API_KEY=your-api-key-here
```

### 2. 启动所有服务

```bash
docker-compose up -d
```

这将启动以下服务：
- PostgreSQL (端口 5432)
- Redis (端口 6379)
- RabbitMQ (端口 5672, 管理界面 15672)
- FastAPI 后端 (端口 8000)
- Celery Worker
- Celery Beat (定时任务)
- Flower (Celery监控, 端口 5555)
- Vue 前端 (端口 3000)
- Nginx (端口 80)

### 3. 访问服务

- **前端界面**: http://localhost
- **API文档**: http://localhost:8000/docs
- **Celery监控**: http://localhost:5555
- **RabbitMQ管理**: http://localhost:15672 (guest/guest)

### 4. 测试API

#### 创建设备
```bash
curl -X POST "http://localhost:8000/api/v1/devices/" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "device001",
    "device_name": "测试设备1",
    "ip_address": "192.168.1.100",
    "port": 10008,
    "group_name": "测试组"
  }'
```

#### 获取设备列表
```bash
curl "http://localhost:8000/api/v1/devices/"
```

#### 获取设备统计
```bash
curl "http://localhost:8000/api/v1/devices/statistics"
```

## 核心API接口

### 设备管理
- `POST /api/v1/devices/` - 创建设备
- `GET /api/v1/devices/` - 获取设备列表
- `GET /api/v1/devices/{id}` - 获取设备详情
- `PUT /api/v1/devices/{id}` - 更新设备
- `DELETE /api/v1/devices/{id}` - 删除设备
- `POST /api/v1/devices/{id}/heartbeat` - 更新心跳
- `POST /api/v1/devices/{id}/test-connection` - 测试连接
- `GET /api/v1/devices/statistics` - 获取统计信息

### 魔云腾API功能

已封装的魔云腾API功能（通过 `MoyuntengAPIClient`）：

**设备信息管理**
- 备份/还原设备信息
- 更新设备信息
- 随机设备信息
- 更新指纹信息

**应用管理**
- 设置应用Root权限
- 隐藏应用
- 设置应用权限
- 伪装应用
- 导出/导入应用信息
- 后台保活

**ADB命令**
- 执行任意ADB命令

**文件管理**
- 获取文件列表
- 下载文件

**代理设置**
- 查询/设置/停止S5代理
- 设置域名过滤

**摄像头和视频流**
- 获取/设置视频流
- 虚拟摄像头控制
- 旋转摄像头

**其他功能**
- 设置语言和国家
- 设置经纬度
- 剪贴板操作
- 发送短信
- 添加联系人
- 切换输入法
- 更新谷歌信息

## 使用示例

### Python调用魔云腾API

```python
from app.services.moyunteng_api import MoyuntengAPIClient

# 创建客户端
client = MoyuntengAPIClient(ip="192.168.1.100", port=10008)

# 备份设备信息
result = await client.backup_device_info()

# 执行ADB命令
result = await client.execute_adb_command("shell getprop")

# 设置代理
result = await client.set_proxy(
    ip="proxy.example.com",
    port=1080,
    username="user",
    password="pass"
)

# 关闭客户端
await client.close()
```

### 通过Celery执行异步任务

```python
from app.tasks.device_tasks import execute_device_command

# 提交异步任务
task = execute_device_command.delay(
    device_id=1,
    command="backup_info"
)

# 获取任务结果
result = task.get(timeout=30)
```

## 下一步开发

### 待实现功能

1. **账号管理模块**
   - 账号CRUD接口
   - 账号与设备绑定
   - 账号状态追踪

2. **小红书自动化**
   - 账号注册
   - 账号登录
   - 发布笔记
   - 点赞/评论/关注
   - 养号策略

3. **任务管理**
   - 任务CRUD接口
   - 任务调度和执行
   - 任务进度追踪
   - 任务结果统计

4. **数据统计**
   - 实时数据大屏
   - 历史数据分析
   - 报表生成

5. **用户认证**
   - JWT登录
   - 权限管理

## 开发指南

### 添加新的API接口

1. 在 `app/services/moyunteng_api.py` 中添加方法
2. 在 `app/api/v1/` 中创建路由
3. 在 `app/main.py` 中注册路由

### 添加新的Celery任务

1. 在 `app/tasks/` 中创建任务文件
2. 在 `app/tasks/celery_app.py` 中注册任务
3. 配置定时任务（如需要）

### 查看日志

```bash
# 查看所有服务日志
docker-compose logs -f

# 查看特定服务日志
docker-compose logs -f backend
docker-compose logs -f celery_worker
docker-compose logs -f frontend
```

## 故障排查

### 容器启动失败
```bash
# 查看容器状态
docker-compose ps

# 重启服务
docker-compose restart

# 重新构建
docker-compose up -d --build
```

### 数据库连接失败
```bash
# 检查PostgreSQL
docker-compose exec postgres psql -U moyunteng -d moyunteng_db

# 重置数据库
docker-compose down -v
docker-compose up -d
```

### Celery任务不执行
```bash
# 查看Celery Worker日志
docker-compose logs -f celery_worker

# 查看Flower监控
open http://localhost:5555
```

## 技术栈

- **后端**: Python 3.11, FastAPI, SQLAlchemy, Celery
- **前端**: Vue 3, Element Plus, Pinia
- **数据库**: PostgreSQL 15, Redis 7
- **消息队列**: RabbitMQ 3.12
- **部署**: Docker, Docker Compose, Nginx

## 项目结构

```
魔云腾/
├── backend/                    # 后端服务
│   ├── app/
│   │   ├── api/v1/            # API路由
│   │   │   └── devices.py     # 设备管理API
│   │   ├── models/            # 数据模型
│   │   ├── schemas/           # 数据验证
│   │   ├── services/          # 业务逻辑
│   │   │   ├── moyunteng_api.py    # 魔云腾API封装
│   │   │   └── device_manager.py   # 设备管理服务
│   │   ├── tasks/             # Celery任务
│   │   │   ├── celery_app.py       # Celery配置
│   │   │   └── device_tasks.py     # 设备任务
│   │   └── utils/             # 工具函数
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/                   # 前端服务
│   ├── src/
│   │   ├── views/             # 页面组件
│   │   ├── components/        # 通用组件
│   │   └── router/            # 路由配置
│   └── Dockerfile
├── docker-compose.yml          # Docker编排
└── README.md
```

## 贡献

欢迎提交Issue和Pull Request！

## 许可证

MIT License
