#!/bin/bash

# 魔云腾文档爬取脚本

BASE_URL="https://dev.moyunteng.com/docs"
OUTPUT_DIR="moyunteng_docs"

mkdir -p "$OUTPUT_DIR"

echo "开始爬取魔云腾文档..."

# 主要文档列表
declare -A DOCS=(
    # MYTOS-V3 新版开发文档
    ["NewMYTOS/MYT_ANDROID_API"]="V3_Android_API开发文档"
    ["NewMYTOS/MYT_ANDROID_RPA"]="V3_Android_RPA开发文档"
    ["NewMYTOS/MYT_ANDROID_WINtouping"]="V3_WIN投屏开发文档"
    ["NewMYTOS/MYT_ANDROID_webrtctouping"]="V3_webrtc投屏开发文档"
    ["NewMYTOS/heziSDKAPI"]="盒子内SDK_API开发文档"
    ["NewMYTOS/M48_API"]="M48_API开发文档"

    # MYTOS 旧版开发文档
    ["android/mytApi"]="旧版_API接口文档"
    ["MYTOS/pmzdhfzkzxtjk"]="旧版_RPA_SDK教程"
    ["MYTOS/supersdk"]="旧版_超级SDK教程"

    # 产品系列文档
    ["zeus-c1/C1 WebgazzdVPC"]="C1系列产品"
    ["zeus-q/q1gujianshuaji"]="Q1系列产品"
    ["p1/sjjc"]="P1系列产品"
)

for doc_path in "${!DOCS[@]}"; do
    doc_name="${DOCS[$doc_path]}"
    echo "正在获取: $doc_name"

    curl -s "$BASE_URL/$doc_path" > "$OUTPUT_DIR/${doc_name}.html"

    sleep 1
done

echo "文档爬取完成！保存在 $OUTPUT_DIR 目录"
