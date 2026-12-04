#!/usr/bin/env bash
# 观澜脚本公共函数（macOS / Linux）：dev.sh / check.sh 共用，
# 对齐 Windows 版 Guanlan.Common.psm1：环境自检、按锁文件哈希
# 跳过重复安装/构建、镜像参数解析。不要在这里放业务逻辑。
# 由调用方先 set -euo pipefail 并定义 ROOT_DIR。

BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
VENV_DIR="$BACKEND_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"
CHINA_PIP_INDEX="https://pypi.tuna.tsinghua.edu.cn/simple"
CHINA_NPM_REGISTRY="https://registry.npmmirror.com"

guanlan_die() { echo "[错误] $*" >&2; exit 1; }

sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

sha256_stdin() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum | awk '{print $1}'
  else
    shasum -a 256 | awk '{print $1}'
  fi
}

assert_python() {
  PYTHON_BIN="${PYTHON_BIN:-python3}"
  command -v "$PYTHON_BIN" >/dev/null 2>&1 \
    || guanlan_die "未找到 python3，请安装 Python 3.11+：https://www.python.org/downloads/"
  "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
    || guanlan_die "需要 Python 3.11+，当前 $("$PYTHON_BIN" --version 2>&1)"
  echo "Python: $("$PYTHON_BIN" --version 2>&1)"
}

assert_node() {
  command -v node >/dev/null 2>&1 \
    || guanlan_die "未找到 node，请安装 Node.js 20+：https://nodejs.org/"
  command -v npm >/dev/null 2>&1 \
    || guanlan_die "npm 应随 Node.js 一起安装，请重装 Node.js 20+。"
  local ver major minor
  ver="$(node --version)"
  major="$(echo "$ver" | sed -E 's/^v([0-9]+).*/\1/')"
  minor="$(echo "$ver" | sed -E 's/^v[0-9]+\.([0-9]+).*/\1/')"
  [[ "$major" -ge 20 ]] || guanlan_die "需要 Node.js 20+，当前 $ver"
  if [[ "$major" -eq 20 && "$minor" -lt 19 ]]; then
    echo "[提示] 当前 Node $ver 低于 20.19，前端测试/lint 依赖可能装不上，建议升级 Node 20.19+ 或 22+。" >&2
  fi
  echo "Node: $ver / npm: $(npm --version)"
}

assert_port_free() {
  local port="$1"
  "$PYTHON_BIN" - "$port" <<'PY' || guanlan_die "127.0.0.1:$port 已被占用（可能已有观澜在运行）。请先关闭占用进程或用 --port 指定其他端口。"
import socket, sys
s = socket.socket()
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    raise SystemExit(1)
finally:
    s.close()
PY
}

# 解析 PyPI 源：显式参数 > GUANLAN_PIP_INDEX_URL > --china-mirror > 官方
resolve_pip_index() {
  local explicit="$1" china="$2"
  if [[ -n "$explicit" ]]; then echo "$explicit";
  elif [[ -n "${GUANLAN_PIP_INDEX_URL:-}" ]]; then echo "$GUANLAN_PIP_INDEX_URL";
  elif [[ "$china" -eq 1 ]]; then echo "$CHINA_PIP_INDEX";
  else echo ""; fi
}

resolve_npm_registry() {
  local explicit="$1" china="$2"
  if [[ -n "$explicit" ]]; then echo "$explicit";
  elif [[ -n "${GUANLAN_NPM_REGISTRY:-}" ]]; then echo "$GUANLAN_NPM_REGISTRY";
  elif [[ "$china" -eq 1 ]]; then echo "$CHINA_NPM_REGISTRY";
  else echo ""; fi
}

ensure_venv() {
  if [[ ! -x "$VENV_PY" ]]; then
    echo "[后端] 创建虚拟环境 $VENV_DIR ..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
  fi
  [[ -x "$VENV_PY" ]] \
    || guanlan_die "虚拟环境创建后仍找不到 $VENV_PY，请删除 backend/.venv 后重试。"
}

