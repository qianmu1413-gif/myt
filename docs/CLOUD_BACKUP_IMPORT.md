# 整机好备份导入说明

当你已经有一份“好的整机备份”时，后续新云机导入应走这条链路：

- 使用 `/Users/qian/Downloads/魔云腾/import_cloud_from_backup.py`
- **不要**再用空镜像 + APK 安装 + app-only 恢复去新建云机
- **V3 默认走主机 API `POST /android/import` 上传整包导入**
- 只有显式开启旧版 V2 Super SDK 兼容模式时，才会尝试“服务器本地备份导入”
- 如果是 **公网 host API + 超大整机包（如 2GB+）**，脚本会默认拦截，避免低速公网上传长时间卡死
- 默认只建议导入到 **1~7 号业务坑位**；8+ 高位坑位实测容易出现端口未真正开放
- 默认会拒绝：
  - 复用已有目标云机
  - 覆盖仍有 running 云机的坑位

## 0. 直接用默认“注册整机备份”导入

如果你不传备份来源，脚本会默认使用当前注册链路的固定整机备份：

- `/Users/qian/Downloads/魔云腾/tmp-backups/xhsBEIFEN1.5-2026040716-Cb09a3.tar.gz`

```bash
cd /Users/qian/Downloads/魔云腾
python3 import_cloud_from_backup.py \
  --target-cloud-name 新云机名字 \
  --target-index 目标坑位
```

如你明确要强行走公网慢传，可额外加：

```bash
--allow-slow-public-upload
```

## 1. 直接从本地整机备份导入

```bash
cd /Users/qian/Downloads/魔云腾
python3 import_cloud_from_backup.py \
  --backup-file /绝对路径/你的整机备份.tar.gz \
  --target-cloud-name 新云机名字 \
  --target-index 目标坑位
```

## 2. 从已登记的备份任务导入

```bash
cd /Users/qian/Downloads/魔云腾
python3 import_cloud_from_backup.py \
  --source-job-id 备份任务ID \
  --artifact-name 备份文件名.tar.gz \
  --target-cloud-name 新云机名字 \
  --target-index 目标坑位
```

## 默认校验

脚本会默认执行：

1. 检查目标云机名不存在
2. 检查目标坑位没有 running 云机
3. V3 默认直接走主机 API 上传整机备份导入
4. 若显式开启旧版兼容模式，才会先尝试命中服务器本地备份池
5. 启动导入后的云机
6. 优先等待 ADB/设备 API 真正就绪
7. 抽取小红书只读快照做验收；若是模板母包且设备 API 仍未就绪，则回退到 ADB 校验

## 防误用保护

`/Users/qian/Downloads/魔云腾/xhs_app_backup_restore.py migrate`
现在默认**不再允许**目标不存在时直接按镜像创建空白新云机。

如果误用，会直接报错并提示改用：

- `/Users/qian/Downloads/魔云腾/import_cloud_from_backup.py`

只有显式传：

- `--allow-create-from-image`

才会恢复旧的空镜像新建路径。
