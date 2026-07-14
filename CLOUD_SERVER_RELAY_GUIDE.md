# 魔云腾：云服务器做公网入口的推荐方案

> 适用场景：魔云腾主机 / SDK / 盒子接口仍然只能在你的内网访问，但你希望自己在外地也能打开网站使用。

## 已落地的部署包

本方案已经落地为独立部署包：

- `/Users/qian/Downloads/魔云腾/deploy/public-relay/README.md`
- `/Users/qian/Downloads/魔云腾/deploy/public-relay/server/install_ubuntu.sh`
- `/Users/qian/Downloads/魔云腾/deploy/public-relay/local/start_local_public_relay.sh`

优先按这套部署包执行；下面内容保留为方案说明和排障参考。

## 先说结论

**你这种情况，不建议直接把整套后端迁到公网云服务器。**

原因很简单：你当前后端配置里，核心主机接口还是内网地址，例如：
- `MYT_HOST_API_URL = http://192.168.2.125:8000`
- `MYT_SUPER_SDK_URL = http://192.168.2.125:83`

这意味着：
- 如果你把后端搬到公网服务器
- 但公网服务器又访问不到你家里/办公室的 `192.168.2.x`
- 那么页面虽然能打开，但控制云机、同步状态、调用盒子接口这些核心能力会失效

所以更推荐的结构是：

## 推荐架构

### 内网机器
继续运行你现在的魔云腾站点和后端逻辑。

### 公网云服务器
只作为“公网入口 / 转发层”。

### 数据流
外部浏览器 → 公网云服务器 → 反向隧道 → 你的内网机器 → 魔云腾内网设备

---

## 最稳的做法

推荐你走这一套：

1. **内网机器继续跑站点**
2. **云服务器跑 Nginx**
3. **内网机器主动连到云服务器，建立反向隧道（FRP）**
4. 外部访问云服务器 IP / 域名即可

这样好处是：
- 你的魔云腾后端还在原内网环境里
- 还能继续访问 `192.168.2.x`
- 外部只需要访问云服务器
- 不用把数据库/Redis/RabbitMQ直接暴露公网

---

## 第一步：先在内网机器跑单端口站点

你项目里已经有一个非常适合做公网转发的启动脚本：

```bash
/Users/qian/Downloads/魔云腾/start-message-center-local.sh
```

它会：
- 自动构建前端
- 启动后端
- 后端直接托管前端 `dist`
- 最终只暴露一个端口（默认 `18000`）

直接运行：

```bash
cd /Users/qian/Downloads/魔云腾
HOST=127.0.0.1 PORT=18000 ./start-message-center-local.sh
```

启动成功后，本机访问：

```text
http://127.0.0.1:18000/messages
```

如果这个地址在内网机器上能打开，说明下一步就可以做云服务器转发了。

---

## 第二步：云服务器准备

以下默认你使用的是 **Ubuntu 云服务器**。

你只需要在云服务器上准备：
- `80/tcp`
- `443/tcp`
- `7000/tcp`（给 FRP 服务端使用）

### 安全组 / 防火墙放行

至少放行：
- `80`
- `443`
- `7000`

如果暂时不用 HTTPS，也至少要放行：
- `80`
- `7000`

---

## 第三步：云服务器安装并启动 frps

创建目录：

```bash
sudo mkdir -p /opt/frp
cd /opt/frp
```

准备 `frps.toml`：

```toml
bindPort = 7000
proxyBindAddr = "127.0.0.1"
allowPorts = [{ single = 18080 }]
maxPortsPerClient = 1

webServer.addr = "0.0.0.0"
webServer.port = 7500
webServer.user = "admin"
webServer.password = "请改成强密码"

auth.method = "token"
auth.token = "请改成一串长随机串"
```

然后启动 `frps`。

> 你可以用 systemd、Docker 或二进制方式运行，核心是让云服务器监听 `7000`。
> `proxyBindAddr = "127.0.0.1"` 很重要，它让 `18080` 只给云服务器本机 Nginx 使用，不直接暴露给公网。

---

## 第四步：内网机器安装并启动 frpc

在你的内网机器上准备 `frpc.toml`：

```toml
serverAddr = "你的云服务器公网IP"
serverPort = 7000

auth.method = "token"
auth.token = "和 frps 保持一致"

[[proxies]]
name = "moyunteng-web"
type = "tcp"
localIP = "127.0.0.1"
localPort = 18000
remotePort = 18080
```

然后启动 `frpc`。

这一步成功后，云服务器本机上就能访问：

```text
http://127.0.0.1:18080
```

这其实已经是“云服务器 → 你的内网站点”的隧道了。

---

## 第五步：云服务器 Nginx 反代到隧道端口

云服务器上的 Nginx 可以用下面这份配置：

```nginx
server {
    listen 80;
    server_name _;

    client_max_body_size 100M;

    location / {
        proxy_pass http://127.0.0.1:18080;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;

        proxy_connect_timeout 300s;
        proxy_send_timeout 300s;
        proxy_read_timeout 300s;
    }
}
```

同时在 `http {}` 里加上：

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    '' close;
}
```

这样：
- 外部访问云服务器 `80`
- Nginx 转到云服务器本地 `18080`
- `18080` 再通过 FRP 进到你的内网机器 `18000`
- `18000` 就是你的魔云腾站点

---

## 第六步：访问方式

如果你还没绑域名，直接用：

```text
http://你的云服务器公网IP
```

如果你有域名：
- 把域名 A 记录指向云服务器公网 IP
- 然后 Nginx 写上你的域名
- 再配置 HTTPS

---

## HTTPS（可选但推荐）

等 HTTP 跑通后，再上 HTTPS。

思路是：
1. 域名指向云服务器
2. 在云服务器上申请证书
3. Nginx 继续反代到 `127.0.0.1:18080`

也就是说：
- HTTPS 终止在云服务器
- 业务流量通过隧道回内网机器

---

## 如果你坚持“整套搬到云服务器”

那只有一种前提：

**云服务器必须能访问你内网里的魔云腾主机接口。**

通常需要：
- WireGuard / Tailscale / OpenVPN
- 或专线/VPN
- 或你把 `192.168.2.125` 那套接口也一起做公网安全接入

否则后端里的这些配置会失效：
- `MYT_HOST_API_URL`
- `MYT_SUPER_SDK_URL`
- 以及依赖本地文件路径的配置

所以对你现在这个项目来说：

**“云服务器做入口，内网机器继续跑核心业务” 是最稳、改动最小、成功率最高的方案。**

---

## 你现在建议直接这样做

### 内网机器

```bash
cd /Users/qian/Downloads/魔云腾
HOST=127.0.0.1 PORT=18000 ./start-message-center-local.sh
```

### 云服务器

- 开放 `80/443/7000`
- 启动 `frps`
- 配好 Nginx 反代 `127.0.0.1:18080`

### 内网机器

- 启动 `frpc`
- 把 `127.0.0.1:18000` 映射到云服务器 `18080`

完成后，你在外面就访问：

```text
http://你的云服务器公网IP
```

---

## 备注

如果你后面愿意，我下一步可以继续直接给你：

1. **Ubuntu 云服务器 Nginx 完整配置文件**
2. **frps / frpc 的完整可复制配置**
3. **systemd 开机自启配置**
4. **域名 + HTTPS 配置步骤**

你只要把云服务器的：
- 系统类型（Ubuntu / Debian / CentOS）
- 公网 IP
- 是否已有域名

告诉我，我就能继续按你的环境给你生成可直接粘贴的版本。
