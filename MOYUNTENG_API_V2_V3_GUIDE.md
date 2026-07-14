# 魔云腾API v2/v3 适配指南

本项目支持按设备配置区分魔云腾 API v2（旧版）和 v3（新版），并根据设备记录自动选择对应客户端。

## 架构说明

### 核心文件

- `backend/app/services/moyunteng_base.py` - API客户端基类，定义统一接口
- `backend/app/services/moyunteng_v2_client.py` - v2版本客户端实现
- `backend/app/services/moyunteng_v3_client.py` - v3版本客户端实现
- `backend/app/services/moyunteng_factory.py` - 工厂类，根据版本创建对应客户端
- `backend/app/services/moyunteng_api.py` - 旧版API客户端（保留兼容）

### 版本差异

#### v2 (MYTOS开发-旧)
- 基础URL: `http://{ip}:{port}`
- 接口格式: `/modifydev?cmd={command_id}&{parameters}`
- 主要使用GET请求
- 返回格式: `{"code": 200, "msg": "ok", "data": {}}`

#### v3 (MYTOS-V3开发文档-新)
- Android 设备控制基础URL: `http://{ip}:{api_port}`
- 主机侧云机管理基础URL: `http://{host_ip}:8000`
- Android 控制接口仍以 `/clipboard`、`/proxy`、`/background`、`/snapshot`、`/modifydev?cmd=...` 为主
- 云机发现、创建、复制、开关机、切机型应优先使用官方主机接口，而不是旧版 `:83` 超级 SDK
- 端口配置以当前实例 `portBindings` 为准，不再只依赖旧脚本固定公式
- 返回格式通常为 `{"code": 200, "msg": "...", "data": {...}}`
- 状态码: `200=成功`, `201=通用错误`, `202=操作失败`

### v3 主机侧官方接口

这部分对应官方 `MYTOS-V3` 主机文档和主机 `http://主机IP:8000/api.json`。

- `GET /android`：列出安卓云机
- `POST /android`：创建安卓云机
- `GET /android/copy`：复制安卓云机
- `POST /android/start`：启动云机
- `POST /android/stop`：关闭云机
- `POST /android/restart`：重启云机
- `POST /android/rename`：重命名云机
- `POST /android/switchModel`：切换机型
- `GET /phoneModel`：获取当前主机本地机型列表

### v3 创建与复制规则

- `v3` 新建云机时，官方 `POST /android` 请求体要求至少包含 `name`、`imageUrl`、`dns`
- 创建时如果要指定本地机型，字段名是 `LocalModel`
- 创建时如果要锁定分辨率，需要显式传 `doboxWidth`、`doboxHeight`、`doboxDpi`
- 复制接口 `GET /android/copy` 不能直接传最终机型
- 如果复制后需要切换机型，官方流程是：
  1. 调用 `GET /android/copy`
  2. 等新实例出现在 `GET /android`
  3. 再调用 `POST /android/switchModel`
  4. 最后按需 `POST /android/start`
- `POST /android/switchModel` 的字段名是 `localModel`
- `POST /android/switchModel` 不包含分辨率字段，因此“复制后换机型”不会顺手帮你锁定分辨率
- 本地可用三星新机型应从 `GET /phoneModel` 结果里选，不要写死在脚本里

### 当前基础母机

当前项目约定的 `v3` 基础母机如下，后续复制默认都应从这台云机发起：

- 实例名称：`test_copy_1`
- 坑位：`4`
- 主机IP：`192.168.2.125`
- 设备版本：`v3`
- 安卓设备管理API：`192.168.2.125:30301`
- RPA自动化API：`192.168.2.125:30302`
- AndroidADB：`192.168.2.125:30300`
- Docker管理接口：`http://192.168.2.125:8000/docker`

说明：
- 这台云机是“基础母机”，不是普通业务实例。
- 所有新的复制脚本默认应从 `test_copy_1` 开始复制。
- 新云机创建设备信息要优先选择三星，并尽量使用当前主机上较新的本地机型。
- 当前主机实测推荐的较新三星本地机型是 `SM-S9260_v9`；若后续 `GET /phoneModel` 返回更高版本，应以实时结果为准。
- 当前项目固定分辨率基线已经定为 `1080x2340 / 480dpi / 24fps`。
- 后续如果要保证新云机和母机分辨率一致，应在创建时显式传 `doboxWidth/doboxHeight/doboxDpi`，复制时必须从这台基础母机继承同一套分辨率。
- 复制前应优先校验 `test_copy_1` 当前运行时分辨率是否仍为 `1080x2340 / 480dpi`，否则先修正母机，再继续复制。

