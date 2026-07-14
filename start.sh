#!/bin/bash

# 魔云腾云机控制系统 - 启动脚本

set -e

echo "=========================================="
echo "魔云腾云机批量控制系统"
echo "=========================================="
echo ""

# 检查Docker是否安装
if ! command -v docker &> /dev/null; then
    echo "❌ 错误: Docker未安装"
    echo "请先安装Docker: https://docs.docker.com/get-docker/"
    exit 1
fi

# 检查Docker Compose是否安装
if ! command -v docker-compose &> /dev/null; then
    echo "❌ 错误: Docker Compose未安装"
    echo "请先安装Docker Compose: https://docs.docker.com/compose/install/"
    exit 1
fi

echo "✅ Docker环境检查通过"
echo ""

# 检查.env文件
if [ ! -f "backend/.env" ]; then
    echo "⚠️  未找到配置文件，正在创建..."
    cp backend/.env.example backend/.env
    echo "✅ 已创建 backend/.env 文件"
    echo "⚠️  请编辑 backend/.env 文件，配置魔云腾API密钥"
    echo ""
    read -p "是否现在编辑配置文件? (y/n) " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        ${EDITOR:-nano} backend/.env
    fi
fi

echo ""
echo "=========================================="
echo "开始启动服务..."
echo "=========================================="
echo ""

echo "📦 构建 mytxt-ui 静态产物..."
(cd mytxt-ui && env PATH="/usr/local/bin:$PATH" npm run build >/dev/null)

# 停止旧容器
echo "🔄 停止旧容器..."
docker-compose down

# 构建并启动服务
echo "🚀 构建并启动服务..."
docker-compose up -d --build

# 等待服务启动
echo ""
echo "⏳ 等待服务启动..."
sleep 10

# 检查服务状态
echo ""
echo "=========================================="
echo "服务状态检查"
echo "=========================================="
docker-compose ps

echo ""
echo "=========================================="
echo "✅ 启动完成！"
echo "=========================================="
echo ""
echo "📱 访问地址:"
echo "  - 前端界面:     http://localhost"
echo "  - API文档:      http://localhost:8000/docs"
echo "  - Celery监控:   http://localhost:5555"
echo "  - RabbitMQ管理: http://localhost:15672 (guest/guest)"
echo ""
echo "📝 查看日志:"
echo "  docker-compose logs -f"
echo ""
echo "🛑 停止服务:"
echo "  docker-compose down"
echo ""
echo "📖 更多信息请查看: QUICKSTART.md"
echo ""
