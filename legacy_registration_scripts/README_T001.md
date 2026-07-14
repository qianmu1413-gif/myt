# 云机T001防风控配置指南

## 概述

本指南介绍如何配置云机T001以避免小红书风控，包括设备指纹伪装、模拟器特征隐藏等防检测措施。

## 云机信息

- **名称**: T001
- **IP地址**: 192.168.30.2
- **ADB端口**: 30002
- **用途**: 小红书账号注册与养号

## 快速开始

### 1. 环境配置（首次使用必须执行）

```bash
# 配置防风控环境
python3 setup_t001_antiban.py
```

这个脚本会：
- ✅ 应用真实vivo设备指纹（X200系列）
- ✅ 隐藏模拟器特征应用
- ✅ 配置小红书权限
- ✅ 伪装系统应用
- ✅ 验证环境配置

### 2. 注册小红书账号

```bash
# 使用T001专用注册脚本
python3 xiaohongshu_register_t001.py
```

## 防风控措施

### 设备指纹伪装

- **机型**: vivo X200 Pro / vivo X200
- **Android版本**: 12
- **IMEI/IMSI/ICCID**: 随机生成，符合真实设备规则
- **GPS位置**: 中国主要城市随机坐标
- **运营商**: 中国移动/联通/电信随机

### 模拟器特征隐藏

隐藏以下应用包名：
- `com.android.emulator`
- `com.bluestacks`
- `com.bignox.app`
- `com.mumu.launcher`
- `com.vphone.launcher`
- `de.robv.android.xposed.installer`
- `com.topjohnwu.magisk`

### 行为模拟

- **操作延迟**: 1.5-3.5秒随机延迟
- **输入速度**: 0.05秒/字符，模拟真人打字
- **重试机制**: 智能重试，避免频繁操作

### 权限配置

- ✅ 禁用Root权限检测
- ✅ 启用分辨率感知
- ✅ 配置应用权限白名单

## 文件说明

### 核心脚本

1. **setup_t001_antiban.py** - 环境配置脚本
   - 应用设备指纹
   - 隐藏模拟器特征
   - 配置应用权限
   - 验证环境

2. **xiaohongshu_register_t001.py** - 注册脚本（T001专用）
   - 防风控增强
   - 智能重试机制
   - 自动购买5sim号码
   - 完整错误处理

3. **device_config_t001.json** - 设备配置文件（自动生成）
   - 保存当前设备信息
   - 用于备份和恢复

### 依赖脚本

- `backend/app/services/moyunteng_api.py` - 魔云腾API客户端
- `backend/app/services/vivo_device_generator.py` - vivo设备信息生成器
- `backend/app/services/fivesim_api.py` - 5sim接码平台客户端

## 使用流程

### 完整流程

```bash
# 步骤1: 配置环境（首次使用）
python3 setup_t001_antiban.py

# 步骤2: 等待5-10分钟让环境稳定

# 步骤3: 注册账号
python3 xiaohongshu_register_t001.py

# 步骤4: 注册成功后，建议养号3-7天再进行操作
```

### 注意事项

1. **首次配置后等待**: 配置完成后建议等待5-10分钟再进行注册操作
2. **避免频繁操作**: 每次注册失败后，建议等待3-5分钟再重试
3. **图片验证码**: 如遇图片验证码，需手动完成
4. **账号养号**: 新注册账号建议养号3-7天再进行批量操作

## 环境要求

### Python依赖

```bash
pip install uiautomator2 loguru requests tenacity
```

### 系统要求

- Python 3.7+
- ADB工具
- 网络连接（访问5sim API）

### 云机要求

- 魔云腾云机系统
- 已安装小红书APP
- 网络正常

## 故障排查

### 问题1: 连接失败

```bash
# 检查云机是否启动
adb connect 192.168.30.2:30002

# 检查连接状态
adb devices
```

### 问题2: UIAutomator2未安装

```bash
# 手动安装
python3 -m uiautomator2 init
```

### 问题3: 5sim余额不足

- 登录5sim.net充值
- 或更换API密钥

### 问题4: 图片验证码频繁出现

- 说明风控较严，建议：
  - 更换IP（配置代理）
  - 延长操作间隔
  - 更换设备指纹

## 代理配置（可选）

如需使用代理，编辑 `setup_t001_antiban.py`:

```python
# 取消注释并填写代理配置
proxy_config = {
    "ip": "proxy.example.com",
    "port": 1080,
    "username": "user",
    "password": "pass"
}
setup_proxy(api, proxy_config)
```

## 高级配置

### 自定义防风控参数

编辑 `xiaohongshu_register_t001.py` 中的 `ANTIBAN_CONFIG`:

```python
ANTIBAN_CONFIG = {
    "min_delay": 2.0,        # 增加最小延迟
    "max_delay": 5.0,        # 增加最大延迟
    "input_delay": 0.08,     # 减慢打字速度
    "max_phone_attempts": 5, # 增加尝试次数
}
```

### 更换设备机型

编辑 `backend/app/services/vivo_device_generator.py` 中的 `VIVO_MODELS` 添加更多机型。

## 安全建议

1. **定期更换设备指纹**: 建议每注册10-20个账号后重新运行配置脚本
2. **使用代理**: 批量注册时建议配置代理，避免IP被封
3. **分散操作时间**: 避免在同一时间段大量注册
4. **账号养号**: 新账号注册后建议养号3-7天

## 技术支持

如遇问题，请检查：
1. 日志输出
2. 设备配置文件 `device_config_t001.json`
3. 云机连接状态
4. 5sim API状态

## 更新日志

### v3.0 (2026-03-22)
- ✅ 适配魔云腾v3 API
- ✅ 增强防风控措施
- ✅ 优化注册流程
- ✅ 添加智能重试机制
- ✅ 支持vivo X200系列机型

## 许可证

仅供学习和研究使用。