## 坑位规则

这部分是后续创建、复制、导入、启动云机时必须遵守的统一规则。

### 官方来源

- `v3` 主机侧云机列表以官方主机 API 为准：`GET http://主机IP:8000/android`
- `v2` 若仍有主机侧老接口兼容，才保留旧版 `:83` 超级 SDK 作为遗留兼容；`v3` 不再以它为主
- 关键字段：
  - `indexNum`: 坑位号
  - `status`: 云机状态，常见值如 `running`、`exited`
  - `androidType`: 云机版本，常见值如 `V2`、`V3`
  - `portBindings`: 当前实例对应的端口映射

### 运行规则

- 同一个坑位可以保留多台历史云机资源。
- 同一个坑位不允许多台云机同时在线。
- 判断一个坑位能不能继续创建、复制、导入新云机，不是看这个坑位有没有旧资源，而是看这个坑位当前有没有 `running` 的云机。
- 旧云机只允许关机保留，不允许为了腾坑位直接删除资源。
- 如果要在某个坑位创建或复制新的云机，先确认该坑位当前没有在线云机；若有在线云机，先执行关机。

### 实操判断标准

- `indexNum=4` 下即使已经存在多台 `exited` 的旧云机，只要没有 `running` 云机，业务上仍视为“可复用坑位”。
- 同一坑位的 `v2` 和 `v3` 历史实例可以同时存在于列表中，但不能同时运行。
- 对外展示“坑位是否可用”时，应按“是否存在 `running` 实例”判断，不应按“是否存在任意实例”判断。

### 操作约束

- 创建、复制、导入前：先查 `GET /android`。
- 目标坑位若已有 `running` 云机：只能先 `stop`，不能 `delete`。
- 目标坑位若只有 `exited/offline` 云机：允许继续复用该坑位创建新云机。
- 端口以当前活动实例的 `portBindings` 为准，不要只按旧脚本里的固定公式死算。
- 如果要“复制后换成较新的三星机型”，应先复制，再用 `POST /android/switchModel` 切换。
- 当前项目约定的固定分辨率环境变量如下：
  - `MYT_V3_TEMPLATE_CLOUD_NAME=test_copy_1`
  - `MYT_V3_DOBOX_FPS=24`
  - `MYT_V3_DOBOX_WIDTH=1080`
  - `MYT_V3_DOBOX_HEIGHT=2340`
  - `MYT_V3_DOBOX_DPI=480`

## 使用方法

### 1. 配置API版本

在 `backend/app/config.py` 或环境变量中设置：

```python
MOYUNTENG_API_VERSION = "v2"  # 或 "v3"
```

### 2. 在数据库中设置设备版本

设备模型新增 `api_version` 字段：

```python
device = Device(
    device_id="device001",
    device_name="测试设备",
    ip_address="192.168.1.100",
    port=9082,
    api_version="v3",
    v3_bridged_mode=True
)
```

### 3. 使用工厂类创建客户端

#### 方式1: 通过工厂类自动选择版本

```python
from app.services.moyunteng_factory import MoyuntengClientFactory
from app.services.moyunteng_base import MoyuntengVersion

# 创建v2客户端
client = MoyuntengClientFactory.create_client(
    ip="192.168.1.100",
    port=5555,
    version=MoyuntengVersion.V2
)

# 创建v3客户端
client = MoyuntengClientFactory.create_client(
    ip="192.168.1.100",
    port=9082,
    version=MoyuntengVersion.V3,
    bridged_mode=True
)
```

#### 方式2: 直接创建特定版本客户端

```python
from app.services.moyunteng_v2_client import MoyuntengV2Client
from app.services.moyunteng_v3_client import MoyuntengV3Client

# v2客户端
v2_client = MoyuntengV2Client(ip="192.168.1.100", port=5555)

# v3客户端
v3_client = MoyuntengV3Client(
    ip="192.168.1.100",
    port=9082,
    bridged_mode=True
)
```

#### 方式3: 通过设备管理器（推荐）

```python
from app.services.device_manager import DeviceManager

# 自动根据设备的api_version字段选择对应客户端
device = await DeviceManager.get_device(db, device_id)
client = DeviceManager.get_api_client(device)

# 使用客户端
result = client.get_clipboard()
client.close()
```

