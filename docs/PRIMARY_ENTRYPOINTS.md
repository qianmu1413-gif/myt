# 主入口与停用策略

## 唯一保留的主链路

以后统一只保留以下 6 个核心文件作为“注册 / 资料更新 / 备份”主链路：

1. `/Users/qian/Downloads/魔云腾/xhs_batch_scheduler.py`
2. `/Users/qian/Downloads/魔云腾/backend/app/services/xhs_registration_pipeline.py`
3. `/Users/qian/Downloads/魔云腾/xiaohongshu_register_optimized.py`
4. `/Users/qian/Downloads/魔云腾/xiaohongshu_update_profile.py`
5. `/Users/qian/Downloads/魔云腾/xhs_app_backup_restore.py`
6. `/Users/qian/Downloads/魔云腾/backend/app/services/xhs_app_backup_restore.py`

## 当前标准配置

- `/Users/qian/Downloads/魔云腾/configs/xhs_register_backup_standard.json`

### 固化规则

- 7 个坑位全部固定各自的奔富订单
- 每次注册前只在当前坑位自己的订单上换出新 IP
- 机型只切 1 次，且切换前后不能相同
- 只在配置的 Android 16 多品牌候选池里动态选机型，不默认偏向 `SM-` 三星机型
- 阿里云代理候选直接过滤
- 代理是否真实生效，以云机 runtime `/proxy` 为准
- 默认不指定地区；只有显式传入省份/城市时才做地区约束

## 为什么保留这套

- 已经反复跑通过注册成功
- 已经跑通过注册后自动备份成功
- 支持随机昵称 / 随机头像
- 支持切机型 + 一键新机 + 清小红书数据
- 是当前最完整、成功率最高的一条主链路

## 统一停用的入口

以下入口以后不再作为主入口使用，统一放入停用目录，仅作历史参考：

- `run_xhs_registration_pipeline.py`
- `run_fast_batch_register_direct.py`
- `launch_fast_batch_register.py`
- `xhs_post_register_publish_flow.py`
- `create_standard_backup.py`
- `import_cloud_from_backup.py`
- `import_001_backup.py`
- `import_from_backup.py`
- `batch_import_from_backup.py`
- `prepare_ctf_slots_from_backup.py`
- `prepare_fast_register_pool.py`

## 配置策略

除标准配置外，其它临时测试配置、快照配置、实验配置都统一迁移到 `deprecated/configs/`，不再作为主入口。

## 发笔记唯一保留主入口

以后单独发笔记只保留一个入口：

- `/Users/qian/Downloads/魔云腾/xiaohongshu_post_note.py`

以后“注册成功后自动发笔记”只保留一个入口：

- `/Users/qian/Downloads/魔云腾/run_xhs_register_publish_fixed.py`

### 当前固化规则（发笔记）

- 先进入发笔记页并选图
- 先填标题、再填正文
- 话题固定为：先回车换新行，再先输入 `#`，再输入剩余整串话题
- 发布后必须继续执行：进个人页 → 打开刚发笔记 → 点赞 → 收藏 → 打开菜单 → 复制链接
- 默认保留网络差时的容错，但尽量压缩固定等待

### 发笔记固定内部链路

- `xhs_batch_scheduler.py`
- `backend/app/services/xhs_registration_pipeline.py`
- `backend/app/services/xhs_note_publish_runner.py`
- `save_rednote_draft_slot7.py`

说明：

- `save_rednote_draft_slot7.py` 和 `xhs_note_publish_runner.py` 是固定内部实现，继续保留，但不再单独作为人工主入口。

### 已停用的旧发笔记入口

- `launch_rednote_publish.py`
- `run_xhs_e2e_register_publish.py`
