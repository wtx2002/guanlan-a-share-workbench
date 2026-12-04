# syntax=docker/dockerfile:1

# ==============================================================================
# Stage 1: Build React + Vite frontend
# ==============================================================================
FROM node:22-alpine AS frontend-builder

WORKDIR /build/frontend

# 可选：国内镜像加速，构建时传入 --build-arg NPM_REGISTRY=https://registry.npmmirror.com
ARG NPM_REGISTRY=
COPY frontend/package.json frontend/package-lock.json ./
RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && npm ci --no-audit --no-fund

COPY frontend/ ./
RUN npm run build

# ==============================================================================
# Stage 2: Python 3.11 runtime (FastAPI + SQLite WAL + built frontend/dist)
# ==============================================================================
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    GUANLAN_DB=/data/guanlan.db \
    GUANLAN_COLLECTOR_LOCK=/data/guanlan.db.collector.lock \
    GUANLAN_USE_PROXY=0

WORKDIR /app

# 安装 tzdata 与 curl（用于容器健康检查与正确时区）
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata curl \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

# 可选：国内 PyPI 镜像，构建时传入 --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PIP_INDEX_URL=
COPY backend/requirements.lock /app/backend/requirements.lock
RUN pip install --no-cache-dir \
    ${PIP_INDEX_URL:+-i $PIP_INDEX_URL} \
    -r /app/backend/requirements.lock

# 复制后端代码、知识库与构建好的前端静态资源
COPY backend/ /app/backend/
COPY knowledge/ /app/knowledge/
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

# 创建非 root 运行用户与持久化数据目录
RUN groupadd -r guanlan && useradd -r -g guanlan -m guanlan \
    && mkdir -p /data \
    && chown -R guanlan:guanlan /app /data

USER guanlan
WORKDIR /app/backend

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/v1/system/selftest >/dev/null || exit 1

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
