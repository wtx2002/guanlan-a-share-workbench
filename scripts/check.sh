#!/usr/bin/env bash
# 观澜检查脚本（macOS / Linux），对齐 Windows 版 check.ps1：
# ruff + 后端测试 + eslint + tsc + 前端测试 + 前端构建。
# 用法：./scripts/check.sh [--china-mirror] [--force-install]
#       [--force-build] [--skip-install]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/guanlan-common.sh
source "$ROOT_DIR/scripts/guanlan-common.sh"
cd "$ROOT_DIR"

USE_CHINA_MIRROR=0
FORCE_INSTALL=0
FORCE_BUILD=0
SKIP_INSTALL=0
PIP_INDEX_URL=""
NPM_REGISTRY_URL=""

usage() {
  cat <<'USAGE'
用法: ./scripts/check.sh [选项]
  --china-mirror          使用国内 PyPI / npm 镜像源
  --pip-index-url URL     自定义 PyPI 源（或设 GUANLAN_PIP_INDEX_URL）
  --npm-registry URL      自定义 npm 源（或设 GUANLAN_NPM_REGISTRY）
  --force-install         强制重装前后端依赖
  --force-build           强制重新构建前端
  --skip-install          跳过依赖安装（已装好时）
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
    --skip-install) SKIP_INSTALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[错误] 未知参数: $1" >&2; usage; exit 1 ;;
  esac
done

assert_python
assert_node

if [[ "$SKIP_INSTALL" -eq 0 ]]; then
  # dev 锁是运行时锁的超集（同版本），一并写运行时锁戳记，
  # 之后 dev.sh 不会重复 pip install。
  install_backend_deps "backend/requirements-dev.lock" \
    "import fastapi,pytest,httpx,ruff" \
    "$(resolve_pip_index "$PIP_INDEX_URL" "$USE_CHINA_MIRROR")" \
    "$FORCE_INSTALL" "backend/requirements.lock"
  install_frontend_deps \
    "$(resolve_npm_registry "$NPM_REGISTRY_URL" "$USE_CHINA_MIRROR")" \
    "$FORCE_INSTALL"
else
  ensure_venv
fi

echo "== 后端 lint（ruff）=="
(cd "$BACKEND_DIR" && "$VENV_PY" -m ruff check app tests migrations)
echo "== 后端测试（pytest）=="
(cd "$BACKEND_DIR" && "$VENV_PY" -m pytest -q)
echo "== 前端 lint（eslint）=="
(cd "$FRONTEND_DIR" && npm run lint)
echo "== 前端类型检查（tsc）=="
(cd "$FRONTEND_DIR" && npm run typecheck)
echo "== 前端测试（vitest + jsdom）=="
(cd "$FRONTEND_DIR" && npm test)
build_frontend "$FORCE_BUILD"

echo "全部检查通过（ruff + 后端测试 + eslint + tsc + 前端测试 + 前端构建）"
