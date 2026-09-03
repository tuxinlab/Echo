@echo off
REM Echo 启动脚本 —— 双击或命令行运行。
REM 依赖 uv 管理(独立工具, 不影响已有 Python/conda): https://docs.astral.sh/uv/
cd /d %~dp0

where uv >nul 2>nul
if errorlevel 1 (
  echo [echo] 未检测到 uv, 正在安装(独立二进制, 装到用户目录)...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
  if errorlevel 1 (
    echo [echo] uv 安装失败。请手动安装后重试: https://docs.astral.sh/uv/getting-started/installation/
    pause
    exit /b 1
  )
  set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

echo [echo] 同步依赖(uv sync, 首次会自动下载 Python 3.12)...
uv sync
if errorlevel 1 (
  echo [echo] 依赖同步失败。国内网络请确认已配置 PyPI 镜像, 详见 README「常见问题」。
  pause
  exit /b 1
)

uv run python main.py
if errorlevel 1 pause
