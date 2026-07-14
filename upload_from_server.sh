#!/bin/bash
# 在魔云腾服务器上将备份导出为Docker镜像并上传到CNB
# SSH到服务器执行此脚本

echo "=== 魔云腾服务器端镜像上传 ==="
echo ""

# 配置
SERVER_IP="192.168.2.125"
SERVER_USER="root"
SERVER_PASSWORD="myt"
CONTAINER_NAME="25f09985202cf3031e2e776e1bf7a60a_1_1-7"
CNB_USERNAME="cnb"
CNB_TOKEN="dZT6NFC7EWtqYW19661iY7bUa9C"
CNB_REPO="xiaohongshu"
IMAGE_NAME="android"
IMAGE_TAG="v1.0"

echo "将在服务器 $SERVER_IP 上执行以下操作:"
echo "1. 导出容器为Docker镜像"
echo "2. 标记镜像"
echo "3. 登录CNB"
echo "4. 推送到CNB仓库"
echo ""

# 生成服务器端脚本
cat > /tmp/server_upload.sh << 'SCRIPT_END'
#!/bin/bash
set -e

CONTAINER_NAME="$1"
CNB_USERNAME="$2"
CNB_TOKEN="$3"
CNB_REPO="$4"
IMAGE_NAME="$5"
IMAGE_TAG="$6"

echo "步骤1: 导出容器为Docker镜像"
echo "----------------------------------------"
docker commit $CONTAINER_NAME temp_image:latest
if [ $? -ne 0 ]; then
    echo "❌ 导出失败"
    exit 1
fi
echo "✅ 导出成功"
echo ""

echo "步骤2: 标记镜像"
echo "----------------------------------------"
NEW_TAG="docker.cnb.cool/$CNB_REPO/$IMAGE_NAME:$IMAGE_TAG"
echo "新标签: $NEW_TAG"
docker tag temp_image:latest $NEW_TAG
echo "✅ 标记成功"
echo ""

echo "步骤3: 登录CNB"
echo "----------------------------------------"
echo "$CNB_TOKEN" | docker login -u "$CNB_USERNAME" --password-stdin docker.cnb.cool
if [ $? -ne 0 ]; then
    echo "❌ 登录失败"
    exit 1
fi
echo "✅ 登录成功"
echo ""

echo "步骤4: 推送镜像"
echo "----------------------------------------"
docker push $NEW_TAG
if [ $? -ne 0 ]; then
    echo "❌ 推送失败"
    exit 1
fi
echo "✅ 推送成功"
echo ""

# 清理临时镜像
docker rmi temp_image:latest
docker rmi $NEW_TAG

echo "=========================================="
echo "✅ 上传完成!"
echo "镜像地址: $NEW_TAG"
echo "=========================================="
SCRIPT_END

echo "上传脚本到服务器..."
sshpass -p "$SERVER_PASSWORD" scp -o StrictHostKeyChecking=no /tmp/server_upload.sh $SERVER_USER@$SERVER_IP:/tmp/

echo "在服务器上执行..."
sshpass -p "$SERVER_PASSWORD" ssh -o StrictHostKeyChecking=no $SERVER_USER@$SERVER_IP \
    "bash /tmp/server_upload.sh '$CONTAINER_NAME' '$CNB_USERNAME' '$CNB_TOKEN' '$CNB_REPO' '$IMAGE_NAME' '$IMAGE_TAG'"

echo ""
echo "完成!"
