# 公网统一控制网站接入部署包

这套部署只做一件事：把内网机器上的统一控制网站 `127.0.0.1:18000` 通过公网服务器转出来。设备控制、坑位同步、私信、投屏等业务逻辑仍然在内网机器执行，所以后端还能继续访问魔云腾内网设备。

不做每台设备的公网直连端口映射，也不开放数据库、Redis、RabbitMQ、后端直连端口。

## 端口规划

- 公网服务器对外开放：`80/tcp`、`443/tcp`、`7000/tcp`
- 公网服务器本机隧道入口：`127.0.0.1:18080`
- 内网机器统一网站入口：`127.0.0.1:18000`
- 不开放：`5432`、`6379`、`5672`、`15672`、`8000`、`5555`

## 1. 生成 FRP token

在任意安全终端生成一串 token，后面公网服务器和内网机器必须使用同一个值：

```bash
openssl rand -hex 32
```

下面示例用 `替换成你的token` 表示这个值。

## 2. 公网服务器

Ubuntu/Debian 执行：

```bash
sudo env FRP_TOKEN='替换成你的token' bash install_ubuntu.sh
```

OpenCloudOS/CentOS/RHEL 执行：

```bash
sudo env FRP_TOKEN='替换成你的token' bash install_rhel.sh
```

脚本会安装并启用：

- `frps`：监听 `7000/tcp`
- `nginx`：监听 `80/tcp`，反代到 `127.0.0.1:18080`
- `systemd` 自启服务：`frps.service`

如果服务器启用了 `ufw`，脚本会放行 `80/tcp`、`443/tcp`、`7000/tcp`。

脚本会把 FRP 业务代理端口限制为 `127.0.0.1:18080`，外网流量必须先经过 Nginx；云服务器安全组不要放行 `18080`。如果服务器上已经有 Nginx 或 FRP 配置，脚本会在 `/root/moyunteng-public-relay-backups/` 下保存覆盖前备份。

## 3. 内网机器

在本仓库根目录执行：

```bash
cd /Users/qian/Downloads/魔云腾
FRP_SERVER_ADDR='你的公网服务器IP' \
FRP_TOKEN='替换成你的token' \
./deploy/public-relay/local/start_local_public_relay.sh
```

脚本会：

- 确保本机网站运行在 `http://127.0.0.1:18000`
- 下载当前系统匹配的 `frpc`
- 生成运行时配置到 `run-logs/public-relay/frpc-web.toml`
- 把本机 `127.0.0.1:18000` 映射到公网服务器 `127.0.0.1:18080`

停止内网 FRP 客户端：

```bash
./deploy/public-relay/local/stop_local_public_relay.sh
```

本机检查：

```bash
PUBLIC_URL='http://你的公网服务器IP' ./deploy/public-relay/local/check_local_public_relay.sh
```

## 4. HTTP 验收

内网机器上确认：

```bash
curl -fsS http://127.0.0.1:18000/health
curl -fsS http://127.0.0.1:18000/docs
```

公网服务器上确认：

```bash
curl -fsS http://127.0.0.1:18080/health
curl -fsS http://127.0.0.1/health
```

外网确认：

```text
http://你的公网服务器IP
```

重点抽测：

- 页面能打开，静态资源和图片正常
- `/messages` 私信工作台能加载
- 任务进度和私信实时连接正常
- 设备列表、坑位同步、批量任务页面正常
- 投屏页面能启动截图或 WebRTC 入口
- 点击、滑动、输入等控制请求能返回成功

## 5. 域名解析后开启 HTTPS

等域名 A 记录已经指向公网服务器 IP 后，在公网服务器执行：

```bash
sudo env PUBLIC_DOMAIN='你的域名' EMAIL='你的邮箱' bash enable_https_after_dns.sh
```

脚本会先检查域名是否解析到当前服务器，再用 certbot 配置 HTTPS 和 HTTP 到 HTTPS 跳转。

HTTPS 验收：

```text
https://你的域名
```

前端的 `VITE_API_BASE_URL` 和 `VITE_WS_BASE_URL` 继续留空，API 和 WebSocket 会自动按当前域名推导；HTTPS 下 WebSocket 会自动使用 `wss://`。

## 6. 说明

- 这套方案不需要把后端迁到云服务器。
- 公网服务器只负责入口转发，不直接接触魔云腾内网设备。
- 公网控制网站建议尽快配合应用登录、Nginx Basic Auth、IP 白名单或 VPN/Tailscale 使用；本部署包只负责连通和入口收敛。
- 如果未来要做“每台设备公网直连”，需要另建设备 TCP/UDP 代理，不属于这套统一网站入口方案。