### 4. 在小红书服务中使用

所有小红书相关服务已更新支持版本参数：

```python
from app.services.xiaohongshu_simple import XiaohongshuSimpleAutomation
from app.services.xiaohongshu_nurturing import XiaohongshuNurturing
from app.services.xiaohongshu_cloud import XiaohongshuCloudAutomation
from app.services.xiaohongshu_hybrid import XiaohongshuHybridAutomation

# 使用v2
xhs = XiaohongshuSimpleAutomation(
    device_ip="192.168.1.100",
    device_port=5555,
    api_version="v2"
)

# 使用v3
xhs = XiaohongshuSimpleAutomation(
    device_ip="192.168.1.100",
    device_port=9082,
    api_version="v3"
)
```

## 统一接口

所有客户端都实现了基类中定义的统一接口，主要包括：

### 设备信息管理
- `backup_device_info()` - 备份设备信息
- `restore_device_info(device_data)` - 还原设备信息
- `update_device_info(device_data)` - 更新设备信息
- `random_device_info()` - 随机设备信息
- `update_fingerprint(fingerprint_data)` - 更新指纹信息

### 应用管理
- `set_app_root_permission(package, root)` - 设置应用Root权限
- `hide_apps(packages)` - 隐藏应用
- `keep_app_alive(cmd, package)` - 后台保活

### 文件管理
- `list_files(path)` - 获取文件列表
- `download_file(file_path)` - 下载文件

### 代理设置
- `query_proxy_status()` - 查询代理状态
- `set_proxy(ip, port, username, password, proxy_type)` - 设置代理
- `stop_proxy()` - 停止代理

### 剪贴板
- `get_clipboard()` - 获取剪贴板内容
- `set_clipboard(content)` - 设置剪贴板内容

### 短信和联系人
- `send_sms(address, body, scaddress)` - 接收短信
- `add_contacts(contacts)` - 添加联系人

### 位置
- `set_location(latitude, longitude)` - 设置经纬度

### ADB命令
- `execute_adb_command(cmdline)` - 执行ADB命令

## v3特有功能

v3客户端提供了一些额外的功能：

```python
# 获取设备信息
device_info = client.get_device_info()

# 获取当前位置
location = client.get_location()

# 获取联系人列表
contacts = client.get_contacts()

# 获取短信列表
sms_list = client.get_sms_list()

# 获取应用列表
apps = client.get_app_list()

# 设备控制
client.reboot_device()
client.shutdown_device()
client.screen_on()
client.screen_off()

# 获取投屏地址
streaming = client.get_streaming_url()
```

## 迁移指南

### 从旧版API迁移

如果你的代码使用了旧的 `MoyuntengAPIClient`：

```python
# 旧代码
from app.services.moyunteng_api import MoyuntengAPIClient
client = MoyuntengAPIClient(ip, port)

# 新代码（v2）
from app.services.moyunteng_factory import MoyuntengClientFactory
from app.services.moyunteng_base import MoyuntengVersion
client = MoyuntengClientFactory.create_client(ip, port, version=MoyuntengVersion.V2)

# 或直接使用v2客户端
from app.services.moyunteng_v2_client import MoyuntengV2Client
client = MoyuntengV2Client(ip, port)
```

### 升级到v3

1. 更新设备配置，设置 `api_version="v3"`
2. 明确保存 v3 的实际 API 端口：桥接模式通常为 `9082`，非桥接模式通常为 `30001/30101/30201...`
3. 如果设备是桥接模式，设置 `v3_bridged_mode=True`
4. 注意 v3 的剪贴板、代理、截图和投屏接口与 v2 不完全一致，切换后要做联调验证

## 注意事项

1. **端口配置**: v3 建议直接记录“真实 API 端口”，不要再套用旧的自定义端口公式
2. **接口差异**: v3 不是简单的 REST 化替换，公开文档里的很多接口仍然保留旧风格参数
3. **错误处理**: v3 常见错误字段是 `error` 或 `reason`，不要只看 `msg`
4. **向后兼容**: 旧的 `moyunteng_api.py` 仍然保留，但新代码应优先通过工厂类创建客户端
5. **测试**: 切换版本后务必做连接、截图、投屏和自动化命令的完整验证

## 示例代码

完整示例请参考：
- [device_manager.py](backend/app/services/device_manager.py) - 设备管理器使用示例
- [xiaohongshu_simple.py](backend/app/services/xiaohongshu_simple.py) - 小红书服务使用示例
