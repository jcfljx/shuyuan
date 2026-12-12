#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "============================================"
echo "  智能书源生成器 / Legado Book Source Generator"
echo "============================================"

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "[错误] 未找到 Python 3，请先安装 Python 3.12。"
  exit 1
fi

if [ ! -x "backend/.venv/bin/python" ]; then
  echo "[1/4] 创建虚拟环境..."
  "$PYTHON" -m venv backend/.venv
fi

echo "[2/4] 安装后端依赖..."
# shellcheck disable=SC1091
source backend/.venv/bin/activate
python -m pip install --upgrade pip -q
python -m pip install -r backend/requirements.txt

if [ ! -f "frontend/dist/index.html" ]; then
  echo "[3/4] 构建前端..."
  if ! command -v npm >/dev/null 2>&1; then
    echo "[错误] 未找到 npm，请安装 Node.js 18+。"
    exit 1
  fi
  (cd frontend && npm install && npm run build)
else
  echo "[3/4] 已存在前端构建产物，跳过。"
fi

echo "[4/4] 启动: http://127.0.0.1:8000"
cd backend
exec python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
