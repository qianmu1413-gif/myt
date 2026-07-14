# 小红书养号架构说明

## 当前结论

当前仓库应维护的养号生产链路只有一条：

`Web / AccountOps / CLI -> BatchNurtureService -> xhs_nurture_runner.py -> xhs_nurture_flow.py`

这意味着：

- Web 批量养号入口：`backend/app/api/v1/nurturing.py`
- AccountOps 养号入口：`backend/app/api/v1/account_ops.py`
- CLI 统一入口：`xhs_nurture_scheduler.py`
- 批量调度与预检：`backend/app/services/batch_nurture_service.py`
- 单号 runner 封装：`backend/app/services/xhs_nurture_runner.py`
- 单号主流程：`xhs_nurture_flow.py`
- 注册后联动养号：`backend/app/services/xhs_registration_pipeline.py`

## 为什么之前会显得很多

表面上“养号流程很多”，本质上是两类东西混在一起了：

1. 真实仍在使用的生产入口
2. 历史脚本、测试脚本、旧文档、旧实验代码

其中多个入口最终其实都会汇到同一个 runner 和同一个主流程，并不是多套独立能力并行维护。

## 当前推荐入口

### 1. Web

- 接口：`/api/v1/nurturing`
- 适合：批量选择账号、直接在页面发起养号任务

### 2. AccountOps

- 接口：`/api/v1/account-ops/nurture-batches`
- 适合：从账号池里按账号维度批量发起养号

### 3. CLI

```bash
python3 xhs_nurture_scheduler.py --config configs/xhs_nurture_scheduler_100.json
```

- 适合：自动化调度、外部 cron、灰度验证

### 4. 单号主流程

```bash
python3 xhs_nurture_flow.py <cloud_ip> <adb_port> --keyword 中铁咏月台 --target-users 示例博主A
```

- 适合：单账号问题排查、主流程行为验证

## 配置口径

当前应统一使用：

- `account_ids`
- `search_tasks`

推荐结构：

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

## 已标记为遗留的脚本

以下文件仅保留提示壳或兼容导出，不再执行独立养号逻辑：

- `backend/app/services/xiaohongshu_nurturing.py`
- `xiaohongshu_nurturing_production.py`
- `batch_nurturing.py`
- `run_xiaohongshu_nurturing.py`
- `monitor_nurturing.py`

处理原则：

- 只做兼容提示或旧类名导出
- 不再新增业务能力
- 运行时给出明显提示
- 后续观察无外部依赖后，再决定是否迁移到 `legacy/` 或移除

## 当前收口策略

### 第一阶段

- 统一文档
- 统一入口说明
- 历史脚本增加遗留提示

### 第二阶段

- 观察是否还有外部调度或人工习惯依赖旧脚本
- 把新增需求全部落在统一主链路

### 第三阶段

- 确认无依赖后，将历史脚本移到 `legacy/` 或删除

## 维护建议

- 新需求只改 `BatchNurtureService`、`xhs_nurture_runner.py`、`xhs_nurture_flow.py`
- 注册后联动要和主流程保持同一套养号参数语义
- 文档只保留统一入口，不再新增“第二套推荐脚本”
