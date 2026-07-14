#!/bin/bash
# 将Docker镜像上传到CNB仓库
# 参考文档: https://dev.moyunteng.com/docs/MYTOS/docker-img

set -euo pipefail

echo "=== Docker镜像上传到CNB仓库 ==="
echo ""

# 配置信息
LOCAL_TAR_FILE="${LOCAL_TAR_FILE:-/Users/qian/Downloads/25f09985202cf3031e2e776e1bf7a60a_1_1-8_backup.tar}"
CNB_USERNAME="${CNB_USERNAME:-cnb}"  # CNB用户名
CNB_TOKEN="${CNB_TOKEN:?请先通过环境变量 CNB_TOKEN 提供 CNB 访问令牌}"
CNB_REPO="${CNB_REPO:-xiaohongshu}"  # 仓库名(需要先在CNB创建)
IMAGE_NAME="${IMAGE_NAME:-android}"  # 镜像名称
IMAGE_TAG="${IMAGE_TAG:-v1.0}"       # 镜像标签

echo "配置信息:"
echo "  本地文件: $LOCAL_TAR_FILE"
echo "  CNB用户名: $CNB_USERNAME"
echo "  仓库名称: $CNB_REPO"
echo "  镜像名称: $IMAGE_NAME"
echo "  镜像标签: $IMAGE_TAG"
echo ""

# 检查文件是否存在
if [ ! -f "$LOCAL_TAR_FILE" ]; then
    echo "❌ 错误: 文件不存在 $LOCAL_TAR_FILE"
    exit 1
fi

echo "步骤1: 加载Docker镜像"
echo "----------------------------------------"
docker load -i "$LOCAL_TAR_FILE"
echo "✅ 镜像加载成功"
echo ""

# 获取加载的镜像ID
IMAGE_ID=$(docker images -q | head -1)
echo "镜像ID: $IMAGE_ID"
echo ""

echo "步骤2: 重新标记镜像"
echo "----------------------------------------"
NEW_TAG="docker.cnb.cool/$CNB_REPO/$IMAGE_NAME:$IMAGE_TAG"
echo "新标签: $NEW_TAG"
docker tag "$IMAGE_ID" "$NEW_TAG"
echo "✅ 镜像标记成功"
echo ""

echo "步骤3: 登录CNB仓库"
echo "----------------------------------------"
echo "使用token登录..."
echo "$CNB_TOKEN" | docker login -u "$CNB_USERNAME" --password-stdin docker.cnb.cool
echo "✅ 登录成功"
echo ""

echo "步骤4: 推送镜像到CNB仓库"
echo "----------------------------------------"
docker push "$NEW_TAG"
echo "✅ 推送成功"
echo ""

echo "=========================================="
echo "✅ 镜像上传完成!"
echo "镜像地址: $NEW_TAG"
echo "=========================================="
