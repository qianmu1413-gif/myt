# 小红书固定正式注册流程

后续**注册 / 资料 / 备份**默认统一走下面这条固定主线，不再混用历史实验配置：

- 配置文件：`configs/xhs_register_backup_standard.json`

## 固定原则

1. 只用 7 台专用云机：
   - `xhs-regbackup-slot1`
   - `xhs-regbackup-slot2`
   - `xhs-regbackup-slot3`
   - `xhs-regbackup-slot4`
   - `xhs-regbackup-slot5`
   - `xhs-regbackup-slot6`
   - `xhs-regbackup-slot7`

2. 只用代理：
   - `benfuip`

3. 固定设备刷新方式：
   - 单次切换 1 次三星机型
   - 不指定单一最终机型
   - 切换前后机型不能相同
   - 只在同分辨率三星直板机型池中动态选择
   - 当前候选池：
     - `SM-S711B_v19`
     - `SM-S9010_v19`
     - `SM-S9210_v9`
     - `SM-S721B_v9`
     - `SM-S711B_v10`
     - `SM-A556E_v9`
     - `SM-S9010_v9`
     - `SM-G990E_v9`
     - `SM-A155M_v18`

4. 固定接码：
   - `grizzly_sms`
   - `portugal`

5. 固定收口：
   - 注册成功后更新资料
   - 注册成功后立即备份
   - 备份目录：`小红书专属备份汇总/local_packed_backups`

6. 固定代理规则：
   - 只认云机 runtime `/proxy` 作为真实生效代理
   - 主机 inventory `/android` 中的 `s5IP` 只作展示参考
   - 阿里云代理候选直接过滤
   - 命中小红书专项坏线信号（如验证码页空白、登录后账号采集失败）后，当前 IP 直接进入冷却

## 禁止继续使用的旧配置

以下配置默认视为历史/实验配置，不再作为正式注册入口：

- `configs/xhs_batch_scheduler_direct_live_7slots.json`
- `configs/xhs_fullflow_slot1_one.json`
- `configs/xhs_fullflow_slot2_one.json`
- `configs/xhs_full_register_publish_slot1_one.json`
- `configs/xhs_full_register_publish_slot2_one.json`
- 所有 `proxy_provider = canghaiip` 的旧批量注册配置

## 备注

- `xiaohongshu_update_profile.py` 的默认 slot 配置也应与本固定主线保持一致。
- 如需单坑位验证，用：
  - `python3 xhs_batch_scheduler.py --config configs/xhs_register_backup_standard.json --total-jobs 1 --slots 1`

## 注册后自动发笔记

注册 + 资料 + 备份 + 发笔记，统一走：

- `/Users/qian/Downloads/魔云腾/run_xhs_register_publish_fixed.py`

内部固定链路：

- `xhs_batch_scheduler.py`
- `backend/app/services/xhs_registration_pipeline.py`
- `backend/app/services/xhs_note_publish_runner.py`
- `save_rednote_draft_slot7.py`

说明：

- 标准配置 `/Users/qian/Downloads/魔云腾/configs/xhs_register_backup_standard.json` 默认不自动发布。
- 需要发笔记时，通过 `run_xhs_register_publish_fixed.py` 临时把 `post_register_publish` 注入到本次运行配置里。
- 这样不影响日常“只注册/只备份”的固定主流程，也能保证“注册后发布”仍然走同一套成功链路。
