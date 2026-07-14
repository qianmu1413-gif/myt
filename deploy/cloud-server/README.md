# 腾讯云完整部署说明

这套部署用于“电脑不用常开”的场景：控制系统后端、数据库、Redis、RabbitMQ 都运行在腾讯云服务器上。服务器必须能访问魔云腾 V3 公网穿透后的主机 API / 云机 API，否则页面可以打开但设备控制会失败。

## 入口策略

- 旧站继续保留在 `80/443`，不要把旧站 Caddy / Nginx 的 `http://43.155.218.15`、`https://43.155.218.15` 或已有域名入口改成新控制系统。
- 新控制系统使用独立入口，默认只监听服务器本机 `127.0.0.1:18000`。
- 如需公网直接访问新控制系统，请额外放行并使用独立端口，例如 `http://43.155.218.15:18000`，或单独配置一个新域名/子域名反代到 `127.0.0.1:18000`。
- 不要让新控制系统占用旧站的 `80/443`。这样旧站和新控制系统可以同时在线。

## 架构

- 腾讯云 Docker Compose：`backend`、`postgres`、`redis`、`rabbitmq`、`celery_worker`、`celery_beat`
- 后端容器端口：`8000`
- 服务器本机入口：`127.0.0.1:18000`
- 可选公网独立入口：`43.155.218.15:18000` 或新域名/子域名
- 不再依赖本地电脑运行控制系统，但仍依赖魔云腾 V3 公网穿透服务能从腾讯云访问

## 必填配置

在服务器 `/opt/apps/moyunteng/.env.cloud` 中设置：

```bash
POSTGRES_PASSWORD=替换成强密码
RABBITMQ_DEFAULT_PASS=替换成强密码
SECRET_KEY=替换成随机长字符串
PUBLIC_BACKEND_PORT=18000

MYT_ENDPOINT_PREFER_LAN=false
MYT_PUBLIC_HOST_API_URL=http://你的魔云腾V3公网穿透主机API地址:端口
MYT_PUBLIC_HOST_IP=你的魔云腾V3公网穿透主机名或IP
MOYUNTENG_API_VERSION=v3
```

如果还需要旧版 Super SDK：

```bash
MYT_PUBLIC_SUPER_SDK_URL=http://你的SuperSDK公网穿透地址:端口
MYT_PUBLIC_SUPER_SDK_HOST_IP=你的SuperSDK公网穿透主机名或IP
```

## FRPS / 魔云腾 V3 端口要求

腾讯云安全组、服务器防火墙、FRPS 所在机器防火墙都需要放行魔云腾 V3 实际使用的 TCP / UDP 端口。端口号以魔云腾 V3 管理端或官方文档中的配置为准，常见检查项如下：

- FRPS 绑定端口：TCP，例如 `7000`
- FRPS 管理面板端口：TCP，例如 `7500`，如未启用可忽略
- 魔云腾 V3 主机 API 公网穿透端口：TCP
- 魔云腾 V3 云机 API / 设备控制端口：按实际配置放行 TCP 和 UDP
- 如果使用端口范围映射，需要放行完整范围，不要只放行第一个端口

验证端口前，先在魔云互联侧确认对应代理状态必须是 `Running`。如果代理不是 `Running`，腾讯云上的控制系统即使部署成功，也无法完成设备列表、坑位同步、点击/滑动、投屏等控制动作。

## 安装 / 更新

在服务器上执行：

```bash
cd /opt/apps/moyunteng
bash deploy/cloud-server/install_or_update.sh
```

脚本默认只启动 Docker Compose 并验证本机 `127.0.0.1:18000/health`，不会改写旧站的 `80/443` 入口。

如确实需要脚本帮你追加一个独立 Caddy 入口，请使用新域名/子域名，并显式开启：

```bash
PUBLIC_HOST=control.example.com ENABLE_CADDY_ENTRY=1 bash deploy/cloud-server/install_or_update.sh
```

不要把 `PUBLIC_HOST` 设成旧站正在使用的 IP 入口或域名，除非你明确要替换旧站。

## 验收

本机健康检查：

```bash
curl -fsS http://127.0.0.1:18000/health
```

如果已开放独立公网端口：

```bash
curl -fsS http://43.155.218.15:18000/health
```

如果已配置独立域名/子域名：

```bash
curl -fsS http://control.example.com/health
```

FRPS / 魔云腾 V3 连通性建议检查：

```bash
ss -lntup | grep -E '(:7000|:7500|你的V3端口)'
curl -fsS "$MYT_PUBLIC_HOST_API_URL"
```

浏览器访问新控制系统时使用独立入口，例如：

```text
http://43.155.218.15:18000
```

重点检查设备列表、坑位同步、私信工作台、批量任务、投屏入口、点击/滑动控制。若这些失败，优先检查 `MYT_PUBLIC_HOST_API_URL` 是否正确、魔云互联侧代理是否为 `Running`、腾讯云安全组和服务器防火墙是否放行魔云腾 V3 所需 TCP / UDP 端口。
