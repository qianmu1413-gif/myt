# 小红书养号模块使用指南

> 说明：本文件最早是给旧版 `simple automation` 养号脚本写的。当前生产链路已经统一到 `BatchNurtureService -> xhs_nurture_runner.py -> xhs_nurture_flow.py`，推荐优先使用下方“当前生产入口”。

统一架构说明见：`NURTURING_ARCHITECTURE.md`

## 📋 功能概述

基于云机ADB的小红书养号系统，支持：
- ✅ 单设备养号
- ✅ 批量养号（多设备并发）
- ✅ 连续多日养号
- ✅ 三种强度等级
- ✅ 智能随机行为
- ✅ 防检测机制

## 🚀 快速开始

### 当前生产入口

- Web 批量养号：`/api/v1/nurturing`，前端页面是“批量养号中心”
- AccountOps 账号池养号：`/api/v1/account-ops/nurture-batches`
- CLI 统一入口：`python3 xhs_nurture_scheduler.py --config configs/xhs_nurture_scheduler_100.json`

### 1. 安装依赖

```bash
cd backend
pip install -r requirements.txt
```

### 2. 配置批量任务

编辑 `configs/xhs_nurture_scheduler_100.json`，使用统一的 `account_ids + search_tasks` 结构：

```json
{
  "name": "xhs-batch-nurture",
  "account_ids": [101, 102],
  "search_tasks": [
    {
      "keyword": "中铁咏月台",
      "target_users": ["示例博主A"],
      "note_title_keywords": ["户型", "实景"]
    }
  ]
}
```

### 3. 运行测试

```bash
# 只创建批次，不实际执行
python3 xhs_nurture_scheduler.py --config configs/xhs_nurture_scheduler_100.json --prepare-only

# 创建并执行批量养号
python3 xhs_nurture_scheduler.py --config configs/xhs_nurture_scheduler_100.json
```

## 📊 养号强度说明

| 强度 | 时长 | 操作 | 适用场景 |
|------|------|------|---------|
| **light** | 10-15分钟 | 浏览+点赞 | 新账号初期 |
| **normal** | 20-30分钟 | 浏览+点赞+搜索 | 日常养号 |
| **heavy** | 40-60分钟 | 深度浏览+多次搜索 | 快速提升权重 |

## 🎯 养号策略

### 单设备养号

```bash
python3 xhs_nurture_flow.py <cloud_ip> <adb_port> --keyword 中铁咏月台 --target-users 示例博主A
```

### 批量养号

```bash
python3 xhs_nurture_scheduler.py --config configs/xhs_nurture_scheduler_100.json
```

### 连续多日养号

```bash
# 推荐由外部调度器定时调用统一入口
python3 xhs_nurture_scheduler.py --config configs/xhs_nurture_scheduler_100.json
```

## 🔧 历史功能说明

以下内容来自旧版 simple automation，仅作为排查背景保留；新增和生产养号都应走统一主链路。

### 1. 浏览首页

```python
# 浏览5分钟
result = await automation.browse_feed(duration_minutes=5)

# 返回统计
# {
#   "browse_count": 15,  # 浏览次数
#   "like_count": 4,     # 点赞次数
#   "duration": 5        # 时长
# }
```

### 2. 智能点赞

- 30%概率点赞
- 双击屏幕（模拟真人）
- 随机位置偏移

### 3. 随机行为

- 滑动速度随机（300±50ms）
- 停留时间随机（2-5秒）
- 10%概率点击详情

## 📈 性能指标

| 指标 | 数值 |
|------|------|
| 单设备养号时长 | 10-60分钟 |
| 批量并发数 | 5-20设备 |
| 操作间隔 | 1-3秒 |
| 设备间隔 | 60-180秒 |
| 成功率 | >95% |

## ⚠️ 注意事项

### 1. 养号建议

- **新账号**：前3天使用 `light` 强度
- **正常账号**：使用 `normal` 强度
- **快速提权**：使用 `heavy` 强度，但不要连续超过3天

### 2. 时间安排

- 每天固定时间段养号（如早上9-11点）
- 避免深夜养号（容易被检测）
- 间隔时间随机化（20-28小时）

### 3. 安全建议

- 不要所有设备同时开始
- 使用批量执行器的延迟功能
- 定期更换养号内容（搜索关键词）

## 🛠️ 高级配置

### 自定义坐标

如果你的云机分辨率不是720x1280，需要调整坐标：

```python
automation.update_coords({
    "tab_me": (650, 2200),
    # 其他坐标...
})
```

### 调整并发数

```python
executor = BatchExecutor(
    max_concurrent=10,  # 最大并发数
    min_delay=30,       # 最小延迟（秒）
    max_delay=90,       # 最大延迟（秒）
    max_retries=3       # 最大重试次数
)
```

### 自定义养号流程

```python
# 启动APP
await automation.start_app()

# 浏览10分钟
await automation.browse_feed(duration_minutes=10)

# 搜索并浏览
await automation.search_and_browse("美食", duration_minutes=5)

# 关闭APP
await automation.stop_app()
```

## 📝 日志说明

养号过程会输出详细日志：

```
[INFO] 开始每日养号任务，强度: normal
[INFO] 开始浏览首页，时长: 20分钟
[INFO] 浏览完成: 浏览45次, 点赞13次
[INFO] 每日养号完成: {'browse_count': 45, 'like_count': 13}
```

## 🔍 故障排查

### 问题1：连接失败

```
错误: HTTP请求失败
解决: 检查云机IP和端口是否正确
```

### 问题2：操作无响应

```
错误: 点击无效果
解决: 调整坐标配置，使用 get_coords_for_resolution()
```

### 问题3：APP未启动

```
错误: 启动APP失败
解决: 检查小红书是否已安装，包名是否正确
```

## 📞 技术支持

如有问题，请查看：
- 当前主流程：`xhs_nurture_flow.py`
- 批量服务：`backend/app/services/batch_nurture_service.py`
- 统一 CLI：`xhs_nurture_scheduler.py`
- 历史脚本：`batch_nurturing.py`、`run_xiaohongshu_nurturing.py`、`monitor_nurturing.py` 仅保留提示壳，不再执行独立养号逻辑

## 🎉 使用示例

### 示例1：单设备测试

```bash
python3 xhs_nurture_flow.py <cloud_ip> <adb_port> --keyword 中铁咏月台 --target-users 示例博主A
```

### 示例2：批量养号

```bash
python3 xhs_nurture_scheduler.py --config configs/xhs_nurture_scheduler_100.json
```

### 示例3：7天养号计划

```bash
# 交给系统调度每天调用一次统一入口
python3 xhs_nurture_scheduler.py --config configs/xhs_nurture_scheduler_100.json
```

## 📊 预期效果

- **第1-3天**：账号活跃度提升
- **第4-7天**：推荐流量增加
- **第7天后**：账号权重稳定

养号完成后，账号可以正常发布内容，获得更好的推荐。
