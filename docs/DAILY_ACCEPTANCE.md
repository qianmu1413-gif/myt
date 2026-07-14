# 日常验收流程

本文用于每天开工、合并前或部署前的最小验收。所有命令默认从仓库根目录执行：

```bash
cd "/Users/qian/Downloads/魔云腾"
```

## 1. 基础检查

```bash
make check
```

通过标准：后端单元测试、Python 编译检查、注册坑位配置校验、`mytxt-ui` 类型检查和生产构建全部通过。

如果刚新增设备、坑位或 IP 订单绑定，也可以先单独跑：

```bash
python3 tools/validate_register_slots.py
```

## 2. 调度器初始化验收

```bash
python3 xhs_batch_scheduler.py --init-only --total-jobs 1 --slots 1
```

通过标准：命令正常退出，并输出 JSON summary；该模式只生成 plan/summary，不真正执行调度。若要验收其他坑位，替换 `--slots`；保留坑位需要显式加 `--allow-reserved-slots`。

## 3. 启动本地网站

```bash
./start-website-local.sh
```

通过标准：脚本显示网站地址和健康检查地址；如 `mytxt-ui/dist` 不存在，脚本会先构建前端。默认地址为 `http://127.0.0.1:8000`。

## 4. Health 检查

```bash
curl -fsS http://127.0.0.1:8000/health
```

通过标准：返回包含 `"status":"healthy"` 的 JSON。失败时先看 `run-logs/website-local-8000.out.log`。

## 5. 主前端 mytxt-ui 验收

浏览器打开：

```text
http://127.0.0.1:8000
```

通过标准：

- 首屏可以加载，无空白页、无明显控制台错误。
- 页面请求走当前后端，布局中的服务状态可正常变为在线。
- 关键导航能进入主要工作台页面。
- 不再把旧 `frontend/` 当正式入口；正式前端只验收 `mytxt-ui`。

## 6. 停止本地网站

```bash
./stop-website-local.sh 8000
```

通过标准：再次访问 `http://127.0.0.1:8000/health` 不再返回健康状态。
