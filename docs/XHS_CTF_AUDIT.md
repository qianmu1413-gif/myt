# 小红书 CTF 抓包与响应审计

这个入口用于本地授权 CTF/靶场场景，目标是回答两件事：

1. 发笔记后 App 请求里带了哪些本地/设备/网络环境字段。
2. 服务端返回里有哪些审核、异常、限制、验证码、账号风险相关字段。

工具入口：

```bash
python3 tools/xhs_ctf_audit.py --help
```

如果是为了处理发布失败、账号风险、发布后异常、环境疑似被识别等问题，先按恢复手册走完整判断和修复流程：

```text
/Users/qian/Downloads/魔云腾/docs/XHS_PUBLISH_FAILURE_RECOVERY_PLAYBOOK.md
```

## 一、先确认设备

云机坑位来自 `configs/xhs_register_backup_standard.json`。例如坑位 7 默认是：

```text
192.168.2.125:30600
```

先确认能连：

```bash
adb connect 192.168.2.125:30600
adb devices -l
```

如果当前云机未开机或 ADB 端口没开放，先在魔云腾侧启动对应坑位。

## 二、手动发笔记时抓取

适合你自己在云机里手动点击发布：

```bash
python3 tools/xhs_ctf_audit.py capture \
  --serial 192.168.2.125:30600 \
  --label slot7_publish \
  --duration 360 \
  --device-pcap \
  --su \
  --app-layer-audit
```

开始后，在 180 秒窗口内完成“发布笔记”。输出会放到：

```text
run-logs/xhs-ctf-audit/slot7_publish_YYYYMMDD_HHMMSS/
```

默认抓包会过滤 ADB、云机画面/控制和宿主管理流量，并只保留足够解析 DNS/TLS SNI/连接时间的包头，避免无关大流量把真正发布窗口挤掉。如果设备没有 `tcpdump` 或没有 root，工具仍会保留设备快照和 logcat；只是 HTTPS 正文通常看不到，只能看到域名、IP、TLS SNI、DNS、连接元数据。

`--app-layer-audit` 会并行启动现有 Frida 明文层采集，输出保存在本次抓包目录下的 `app_layer/`。下一次要找“为什么发布失败/账号异常”时必须优先看：

- `app_layer/*/hook_status.json`：确认 Java、OkHttp、Toast、TextView 等 hook 是否真的挂上。
- `app_layer/*/http_events.json` / `events.jsonl`：看发布相关接口的响应 code、message、body。
- `app_layer/*/risk_hits.json`：看客户端 Toast/弹窗/文本或服务端响应里是否出现账号异常、限制、审核、验证、风控等明确字段。

如果 `hook_status.json` 没有有效 hook，不能下结论说“小红书没有返回明文原因”，只能说这次明文层没有抓到。

## 三、包住自动发布命令

如果要边跑现有发布入口边抓：

```bash
python3 tools/xhs_ctf_audit.py capture \
  --serial 192.168.2.125:30600 \
  --label slot7_auto_publish \
  --duration 30 \
  --device-pcap \
  --su \
  --app-layer-audit \
  --publish-cmd 'python3 xiaohongshu_post_note.py 192.168.2.125 30600 "标题" "正文" --topic 测试 --image /path/to/image.jpg'
```

`--duration 30` 表示发布命令结束后再继续抓 30 秒，覆盖发布后的审核/状态回查请求。

## 四、分析抓到的证据

```bash
python3 tools/xhs_ctf_audit.py analyze \
  --input run-logs/xhs-ctf-audit/slot7_publish_YYYYMMDD_HHMMSS \
  --mode publish-window
```

结果会生成：

```text
run-logs/xhs-ctf-audit/analysis_YYYYMMDD_HHMMSS/analysis_report.md
run-logs/xhs-ctf-audit/analysis_YYYYMMDD_HHMMSS/analysis_summary.json
```

报告首先看 `analysis_summary.json` 里的 `verdict.status` 和报告顶部的“综合 verdict”。`--mode baseline` 适合空闲/登录/评论窗口，缺发布链路域名只算告警；`--mode publish-window` 适合真正发笔记窗口，缺 `upload.rnote.com`、`mediacloud.xiaohongshu.com`、`modelportrait.xiaohongshu.com`、`s4.xiaohongshu.com` 会直接判失败。

报告主要看这几块：

- `网络元数据`：DNS、TLS SNI、HTTP Host，判断发笔记后访问了哪些域名。
- `设备环境快照`：系统属性、分辨率、机型、网络、权限、AppOps 等。
- `App 请求中的本地/设备字段`：从 HAR/JSON 明文里归类出的环境字段。
- `返回里的异常/审核信号`：返回体里出现的 risk、review、captcha、limit、ban、audit、账号异常等字段。
- `logcat 关键词命中`：App 或系统日志里能看到的异常线索。

综合 verdict 会把这些信号一起算进去：

- `hard_network_marker`：`198.18/15`、`10.8.0.1`、`:853` 任一出现即失败。
- `jpush_strong_ports` / `jpush_refresh_cluster`：`7004/5226` 强连接出现即失败。
- `missing_publish_domains`：在 `publish-window` 模式失败，在 `baseline` 模式告警。
- `logcat_error`：logcat 出现 permission/denied/error/exception/fail 类命中时失败；普通关键词命中只告警。
- `local_surface_thin`：本机面关键计数低于门槛时告警，包括联系人、短信、通话、图片、媒体文件和小红书使用痕迹。

## 五、导入 HAR / JSON 明文响应

如果 CTF 环境里已经通过代理、hook 或服务端日志导出了 HAR、JSON、JSONL，可以直接分析：

```bash
python3 tools/xhs_ctf_audit.py analyze \
  --input /path/to/capture.har \
  --input /path/to/responses.jsonl
```

默认会遮盖 token、cookie、设备号、手机号等敏感值。CTF 复盘需要完整样例时再加：

```bash
python3 tools/xhs_ctf_audit.py analyze \
  --input /path/to/capture.har \
  --reveal-values
```

## 六、结论边界

只有 pcap 时，HTTPS 正文大多不可见，不能直接证明具体请求体和返回体。要回答“返回了什么导致账号有问题”，最好同时提供 HAR、明文 JSON/JSONL、服务端响应日志，或 CTF hook 导出的请求/响应。

当前工具已经能用 `--app-layer-audit` 把现有 `tools/xhs_app_layer_audit.py` 接进同一轮 capture/analyze。真正能钉根因的证据必须来自服务端响应里的 `code/msg/reason/risk`，或客户端明确 UI/Toast 文案；域名缺失、logcat error、机型/IP/位置/权限差异都只能作为辅助线索，不能单独当根因。

这个工具只做审计取证和字段归类，不会改动注册/发布主链路，也不会自动更改账号、代理、设备指纹或发布策略。