# install_backend_deps <lockfile相对路径> <import检查> <pip源> <force> [also_satisfies锁...]
install_backend_deps() {
  local lock_rel="$1" import_check="$2" pip_index="$3" force="$4"
  shift 4
  local lock_path="$ROOT_DIR/$lock_rel"
  [[ -f "$lock_path" ]] || guanlan_die "找不到 $lock_rel，请在项目根目录运行本脚本。"
  ensure_venv
  local hash stamp
  hash="$(sha256_file "$lock_path")"
  stamp="$VENV_DIR/.guanlan-$(basename "$lock_rel").sha256"
  if [[ "$force" -eq 0 && -f "$stamp" && "$(cat "$stamp")" == "$hash" ]] \
      && "$VENV_PY" -c "$import_check" >/dev/null 2>&1; then
    echo "[跳过] 后端依赖未变（$lock_rel 哈希一致），跳过 pip install。强制重装加 --force-install。"
    return
  fi
  echo "[后端] 安装 $lock_rel ..."
  local args=(-m pip install --progress-bar on --disable-pip-version-check
              --timeout 20 --retries 3 -r "$lock_path")
  [[ -n "$pip_index" ]] && args+=(--index-url "$pip_index")
  "$VENV_PY" "${args[@]}" \
    || guanlan_die "后端依赖安装失败。若是网络超时/过慢，可加 --china-mirror（清华源）或 --pip-index-url <镜像地址> 重跑。"
  echo "$hash" > "$stamp"
  local other
  for other in "$@"; do
    if [[ -f "$ROOT_DIR/$other" ]]; then
      sha256_file "$ROOT_DIR/$other" \
        > "$VENV_DIR/.guanlan-$(basename "$other").sha256"
    fi
  done
}

# install_frontend_deps <npm源> <force>
install_frontend_deps() {
  local registry="$1" force="$2"
  [[ -f "$FRONTEND_DIR/package.json" ]] \
    || guanlan_die "找不到 frontend/package.json，请在项目根目录运行本脚本。"
  local hash_source="$FRONTEND_DIR/package-lock.json"
  [[ -f "$hash_source" ]] || hash_source="$FRONTEND_DIR/package.json"
  local hash stamp="$FRONTEND_DIR/node_modules/.guanlan-package-lock.sha256"
  hash="$(sha256_file "$hash_source")"
  if [[ "$force" -eq 0 && -f "$stamp" && "$(cat "$stamp")" == "$hash" ]]; then
    echo "[跳过] 前端依赖未变（package-lock.json 哈希一致），跳过 npm 安装。强制重装加 --force-install。"
    return
  fi
  echo "[前端] 安装 npm 依赖 ..."
  local args=(ci --no-audit --no-fund)
  [[ -f "$FRONTEND_DIR/package-lock.json" ]] || args=(install --no-audit --no-fund)
  [[ -n "$registry" ]] && args+=(--registry "$registry")
  (cd "$FRONTEND_DIR" && npm "${args[@]}") \
    || guanlan_die "前端依赖安装失败。若下载很慢，可加 --china-mirror 或 --npm-registry <镜像地址> 重跑。"
  mkdir -p "$FRONTEND_DIR/node_modules"
  echo "$hash" > "$stamp"
}

frontend_build_hash() {
  {
    for name in package.json package-lock.json index.html \
                vite.config.ts tsconfig.json; do
      [[ -f "$FRONTEND_DIR/$name" ]] && echo "$name"
    done
    for dir in src public; do
      if [[ -d "$FRONTEND_DIR/$dir" ]]; then
        (cd "$FRONTEND_DIR" && find "$dir" -type f | sort)
      fi
    done
  } | while IFS= read -r rel; do
        echo "$rel:$(sha256_file "$FRONTEND_DIR/$rel")"
      done | sha256_stdin
}

# build_frontend <force>
build_frontend() {
  local force="$1"
  local stamp="$FRONTEND_DIR/.guanlan-build.sha256"
  local hash
  hash="$(frontend_build_hash)"
  if [[ "$force" -eq 0 && -f "$FRONTEND_DIR/dist/index.html" \
        && -f "$stamp" && "$(cat "$stamp")" == "$hash" ]]; then
    echo "[跳过] 前端源码/配置未变且 dist 已存在，跳过前端 build。强制重建加 --force-build。"
    return
  fi
  echo "[前端] 构建静态产物 frontend/dist ..."
  (cd "$FRONTEND_DIR" && npm run build)
  echo "$hash" > "$stamp"
}
