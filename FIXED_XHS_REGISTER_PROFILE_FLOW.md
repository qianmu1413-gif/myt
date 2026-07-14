# 小红书注册 + 资料 + 备份固定流程

更新时间：2026-05-16

## 以后统一使用这个入口

```bash
XHS_JSHOOK_COMMAND="/Users/qian/Downloads/魔云腾/jshook" \
XHS_CAPTCHA_SOLVER="openai" \
XHS_CAPTCHA_AI_PREFER="1" \
python3 xhs_batch_scheduler.py \
  --config configs/xhs_register_backup_standard.json \
  --total-jobs 1 \
  --slots <坑位> \
  --allow-reserved-slots
```

新设备 11-13 坑位使用：

```bash
XHS_JSHOOK_COMMAND="/Users/qian/Downloads/魔云腾/jshook" \
XHS_CAPTCHA_SOLVER="openai" \
XHS_CAPTCHA_AI_PREFER="1" \
python3 xhs_batch_scheduler.py \
  --config configs/xhs_register_backup_device3_slots11-13.json \
  --total-jobs 1 \
  --slots <11|12|13> \
  --allow-reserved-slots
```

## 固定流程

1. 固定坑位使用固定奔富订单，不互抢。
2. 默认随机 IP；只有明确指定省/市时才指定。
3. 注册前：单次切机型，不能切到相同机型；然后一键新机/清理小红书数据。
4. 注册：统一使用 `xiaohongshu_register_optimized.py`。
5. 验证码：
   - 进入短信验证码页后必须等待约 60 秒；
   - 看到“重新发送”后再点重新发送；
   - 如果明确出现“验证码发送失败”，不等待，直接换手机号。
6. 资料：统一使用 `xiaohongshu_update_profile.py`，随机昵称/头像默认开启。
7. 权限：通知权限点允许；图片权限点全部允许。
8. 头像分享弹窗：只关闭，不点“去发布”。
9. 编辑资料页空壳：快速返回/重进，连续空壳重启小红书恢复。
10. 收口：无论资料是否成功，注册成功账号都必须备份；资料失败的账号禁止发布。

## 成功标准

- 注册成功：采集到小红书号。
- 可用账号：资料成功 + 备份成功。
- 保底账号：注册成功 + 备份成功，但资料失败；不能发布，后续可补跑资料。
- 失败账号：注册未成功，或备份失败。

## 当前成功备份

- `/Users/qian/Downloads/魔云腾/tmp-backups/fixed_register_profile_backup_20260516_135104`

