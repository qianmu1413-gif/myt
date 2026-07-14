# 验证码自动化解决方案

## 功能说明

自动识别并解决图片验证码，使用魔云腾 RPA SDK + Claude AI 视觉识别。

## 工作原理

1. **截屏**：通过魔云腾 RPA API 截取设备屏幕
2. **AI 识别**：使用 Claude Opus 4.6 分析图片内容
3. **自动点击**：根据 AI 识别结果点击正确的图片
4. **提交验证**：自动点击验证按钮
5. **重试机制**：失败后自动换一换重试

## 安装依赖

```bash
pip install anthropic
```

## 配置步骤

### 1. 修改 config.py

```python
# 设备配置
DEVICE_CONFIG = {
    "ip": "192.168.30.2",      # 你的设备 IP
    "rpa_port": 30002,         # RPA 端口（根据坑位计算）
}

# Claude API Key
CLAUDE_API_KEY = "sk-ant-xxxxx"  # 你的 API Key
```

### 2. 调整坐标（重要！）

不同设备分辨率不同，需要调整图片和按钮的坐标：

```python
CAPTCHA_CONFIG = {
    "image_positions": {
        1: (110, 425),   # 根据实际调整
        2: (312, 425),
        # ...
    },
    "verify_button": (312, 1015),
    "refresh_button": (97, 778),
}
```

## 使用方法

### 基本使用

```bash
python3 captcha_solver_v2.py
```

### 在代码中使用

```python
from captcha_solver_v2 import CaptchaSolverV2
from config import DEVICE_CONFIG, CLAUDE_API_KEY

solver = CaptchaSolverV2(
    device_ip=DEVICE_CONFIG["ip"],
    rpa_port=DEVICE_CONFIG["rpa_port"],
    api_key=CLAUDE_API_KEY
)

# 解决验证码
success = solver.solve("不能吃的植物", max_retries=3)
```

## 文件说明

- `captcha_solver.py` - 基础版本
- `captcha_solver_v2.py` - 增强版（推荐使用）
- `config.py` - 配置文件
- `fetch_web.py` - 网页获取工具
- `simple_fetch.sh` - Shell 脚本获取网页

## 魔云腾 RPA API 参考

### 端口计算公式

```
RPA 端口 = 30000 + (坑位index - 1) × 100 + 2
```

示例：
- 坑位1：30002
- 坑位2：30102
- 坑位3：30202

### 常用接口

```bash
# 截屏
curl http://192.168.30.2:30002/screen/capture > screen.png

# 点击
curl "http://192.168.30.2:30002/input/tap?x=100&y=200"

# 滑动
curl "http://192.168.30.2:30002/input/swipe?x1=100&y1=200&x2=300&y2=400&duration=300"
```

## 注意事项

1. **合法使用**：仅用于自己的设备和账号
2. **API 费用**：Claude API 按使用量计费
3. **坐标适配**：不同分辨率需要调整坐标
4. **网络延迟**：添加适当的 sleep 等待动画完成
