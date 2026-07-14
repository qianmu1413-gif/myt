# 魔云腾外网访问指南

你的项目本身已经监听 `0.0.0.0`，所以**现在缺的不是代码主体，而是“公网入口”**。

最实用的方案有 2 种：

## 方案一：最快上线（内网穿透）

适合：
- 你的网站还跑在家里 / 办公室 / 内网机器上
- 想先在外面临时访问
- 不想立刻迁移到云服务器

你需要做的是：
1. 让本机先能正常访问项目
2. 把 `80` 端口映射到外网
3. 只暴露网站入口，不要把数据库和中间件直接暴露出去

> 如果你只是想“在外面也能打开网页”，内网穿透是最快的。

---

## 方案二：长期稳定（部署到公网服务器）

适合：
- 想长期稳定使用
- 需要固定公网 IP 或域名
- 希望后续接 HTTPS、域名、备份、监控

推荐直接使用本项目新增的公网部署编排文件：

- `/Users/qian/Downloads/魔云腾/docker-compose.public.yml`

这个版本和原来的区别是：
- **只对外开放 80 / 443**
- PostgreSQL / Redis / RabbitMQ / Backend / Frontend 不直接暴露到公网
- 更适合正式对外访问

---

## 直接可用的部署步骤

### 1）先停掉旧的开发版容器

```bash
cd /Users/qian/Downloads/魔云腾
docker compose down
```

### 2）设置生产环境密码

至少先设置下面几个变量：

```bash
export POSTGRES_PASSWORD='请改成强密码'
export RABBITMQ_DEFAULT_PASS='请改成强密码'
export SECRET_KEY='请改成很长很随机的密钥'
```

如果你愿意，也可以顺手改 RabbitMQ 用户名：

```bash
export RABBITMQ_DEFAULT_USER='moyunteng'
```

### 3）启动公网版

```bash
docker compose -f /Users/qian/Downloads/魔云腾/docker-compose.public.yml up -d --build
```

### 4）开放服务器防火墙

只开放：
- `80/tcp`
- `443/tcp`

不要开放：
- `5432`
- `6379`
- `5672`
- `15672`
- `8000`
- `3000`
- `5555`

### 5）访问地址

如果你有公网 IP：

```text
http://你的公网IP
```

如果你有域名：
- 把域名 `A 记录` 指向你的公网 IP
- 然后直接访问你的域名

---

## 这次我顺手帮你改了什么

### 1. Nginx 已补上 WebSocket 代理支持

你的前端里有实时消息 / 实时任务 / WebSocket 连接。
如果只做普通 HTTP 转发，页面可能能打开，但实时功能会异常。

现在 `/Users/qian/Downloads/魔云腾/nginx/nginx.conf` 已经补上：
- `Upgrade`
- `Connection`
- `proxy_http_version 1.1`
- `proxy_buffering off`

这样外网访问时，实时功能更容易正常。

### 2. 新增公网部署文件

已新增：
- `/Users/qian/Downloads/魔云腾/docker-compose.public.yml`

这个文件默认：
- 内部服务只在 Docker 网络里通信
- 对外只有 Nginx 的 `80/443`

---

## 如果你的网站还在家里宽带下

那还差一步：
- 去路由器做端口转发，把公网 `80/443` 转到这台机器

如果运营商不给公网 IP，或者做不了端口映射，那就要走：
- 内网穿透
- 或者直接迁移到云服务器

---

## 推荐你现在就执行

```bash
cd /Users/qian/Downloads/魔云腾
docker compose down
export POSTGRES_PASSWORD='请改成强密码'
export RABBITMQ_DEFAULT_PASS='请改成强密码'
export SECRET_KEY='请改成很长很随机的密钥'
docker compose -f docker-compose.public.yml up -d --build
```

然后把你的公网 IP 发给我，或者告诉我：
- 这是部署在家里电脑
- 还是云服务器

我可以继续直接帮你把下一步也配完。
