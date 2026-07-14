# 沧海 IP API 快速接入

已新增后端接口前缀：

- `POST /api/v1/canghaiip/login`
- `POST /api/v1/canghaiip/user/info`
- `POST /api/v1/canghaiip/projects`
- `POST /api/v1/canghaiip/areas`
- `POST /api/v1/canghaiip/proxies/list`
- `POST /api/v1/canghaiip/exchange/candidates`
- `POST /api/v1/canghaiip/exchange/random`
- `POST /api/v1/canghaiip/exchange/same`
- `POST /api/v1/canghaiip/exchange/custom`
- `POST /api/v1/canghaiip/exchange/by-area`

> 建议先用 `dry_run: true` 验证 payload，确认无误后再真正换 IP。

---

## 1. 登录

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/login \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码"
  }'
```

---

## 2. 列出全部代理

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/proxies/list \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码",
    "search_all_cids": true,
    "active_only": false
  }'
```

只看可用代理：

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/proxies/list \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码",
    "search_all_cids": true,
    "active_only": true
  }'
```

---

## 3. 拉取地区列表

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/areas \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码"
  }'
```

---

## 4. 获取指定地区可调换节点

例：查看 `order_id=1087598` 在 `浙江省` 下可选的节点。

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/exchange/candidates \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码",
    "order_ids": [1087598],
    "area_name": "浙江省"
  }'
```

---

## 5. 随机换 IP

先 dry-run：

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/exchange/random \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码",
    "order_ids": [1087598],
    "dry_run": true
  }'
```

真正执行：

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/exchange/random \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码",
    "order_ids": [1087598]
  }'
```

---

## 6. 同地区换 IP

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/exchange/same \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码",
    "order_ids": [1087598],
    "dry_run": true
  }'
```

---

## 7. 按地区自动换 IP

例：把 `1087598` 自动调换到 `浙江省`，优先匹配 `宁波`。

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/exchange/by-area \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码",
    "order_ids": [1087598],
    "area_name": "浙江省",
    "prefer_keyword": "宁波",
    "dry_run": true
  }'
```

确认 `payload` / `selections` 没问题后，把 `dry_run` 去掉即可真正执行。

---

## 8. 显式指定节点换 IP

假设候选节点里有 `nid=437`：

```bash
curl -X POST http://127.0.0.1:8000/api/v1/canghaiip/exchange/custom \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "你的账号",
    "password": "你的密码",
    "order_ids": [1087598],
    "selections": [
      { "nid": 437, "number": 1 }
    ],
    "dry_run": true
  }'
```

---

## 9. 可选自定义账号/端口

随机 / 同地区 / 自选地区接口都支持：

- `proxy_username`
- `proxy_password`
- `port`

例如：

```json
{
  "order_ids": [1087598],
  "proxy_username": "abc123",
  "proxy_password": "abc123",
  "port": 1080
}
```
