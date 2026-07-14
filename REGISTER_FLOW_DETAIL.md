# 小红书注册流程明细

当前仓库已经把注册流程拆成了可跟踪的步骤，前后端会统一展示下面这条链路：

1. 连接云机设备
2. 初始化接码平台
3. 购买接码手机号
4. 启动小红书并处理弹窗
5. 进入手机号登录
6. 切换国家与区号
7. 输入手机号
8. 发送验证码请求
9. 等待短信验证码
10. 输入验证码并提交
11. 采集账号资料
12. 注册完成

## 现在代码里可以做什么

- 前端批量注册页可直接配置：注册脚本、接码国家、接码平台、验证码方案、jshook 命令/接口、并发数、重试次数。
- 后端批量注册接口会真正调用注册脚本，而不是停在占位逻辑。
- 每台设备的注册过程会把步骤写入 `task_progress_logs`，可按设备查看完整时间线。
- `run_xhs_registration_pipeline.py` 现在至少支持现有设备模式，不再因为缺失服务文件直接报错。
- `xiaohongshu_register_optimized.py` 所需的接码适配、jshook 适配、可观测性模块已补齐。

## 关键接口

- `POST /api/v1/batch/register`
- `GET /api/v1/batch/register/flow`
- `GET /api/v1/batch/register/{batch_id}`
- `GET /api/v1/batch/register/{batch_id}/details`
- `GET /api/v1/batch/register/{batch_id}/details/{device_id}/steps`

## 前端位置

- `/Users/qian/Downloads/魔云腾/frontend/src/views/BatchRegister.vue`

## 后端位置

- `/Users/qian/Downloads/魔云腾/backend/app/api/v1/batch.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/batch_register_service.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/xhs_registration_runner.py`
- `/Users/qian/Downloads/魔云腾/backend/app/services/xhs_registration_observability.py`
