# 测试与验证

## 日常验收入口

完整日常验收按 `docs/DAILY_ACCEPTANCE.md` 执行，覆盖：

- `make check`
- `xhs_batch_scheduler.py --init-only`
- 本地网站启动
- `/health` 检查
- 主前端 `mytxt-ui` 页面验收

新增设备、坑位或 IP 订单配置时，先按 `docs/NEW_DEVICE_ONBOARDING.md` 执行，并跑：

- `python3 tools/validate_register_slots.py`

## CI 当前最小检查项

- `python3 -m unittest discover -s backend/tests -p 'test_*.py'`
- `python3 -m compileall backend/app *.py`
- `python3 tools/validate_register_slots.py`
- `cd mytxt-ui && npm ci && npm run lint && npm run build`

其中 `mytxt-ui` 是唯一正式前端，构建产物由后端托管。

CI 文件：`/Users/qian/Downloads/魔云腾/.github/workflows/ci.yml`

## 本地建议顺序

```bash
cd "/Users/qian/Downloads/魔云腾"
make check
```

`make check` 当前包含：

- 后端单元测试
- `python3 -m compileall backend/app *.py`
- `python3 tools/validate_register_slots.py`
- `cd mytxt-ui && npm run lint`
- `cd mytxt-ui && npm run build`

或者拆开执行：

```bash
python3 -m unittest discover -s backend/tests -p 'test_*.py'
python3 -m compileall backend/app *.py
python3 tools/validate_register_slots.py
cd mytxt-ui && npm run lint
cd mytxt-ui && npm run build
```

## 调度器 smoke test

```bash
cd "/Users/qian/Downloads/魔云腾"
python3 xhs_batch_scheduler.py --init-only --total-jobs 1 --slots 1
```

通过标准：命令正常退出并输出 JSON summary；`--init-only` 只生成 plan/summary，不真正执行调度。

## 本地网站 smoke test

```bash
cd "/Users/qian/Downloads/魔云腾"
./start-website-local.sh
curl -fsS http://127.0.0.1:8000/health
```

通过标准：`/health` 返回包含 `"status":"healthy"` 的 JSON；浏览器打开 `http://127.0.0.1:8000` 能看到 `mytxt-ui` 主前端。

## 前端最小测试范围

- TypeScript 类型检查
- Vite 生产构建
- 本地后端托管的 `mytxt-ui/dist` 可访问

后续可以继续补：

- 页面组件快照/交互测试
- 路由级 smoke test
- composables 边界行为测试
