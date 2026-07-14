#!/bin/bash

# 通过代理获取 HTTPS 网页的脚本

URL="$1"
PROXY_HOST="127.0.0.1"
PROXY_PORT="7897"

if [ -z "$URL" ]; then
    echo "用法: $0 <url>"
    exit 1
fi

# 解析 URL
HOSTNAME=$(echo "$URL" | sed -E 's|https?://([^/]+).*|\1|')
PATH_PART=$(echo "$URL" | sed -E 's|https?://[^/]+(.*)|\1|')
[ -z "$PATH_PART" ] && PATH_PART="/"

# 使用 nc 通过代理建立连接，然后用 openssl 处理 SSL
(
    echo "CONNECT $HOSTNAME:443 HTTP/1.1"
    echo "Host: $HOSTNAME:443"
    echo ""
) | nc $PROXY_HOST $PROXY_PORT | (
    # 跳过 HTTP CONNECT 响应头
    while IFS= read -r line; do
        [ -z "$line" ] || [ "$line" = $'\r' ] && break
    done

    # 发送 HTTPS 请求
    (
        echo "GET $PATH_PART HTTP/1.1"
        echo "Host: $HOSTNAME"
        echo "User-Agent: Mozilla/5.0"
        echo "Connection: close"
        echo ""
    ) | openssl s_client -connect $HOSTNAME:443 -servername $HOSTNAME -quiet 2>/dev/null
)
