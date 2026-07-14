#!/bin/bash

# 使用方法: ./save_webpage.sh <url> [output_file]

URL="$1"
OUTPUT="${2:-webpage.html}"

if [ -z "$URL" ]; then
    echo "用法: $0 <url> [输出文件名]"
    exit 1
fi

echo "正在获取: $URL"
echo "保存到: $OUTPUT"
echo ""
echo "请在浏览器中："
echo "1. 打开 $URL"
echo "2. 按 Cmd+S 保存页面"
echo "3. 保存为: $OUTPUT"
echo ""
echo "或者："
echo "1. 打开 $URL"
echo "2. 按 Cmd+Option+I 打开开发者工具"
echo "3. 在 Console 中运行："
echo "   copy(document.documentElement.outerHTML)"
echo "4. 然后运行："
echo "   pbpaste > '$OUTPUT'"
echo ""
read -p "完成后按回车继续..."

if [ -f "$OUTPUT" ]; then
    echo "✓ 文件已保存: $OUTPUT"
    wc -l "$OUTPUT"
else
    echo "✗ 未找到文件"
fi
