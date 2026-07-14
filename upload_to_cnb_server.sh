#!/bin/bash
# 在魔云腾服务器上运行此脚本
# 使用方法:
# 1. 将此脚本复制到服务器
# 2. ssh root@192.168.2.125 (密码: myt)
# 3. bash upload_to_cnb_server.sh

set -e

echo "=== 魔云腾容器导出并上传到CNB ==="
echo ""

# 配置
CONTAINER_NAME="${CONTAINER_NAME:-25f09985202cf3031e2e776e1bf7a60a_1_1-7}"
CNB_USERNAME="${CNB_USERNAME:-cnb}"
CNB_TOKEN="${CNB_TOKEN:?请先通过环境变量 CNB_TOKEN 提供 CNB 访问令牌}"
CNB_REPO="${CNB_REPO:-xiaohongshu}"
IMAGE_NAME="${IMAGE_NAME:-android}"
IMAGE_TAG="${IMAGE_TAG:-v1.0}"

echo "配置信息:"
echo "  容器名称: $CONTAINER_NAME"
echo "  CNB用户名: $CNB_USERNAME"
echo "  仓库名称: $CNB_REPO"
echo "  镜像名称: $IMAGE_NAME"
echo "  镜像标签: $IMAGE_TAG"
echo ""

echo "步骤1: 从容器创建Docker镜像"
echo "----------------------------------------"
docker commit "$CONTAINER_NAME" temp_image:latest
echo "✅ 镜像创建成功"
echo ""

echo "步骤2: 标记镜像"
echo "----------------------------------------"
NEW_TAG="docker.cnb.cool/$CNB_REPO/$IMAGE_NAME:$IMAGE_TAG"
echo "新标签: $NEW_TAG"
docker tag temp_image:latest "$NEW_TAG"
echo "✅ 标记成功"
echo ""

echo "步骤3: 登录CNB仓库"
echo "----------------------------------------"
echo "$CNB_TOKEN" | docker login -u "$CNB_USERNAME" --password-stdin docker.cnb.cool
echo "✅ 登录成功"
echo ""

echo "步骤4: 推送镜像到CNB"
echo "----------------------------------------"
echo "开始推送 (可能需要较长时间)..."
docker push "$NEW_TAG"
echo "✅ 推送成功"
echo ""

echo "步骤5: 清理临时镜像"
echo "----------------------------------------"
docker rmi temp_image:latest
docker rmi $NEW_TAG
echo "✅ 清理完成"
echo ""

echo "=========================================="
echo "✅ 镜像上传完成!"
echo "镜像地址: $NEW_TAG"
echo ""
echo "现在可以在魔云腾中使用此镜像创建容器:"
echo "  镜像地址参数: $NEW_TAG"
echo "=========================================="
