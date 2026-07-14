# 小红书注册可复用流程

## 固定基线

- 母机默认：`1774433113389_2_guoxhsxin1`
- 复制后机型默认：`SM-A155M`
  - 系统会自动解析到本地主机实际可用的最新变体，例如 `SM-A155M_v9`
- 注册脚本默认：`optimized`

## 可复用主流程

1. 选择母机
2. 复制 fresh cloud 到目标坑位
3. 按需切换本地机型（如 `SM-A155M`）
4. 启动新云机并等待 API / ADB 就绪
5. 校准分辨率
6. 初始化小红书环境
7. 申请代理并校验：
   - 记录公网 IP
   - 记录归属地（国家 / 地区 / 城市）
   - 记录剩余秒数 / 分钟
   - 剩余时长低于阈值时直接换 IP（默认至少 `2700` 秒）
   - 支持按国家 / 地区 / 城市筛选代理
8. 购买接码号码
9. 输入手机号并发送验证码
10. 处理安全验证（`jshook` 或 `manual`）
11. 等短信码并提交
12. 注册成功后采集统计结果

## 推荐分层结构

为了后续批量复用，当前建议把职责固定成下面 4 层：

1. **批量入口层**
   - `/Users/qian/Downloads/魔云腾/frontend/src/views/BatchRegister.vue`
   - `/Users/qian/Downloads/魔云腾/backend/app/api/v1/batch.py`
   - 负责收集参数、创建批次、展示进度
2. **流水线编排层**
   - `/Users/qian/Downloads/魔云腾/run_xhs_registration_pipeline.py`
   - `/Users/qian/Downloads/魔云腾/backend/app/services/xhs_registration_pipeline.py`
   - 负责 fresh cloud / 代理 / 接码 / 注册脚本编排
3. **设备执行层**
   - `/Users/qian/Downloads/魔云腾/xiaohongshu_register_optimized.py`
   - 负责单台设备上的 UI 操作与结果回传
4. **验证码策略层**
   - `/Users/qian/Downloads/魔云腾/backend/app/services/xhs_captcha_workflow.py`
   - `/Users/qian/Downloads/魔云腾/backend/app/services/xhs_jshook_captcha.py`
   - 统一处理 `jshook` / `manual` / `hybrid`

这样批量时只需要换“批次配置”和“设备集合”，而不会把验证码逻辑散落在多个脚本里。

## 当前已支持的可配置项

- 接码平台：`grizzly_sms` / `fivesim`
- 接码国家：如 `morocco` / `england` / `australia` / `portugal`
- 验证码策略：
  - `jshook`：纯自动
  - `manual`：纯人工
  - `hybrid`：先走 jshook，失败后转人工
- 代理筛选：
  - `proxy_target_country`
  - `proxy_target_region`
  - `proxy_target_city`
  - `min_proxy_remaining_seconds`
- 复制后机型：
  - `local_model`

## 成功后自动统计字段

结果会写入：

- `/Users/qian/Downloads/魔云腾/reports/xiaohongshu_accounts.csv`
- `/Users/qian/Downloads/魔云腾/reports/xiaohongshu_accounts.jsonl`
- `/Users/qian/Downloads/魔云腾/reports/xiaohongshu_accounts_summary.json`

核心字段包括：

- 昵称 `nickname`
- 小红书号 `xhs_user_id`
- 注册手机号 `registration_phone`
- 接码平台 `sms_provider`
- 接码订单号 `sms_order_id`
- 接码国家 `country`
- 代理公网 IP `proxy_public_ip`
- 代理地区 `proxy_country / proxy_region / proxy_city`
- 代理剩余时间 `proxy_remaining_seconds / proxy_remaining_minutes`
- 代理到期时间 `proxy_expires_at`
- 代理切换次数 `proxy_switch_count`

## CLI 示例

### 1）复制母机 + 指定机型 + 英国 5sim + 指定代理地区 + hybrid 验证码

```bash
python3 /Users/qian/Downloads/魔云腾/run_xhs_registration_pipeline.py \
  --fresh-cloud \
  --template-cloud-name 1774433113389_2_guoxhsxin1 \
  --target-index 4 \
  --local-model SM-A155M \
  --registration-script optimized \
  --sms-provider fivesim \
  --sms-country england \
  --captcha-solver hybrid \
  --jshook-command "python3 /Users/qian/Downloads/魔云腾/xhs_captcha_jshook.py" \
  --captcha-manual-timeout-seconds 300 \
  --proxy-target-country 英国 \
  --proxy-target-region 英格兰 \
  --min-proxy-remaining-seconds 2700 \
  --interactive
```

### 2）复制母机 + 摩洛哥 GrizzlySMS + 指定城市代理

```bash
python3 /Users/qian/Downloads/魔云腾/run_xhs_registration_pipeline.py \
  --fresh-cloud \
  --template-cloud-name 1774433113389_2_guoxhsxin1 \
  --target-index 4 \
  --local-model SM-A155M \
  --registration-script optimized \
  --sms-provider grizzly_sms \
  --sms-country morocco \
  --proxy-target-country 摩洛哥 \
  --proxy-target-city Casablanca \
  --interactive
```

### 3）非交互批量时的人工作业恢复

当 `manual` / `hybrid` 在非交互模式下触发安全验证时，注册脚本会输出：

- 截图路径
- hierarchy XML 路径
- `manual signal` JSON 路径

人工处理完成后，可执行：

```bash
python3 /Users/qian/Downloads/魔云腾/resolve_xhs_captcha_signal.py \
  /path/to/manual_signal.json \
  --status done
```

如果确认本次验证码无法通过，则写失败状态：

```bash
python3 /Users/qian/Downloads/魔云腾/resolve_xhs_captcha_signal.py \
  /path/to/manual_signal.json \
  --status failed \
  --note "captcha rejected"
```

## 批量页对应参数

前端页面：

- `/Users/qian/Downloads/魔云腾/frontend/src/views/BatchRegister.vue`

新增可直接配置：

- 复制后机型
- 接码平台
- 接码国家
- 代理国家
- 代理地区
- 代理城市

## 说明

- 如果指定了代理地区，系统会在当前允许的切换次数内持续换 IP，直到命中地区并通过测速。
- 如果代理剩余时间低于 `min_proxy_remaining_seconds`，即使测速通过也会继续换下一条。
- 如果快代理返回带剩余时长，系统会自动解析并写入统计报表。
- 推荐批量时统一使用 `optimized` 脚本；验证码策略也优先走 `hybrid`，这样既能复用 jshook，又能保留人工兜底。
- 当日志里出现 `[captcha-manual]` 时，说明该设备已进入人工验证码阶段，批量任务进度也会同步显示这条提示。
