#!/bin/bash

# 简单的通过代理获取网页脚本

URL="$1"
PROXY="127.0.0.1:7897"

if [ -z "$URL" ]; then
    echo "用法: $0 <url>"
    exit 1
fi

# 提取主机名和路径
HOSTNAME=$(echo "$URL" | sed -E 's|https?://([^/]+).*|\1|')
PATH_PART=$(echo "$URL" | sed -E 's|https?://[^/]+(.*)|\1|')
[ -z "$PATH_PART" ] && PATH_PART="/"

# 使用 exec 3 创建到代理的连接
exec 3<>/dev/tcp/127.0.0.1/7897

# 发送 CONNECT 请求
echo -e "CONNECT $HOSTNAME:443 HTTP/1.1\r\nHost: $HOSTNAME\r\n\r" >&3

# 读取 CONNECT 响应
while read -r line <&3; do
    line=$(echo "$line" | tr -d '\r')
    [ -z "$line" ] && break
done

# 通过已建立的隧道发送 HTTPS 请求（使用 openssl）
{
    echo -e "GET $PATH_PART HTTP/1.1\r"
    echo -e "Host: $HOSTNAME\r"
    echo -e "User-Agent: Mozilla/5.0\r"
    echo -e "Accept: text/html\r"
    echo -e "Connection: close\r"
    echo -e "\r"
} | openssl s_client -quiet -connect $HOSTNAME:443 -servername $HOSTNAME 2>/dev/null | sed '1,/^\r$/d'

exec 3>&-
