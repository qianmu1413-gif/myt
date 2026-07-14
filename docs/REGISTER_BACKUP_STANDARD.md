# 注册 + 资料更新 + 备份 标准流程

这是当前已经固化的标准流程，后续批量注册、单次注册、注册后备份，都以这套流程为准。

## 固定流程顺序
1. 复用固定备份云机（`use_fresh_cloud=false`）
2. 只切一次机型（`single_switch_model_on_existing_device=true`）
3. 一键新机前切机型（`switch_model_before_one_click_on_existing_device=true`）
4. 一键新机（`one_click_new_device_before_register=true`）
5. 校正最终机型回到成功基线（`ensure_final_model_after_new_device=true`，当前为 `25019PNF3C_16_v24`）
6. 清理小红书数据
7. 固定当前坑位订单，并在该订单上换出新的代理 IP
8. 设置代理并等待设备/API 稳定
9. 执行注册
10. 随机昵称 / 随机头像
11. 注册后自动备份

## 当前标准配置
- `/Users/qian/Downloads/魔云腾/configs/xhs_register_backup_standard.json`

## 新设备接入
- 新宿主、新坑位、新 IP 订单绑定，按 `/Users/qian/Downloads/魔云腾/docs/NEW_DEVICE_ONBOARDING.md` 执行。
- 新设备使用独立配置文件，例如 `configs/xhs_register_backup_device4_slots14-16.json`。
- 每个坑位固定一个独立 `order_id`，不要复用其它坑位订单。
- 修改配置后先跑 `python3 tools/validate_register_slots.py`。

## 默认开启
- 动态切机型（按配置的 Android 16 多品牌候选池只切一次）
- 一键新机
- 固定坑位订单换新 IP
- 过滤阿里云代理候选
- 代理校验以云机 runtime `/proxy` 为准，inventory 仅作展示参考
- 随机昵称
- 随机头像
- 注册后自动备份
- 接码国家从后台注册页 / 后端标准配置读取并传入固定流程，不在注册脚本里写死

## 默认关闭
- 养号
- 发笔记

## 核心验收
- `registration.success = true`
- `post_register_profile.success = true`
- `post_register_backup.success = true`

## 说明
当前切机型规则已固化为：
- 动态候选只用于一键新机前刷新设备身份
- 一键新机后必须按配置校正回最终成功机型，当前为 `25019PNF3C_16_v24`
- 切换前后机型不能相同
- 不默认偏向 `SM-` 三星机型；当前候选顺序以 `25019PNF3C_16` 等非三星机型优先，`SM-F7660_16` 只作为候选之一

当前代理规则已固化为：
- 奔富线路先换新 IP，再测速
- 命中阿里云特征（如 `阿里杭州大带宽` / `aliyun`）直接过滤
- 小红书专项异常（验证码空白、登录后账号采集失败等）会把当前 IP 打入冷却，后续跳过

当前注册默认不指定地区；如需指定省份/城市，仅在任务中显式传入。

当前接码国家规则已固化为：
- 默认接码平台 / 国家从 `configs/xhs_register_backup_standard.json` 的 `pipeline.sms_provider`、`pipeline.sms_country` 读取
- 后台注册页可选择接码国家，提交后通过 `sms_country` 传入 `xhs_batch_scheduler.py -> xhs_registration_pipeline.py -> xiaohongshu_register_optimized.py`
- 不允许为了切换国家写临时注册脚本，也不允许在注册脚本中写死国家
- 仅当用户明确要求备用国家时，才使用 `grizzly_sms_country_candidates` / `sms_country_candidates`
