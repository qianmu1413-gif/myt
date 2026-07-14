#!/bin/bash

# 快速获取网页内容的辅助脚本
# 使用方法: ./get_page.sh <url>

URL="$1"

if [ -z "$URL" ]; then
    echo "用法: $0 <url>"
    exit 1
fi

echo "请在浏览器中打开: $URL"
echo ""
echo "然后在浏览器的开发者工具 Console 中运行以下命令："
echo ""
echo "copy(document.documentElement.outerHTML)"
echo ""
echo "这会将整个页面的 HTML 复制到剪贴板"
echo ""
read -p "完成后按回车，我将从剪贴板读取内容..."

# 从剪贴板读取并保存
FILENAME="webpage_$(date +%s).html"
pbpaste > "$FILENAME"

if [ -s "$FILENAME" ]; then
    echo "✓ 页面已保存到: $FILENAME"
    echo "文件大小: $(wc -c < "$FILENAME") 字节"
    echo "行数: $(wc -l < "$FILENAME")"
else
    echo "✗ 剪贴板为空或保存失败"
    rm -f "$FILENAME"
    exit 1
fi
