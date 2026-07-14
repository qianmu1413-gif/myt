# 三星设备防风控配置指南

## 概述

本指南介绍如何配置云机使用三星S24/S25系列设备指纹，避免小红书风控检测。

## 支持的机型

### 旗舰系列
- **Galaxy S25 Ultra** (SM-S938B) - Android 15
- **Galaxy S25+** (SM-S936B) - Android 15
- **Galaxy S25** (SM-S931B) - Android 15
- **Galaxy S24 Ultra** (SM-S928B) - Android 14
- **Galaxy S24+** (SM-S926B) - Android 14
- **Galaxy S24** (SM-S921B) - Android 14

### 折叠屏系列
- **Galaxy Z Fold6** (SM-F956B) - Android 14
- **Galaxy Z Flip6** (SM-F741B) - Android 14

### 中端热门
- **Galaxy A55** (SM-A556B) - Android 14
- **Galaxy A54** (SM-A546B) - Android 14

## 快速开始

### 1. 环境配置（首次使用必须执行）

```bash
# 配置三星设备防风控环境
python3 setup_samsung_antiban.py <云机IP> <ADB端口>

# 示例
python3 setup_samsung_antiban.py 192.168.30.2 30002
python3 setup_samsung_antiban.py 192.168.2.125 30200
```

这个脚本会：
- ✅ 应用真实三星设备指纹（S24/S25系列）
- ✅ 隐藏模拟器特征应用
- ✅ 配置小红书权限
- ✅ 伪装系统应用
- ✅ 验证环境配置

### 2. 注册小红书账号

```bash
# 使用三星专用注册脚本
python3 xiaohongshu_register_samsung.py <云机IP> <ADB端口>

# 示例
python3 xiaohongshu_register_samsung.py 192.168.30.2 30002
```

## 防风控措施

### 设备指纹伪装

- **机型**: 三星S25 Ultra / S24 Ultra（旗舰优先）
- **Android版本**: 14/15
- **IMEI**: 符合三星TAC码规则，通过Luhn校验
- **序列号**: 三星格式（R + 字母数字组合）
- **MAC地址**: 使用真实三星OUI前缀
- **GPS位置**: 中国主要城市随机坐标（带偏移）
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

1. **setup_samsung_antiban.py** - 环境配置脚本
   - 应用三星设备指纹
   - 隐藏模拟器特征
   - 配置应用权限
   - 验证环境

2. **xiaohongshu_register_samsung.py** - 注册脚本（三星专用）
   - 防风控增强
   - 智能重试机制
   - 自动购买5sim号码
   - 完整错误处理

3. **device_config_samsung_*.json** - 设备配置文件（自动生成）
   - 保存当前设备信息
   - 用于备份和恢复

### 依赖脚本

- `backend/app/services/moyunteng_api.py` - 魔云腾API客户端
- `backend/app/services/samsung_device_generator.py` - 三星设备信息生成器
- `backend/app/services/fivesim_api.py` - 5sim接码平台客户端

## 使用流程

### 完整流程

```bash
# 步骤1: 配置环境（首次使用）
python3 setup_samsung_antiban.py 192.168.30.2 30002

# 步骤2: 等待5-10分钟让环境稳定

# 步骤3: 注册账号
python3 xiaohongshu_register_samsung.py 192.168.30.2 30002

# 步骤4: 注册成功后，建议养号3-7天再进行操作
```

### 批量配置多台云机

```bash
# 云机列表
# T001: 192.168.30.2:30002
# T002: 192.168.30.2:30102
# T003: 192.168.30.2:30202

# 批量配置
for port in 30002 30102 30202; do
    python3 setup_samsung_antiban.py 192.168.30.2 $port
    sleep 10
done

# 批量注册
for port in 30002 30102 30202; do
    python3 xiaohongshu_register_samsung.py 192.168.30.2 $port
    sleep 300  # 每个账号间隔5分钟
done
```

## 设备指纹特点

### 三星设备优势

1. **市场占有率高**: 三星是全球第一大Android手机厂商
2. **机型多样**: 从旗舰到中端，覆盖各价位段
3. **真实性强**: IMEI/序列号/MAC地址符合真实设备规则
4. **风控友好**: 相比小众品牌，三星设备更不容易被标记

### IMEI生成规则

- 使用真实三星TAC码（前8位）
- 符合Luhn校验算法
- 每次生成唯一

### 序列号格式

- 格式: `R + 2位字母 + 1位字母/数字 + 8位字母数字`
- 示例: `RFA3K8N2M5P7`

### MAC地址

- 使用真实三星OUI前缀
- 20个常见三星MAC前缀随机选择
- 后3字节随机生成

## 注意事项

### 首次配置后等待

配置完成后建议等待5-10分钟再进行注册操作，让系统稳定。

### 避免频繁操作

每次注册失败后，建议等待3-5分钟再重试。

### 图片验证码

如遇图片验证码，需手动完成。频繁出现说明风控较严，建议：
- 更换IP（配置代理）
- 延长操作间隔
- 更换设备指纹

### 账号养号

新注册账号建议养号3-7天再进行批量操作。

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

- 魔云腾云机系统（v3版本）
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

### 问题4: 设备指纹应用失败

- 检查云机API是否正常
- 查看错误日志
- 重启云机后重试

## 高级配置

### 自定义防风控参数

编辑 `xiaohongshu_register_samsung.py` 中的 `ANTIBAN_CONFIG`:

```python
ANTIBAN_CONFIG = {
    "min_delay": 2.0,        # 增加最小延迟
    "max_delay": 5.0,        # 增加最大延迟
    "input_delay": 0.08,     # 减慢打字速度
    "max_phone_attempts": 5, # 增加尝试次数
}
```

### 指定城市

编辑 `backend/app/services/samsung_device_generator.py`:

```python
# 生成指定城市的设备信息
device_info = generate_samsung_device_info(
    prefer_flagship=True,
    city="深圳"  # 指定城市
)
```

### 选择特定机型

编辑 `SAMSUNG_MODELS` 列表，调整权重或过滤机型。

## 与vivo设备对比

| 特性 | 三星设备 | vivo设备 |
|------|---------|---------|
| 市场占有率 | 全球第一 | 中国前三 |
| 机型数量 | 多（旗舰+中端+折叠屏） | 中等 |
| Android版本 | 14/15 | 12 |
| 风控友好度 | ⭐⭐⭐⭐⭐ | ⭐⭐⭐⭐ |
| 国际化 | 强 | 弱 |

**建议**:
- 国内注册优先使用vivo（更本土化）
- 海外号码注册使用三星（更国际化）
- 批量注册混合使用（降低风险）

## 安全建议

1. **定期更换设备指纹**: 建议每注册10-20个账号后重新运行配置脚本
2. **使用代理**: 批量注册时建议配置代理，避免IP被封
3. **分散操作时间**: 避免在同一时间段大量注册
4. **账号养号**: 新账号注册后建议养号3-7天
5. **混合机型**: 不要所有账号都用同一机型

## 技术支持

如遇问题，请检查：
1. 日志输出
2. 设备配置文件 `device_config_samsung_*.json`
3. 云机连接状态
4. 5sim API状态

## 更新日志

### v3.0 (2026-03-22)
- ✅ 适配魔云腾v3 API
- ✅ 支持三星S25系列（Android 15）
- ✅ 增强防风控措施
- ✅ 优化注册流程
- ✅ 添加智能重试机制
- ✅ 完善IMEI/序列号生成规则

## 许可证

仅供学习和研究使用。
