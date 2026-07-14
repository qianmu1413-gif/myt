# 新设备接入与坑位 / IP 订单配置 SOP

本文用于新增宿主、新云机、新坑位时执行。默认主流程仍是：

- `xhs_batch_scheduler.py`
- `configs/xhs_register_backup_standard.json`
- 额外设备配置：`configs/xhs_register_backup_deviceN_slotsX-Y.json`

## 1. 先备份

新增或调整坑位前先备份：

```bash
cd "/Users/qian/Downloads/魔云腾"
mkdir -p backups/onboarding_$(date +%Y%m%d_%H%M%S)
tar -czf backups/onboarding_$(date +%Y%m%d_%H%M%S)/register_slot_configs.tar.gz configs docs Makefile xhs_batch_scheduler.py backend/app/services/register_slot_binding_service.py backend/app/services/xhs_slot_proxy_binding_service.py
```

本次已创建备份：

- `backups/onboarding_20260521_105216/slot_device_onboarding_backup_20260521_105216.tar.gz`

## 2. 坑位编号规则

坑位号全局唯一，不按单台宿主从 1 重新编号。

当前已占用：

- 主设备 `192.168.2.125`: slots `1-7`
- device2 `192.168.2.156`: slots `8-10`
- device3 `192.168.2.106`: slots `11-13`

新增设备继续往后排，例如：

- device4: slots `14-16`
- device5: slots `17-19`

同一宿主内的本地坑位用端口推导：

| local_index | adb_port | api_port |
| --- | ---: | ---: |
| 1 | 30000 | 30001 |
| 2 | 30100 | 30101 |
| 3 | 30200 | 30201 |
| 4 | 30300 | 30301 |
| 5 | 30400 | 30401 |
| 6 | 30500 | 30501 |
| 7 | 30600 | 30601 |

如果新设备只启用本地第 1、2、4 个云机，可以像 device2 一样配置 slots `8,9,10` 对应 local `1,2,4`，但端口必须跟本地坑位一致。

## 3. IP 订单分配规则

一个坑位固定一个奔富订单 `order_id`。

必须满足：

- 不同坑位不能复用同一个 `order_id`
- 新设备不要抢主设备 slots `1-7` 的订单
- 同一个订单只服务一个坑位，注册前只在当前坑位自己的订单上换新 IP
- 订单写进 `slot_bindings[].order_id`

调度器会把 `order_id` 转成注册流程里的 `benfuip_ipids`，并在本坑位订单上换 IP。

## 4. 新设备配置文件

新增设备不要改 `xhs_register_backup_standard.json`，新建独立配置：

```text
configs/xhs_register_backup_device4_slots14-16.json
```

模板：

```json
{
  "extends": "./xhs_register_backup_standard.json",
  "name": "xhs-register-backup-device4-slots14-16",
  "total_jobs": 3,
  "pipeline": {
    "host_api_url": "http://新宿主IP:8000",
    "allow_online_model_fallback": true,
    "online_model_fallback_mode": "always",
    "online_model_android_version": "14",
    "allow_online_model_alternate": true
  },
  "slot_bindings": [
    {
      "slot": 14,
      "order_id": 这里填独立订单ID,
      "name": "device4-slot-14-live",
      "device_name": "xhs-reg-device4-slot1",
      "device_ip": "新宿主IP",
      "local_index": 1,
      "api_port": 30001,
      "adb_port": 30000,
      "api_version": "v3",
      "ensure_running": true,
      "host_api_url": "http://新宿主IP:8000"
    }
  ]
}
```

每增加一个坑位，复制一段 `slot_bindings`，改：

- `slot`
- `order_id`
- `name`
- `device_name`
- `device_ip`
- `local_index`
- `api_port`
- `adb_port`
- `host_api_url`

## 5. 本地校验

改完配置先跑：

```bash
python3 tools/validate_register_slots.py
```

这个校验会检查：

- 坑位号是否重复
- `order_id` 是否重复
- 同一宿主 + 云机名是否重复
- `slot/order_id/api_port/adb_port` 是否为有效数字
- 非主设备坑位是否配置 `host_api_url`
- `local_index` 和端口是否匹配

也可以只校验某个新配置：

```bash
python3 tools/validate_register_slots.py configs/xhs_register_backup_device4_slots14-16.json
```

## 6. 接入验收顺序

先只做初始化，不真实注册：

```bash
python3 xhs_batch_scheduler.py --config configs/xhs_register_backup_device4_slots14-16.json --init-only --total-jobs 1 --slots 14
```

通过后再单坑位真实跑：

```bash
python3 xhs_batch_scheduler.py --config configs/xhs_register_backup_device4_slots14-16.json --total-jobs 1 --slots 14
```

稳定后再逐步扩大：

```bash
python3 xhs_batch_scheduler.py --config configs/xhs_register_backup_device4_slots14-16.json --total-jobs 2 --slots 14,15
python3 xhs_batch_scheduler.py --config configs/xhs_register_backup_device4_slots14-16.json --total-jobs 3 --slots 14,15,16
```

## 7. 常见错误

- 端口错位：slot 14 不等于本地第 14 个云机；端口看 `local_index`。
- 订单复用：同一个 `order_id` 不要绑定多个坑位。
- 漏写 `host_api_url`：新宿主必须写，否则 UI/runtime 同步会回落到默认宿主。
- 云机名不一致：`device_name` 必须和宿主 `/android` 返回的 name 一致。
- 保留坑位：slots `3` 和 `7` 默认受保护，真实使用时需显式 `--allow-reserved-slots`。
