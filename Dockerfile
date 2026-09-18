# syntax=docker/dockerfile:1
# 官方 uv 基础镜像(自带 uv + Python 3.12), 依赖层与代码层分离以利用构建缓存
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

# 先只装依赖(不含项目本身), 代码变更不触发依赖层重建
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 再拷贝应用源码(src 布局: 包在 /app/src/echo, 靠 PYTHONPATH 导入, 避免每改代码就重装依赖)
ENV PYTHONPATH=/app/src
COPY src/ src/
COPY web/ web/
COPY main.py config.example.yaml ./

EXPOSE 8317
CMD [".venv/bin/python", "main.py", "--host", "0.0.0.0"]
