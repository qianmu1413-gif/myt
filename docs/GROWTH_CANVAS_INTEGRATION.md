# 创作画布集成

## 系统边界

- 画布源码：`/Users/qian/Downloads/画布/fusion-workspace`
- 魔云腾入口：`mytxt-ui` 的 `/canvas`
- 同源转发：FastAPI `/growth-canvas/` -> `GROWTH_CANVAS_URL`
- 默认上游：`http://127.0.0.1:8899`

画布保持独立服务和独立 Git 备份；魔云腾只负责导航、工作区和反向代理。这样不需要重写现有 Cowart/tldraw 交互，也不会将画布的 SQLite、任务和生成图混入魔云腾数据库。

## 本地启动

```bash
cd "/Users/qian/Downloads/魔云腾"
./start-website-local.sh
```

启动脚本会先确保画布 `8899` 端口在线，再启动魔云腾网站。单独控制画布：

```bash
./start-growth-canvas-local.sh
./stop-growth-canvas-local.sh
```

画布源码不在默认位置时：

```bash
GROWTH_CANVAS_DIR=/path/to/fusion-workspace ./start-website-local.sh
```

## 部署配置

将独立画布服务启动后，为 FastAPI 设置：

```bash
GROWTH_CANVAS_URL=http://growth-canvas:8899
```

浏览器只访问魔云腾同源路径 `/growth-canvas/`，不直接依赖客户端的 `127.0.0.1:43218`。

## 验收

```bash
curl -fsS http://127.0.0.1:8000/growth-canvas/api/health
cd mytxt-ui && npm run lint && npm run build
```

页面验收路由：`http://127.0.0.1:8000/canvas`。
