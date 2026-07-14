# 开发说明

## 初始化

1. 复制环境变量模板

```bash
cd "/Users/qian/Downloads/魔云腾"
cp backend/.env.example backend/.env
cp mytxt-ui/.env.example mytxt-ui/.env
```

## 本地开发

### 后端

```bash
cd "/Users/qian/Downloads/魔云腾/backend"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

### 前端

```bash
cd "/Users/qian/Downloads/魔云腾/mytxt-ui"
npm install
npm run dev
```

生产态由后端统一托管 `mytxt-ui/dist`，不要再把 `frontend/` 当正式入口。

## 容器方式

```bash
cd "/Users/qian/Downloads/魔云腾"
make up
```

常用命令：

```bash
make down
make logs
make check
make test-backend
make build-frontend
```

## 提交前最小检查

```bash
python3 -m unittest discover -s backend/tests -p 'test_*.py'
python3 -m compileall backend/app *.py
cd mytxt-ui && npm run lint
cd mytxt-ui && npm run build
```
