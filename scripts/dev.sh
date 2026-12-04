#!/usr/bin/env bash
# 观澜一键启动（macOS / Linux），对齐 Windows 版 dev.ps1。
# 用法：./scripts/dev.sh [--china-mirror] [--force-install]
#       [--force-build] [--hot] [--host HOST] [--port PORT]
# 依赖/构建未变时按锁文件与源码哈希跳过安装和 build，秒级启动。
# 可选环境变量：GUANLAN_FORCE_COLLECT=1 非交易时段调试采集；
# GUANLAN_LLM_* / GUANLAN_TUSHARE_* 见 README（默认关/空）。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/guanlan-common.sh
source "$ROOT_DIR/scripts/guanlan-common.sh"
cd "$ROOT_DIR"

USE_CHINA_MIRROR=0
FORCE_INSTALL=0
FORCE_BUILD=0
DEV_HOT=0
HOST="${GUANLAN_HOST:-127.0.0.1}"
PORT="${GUANLAN_PORT:-8000}"
PIP_INDEX_URL=""
NPM_REGISTRY_URL=""

usage() {
  cat <<'USAGE'
用法: ./scripts/dev.sh [选项]
  --china-mirror          使用国内 PyPI / npm 镜像源
  --pip-index-url URL     自定义 PyPI 源（或设 GUANLAN_PIP_INDEX_URL）
  --npm-registry URL      自定义 npm 源（或设 GUANLAN_NPM_REGISTRY）
  --force-install         强制重装前后端依赖
  --force-build           强制重新构建前端
  --hot                   双进程开发模式（Vite 5173 热更新 + Uvicorn --reload）
  --host HOST             绑定主机（默认 127.0.0.1）
  --port PORT             绑定端口（默认 8000）
  -h, --help              显示帮助
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --china-mirror) USE_CHINA_MIRROR=1; shift ;;
    --pip-index-url) PIP_INDEX_URL="$2"; shift 2 ;;
    --npm-registry) NPM_REGISTRY_URL="$2"; shift 2 ;;
    --force-install) FORCE_INSTALL=1; shift ;;
    --force-build) FORCE_BUILD=1; shift ;;
    --hot) DEV_HOT=1; shift ;;
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[错误] 未知参数: $1" >&2; usage; exit 1 ;;
  esac
done

assert_python
assert_node
assert_port_free "$PORT"

if [[ "${GUANLAN_LLM_ENABLED:-0}" == "1" \
      && ( -z "${GUANLAN_LLM_API_KEY:-}" || -z "${GUANLAN_LLM_MODEL:-}" ) ]]; then
  echo "[提示] GUANLAN_LLM_ENABLED=1 但缺 GUANLAN_LLM_API_KEY 或 GUANLAN_LLM_MODEL，研报将走本地规则引擎，不外发。" >&2
fi

install_backend_deps "backend/requirements.lock" \
  "import fastapi,uvicorn,alembic,sqlalchemy,pypdf" \
  "$(resolve_pip_index "$PIP_INDEX_URL" "$USE_CHINA_MIRROR")" \
  "$FORCE_INSTALL"
install_frontend_deps \
  "$(resolve_npm_registry "$NPM_REGISTRY_URL" "$USE_CHINA_MIRROR")" \
  "$FORCE_INSTALL"

if [[ "$DEV_HOT" -eq 1 ]]; then
  echo "[启动] 热更新开发模式：后端 http://$HOST:$PORT + 前端 http://127.0.0.1:5173"
  (cd "$BACKEND_DIR" && "$VENV_PY" -m uvicorn app.main:app \
      --host "$HOST" --port "$PORT" --reload) &
  BACK_PID=$!
  trap 'kill "$BACK_PID" 2>/dev/null || true' EXIT INT TERM
  (cd "$FRONTEND_DIR" && npm run dev)
else
  build_frontend "$FORCE_BUILD"
  echo "== 启动后端 http://$HOST:$PORT （Ctrl+C 停止）=="
  echo "多 worker 说明：默认单 worker；如手动加 --workers N，文件锁保证只有一个采集，其余只读（见 README）。"
  cd "$BACKEND_DIR"
  exec "$VENV_PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT"
fi
